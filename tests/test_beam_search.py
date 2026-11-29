"""Authored beam frontiers; ranking never proves game or machine equivalence."""
import copy
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from pcerecomp import beam_search as beam


def policy():
    return dict(format=beam.FORMAT, bindings=dict(checkpoint_identity='1'*64, seed_core_sha256='2'*64),
        observations=[dict(name='progress', address=0x100000, bytes=2),
                      dict(name='health', address=0x100002, bytes=1)],
        actions=[dict(id=name, steps=[dict(frames=2, masks=[mask, 0, 0, 0, 0])])
                 for name, mask in [('slow', 1), ('fast', 3)]],
        score=[dict(name='progress', direction='max'), dict(name='health', direction='max')],
        checks=dict(invariants=[dict(name='health', op='gt', value=0)], reject=[], terminal=[], goals=[]),
        limits=dict(width=1, depth=3, branches=100, frames=200, wall_ms=10000,
                    batch=8, instructions=100, ticks=1000, branch_wall_ms=1000))


class Backend:
    def __init__(self, value):
        self.bindings = value['bindings']
        self.states = {'seed': dict(progress=0, health=10)}
        self.calls = []
        self.releases = []
        self.serial = 0

    def evaluate(self, base, plans):
        self.calls.append((base, copy.deepcopy(plans)))
        results = []
        for plan in plans:
            observed = copy.deepcopy(self.states[base])
            samples = [dict(frame=0, observations=copy.deepcopy(observed))]
            outcome = beam.classify(plan['checks'], observed)
            for step in plan['steps']:
                for _ in range(step['frames']):
                    if outcome != 'completed':
                        break
                    observed['progress'] += step['masks'][0]
                    outcome = beam.classify(plan['checks'], observed)
                    samples.append(dict(frame=len(samples), observations=copy.deepcopy(observed)))
            self.serial += 1
            handle = 'endpoint-' + str(self.serial)
            self.states[handle] = copy.deepcopy(observed)
            frames = len(samples) - 1
            results.append(dict(handle=handle, outcome='invariant' if outcome == 'reject' else outcome,
                observations=observed, samples=samples,
                work=dict(native=frames*2, interpreted=frames, frames=frames, ticks=frames*12), detail=''))
        return results

    def release(self, handles):
        self.releases.extend(handles)
        for handle in handles:
            del self.states[handle]


class BeamTests(unittest.TestCase):
    def test_ranked_recursive_frontier_and_all_candidate_work(self):
        p = policy(); backend = Backend(p)
        result = beam.search(backend, 'seed', p)
        self.assertEqual(result['status'], 'cap')
        self.assertEqual(result['reason'], 'depth')
        self.assertEqual(result['selected_actions'], ['fast']*3)
        self.assertEqual([d['retained'] for d in result['depths']], [[1], [3], [5]])
        self.assertEqual(result['executed_work'], dict(native=24, interpreted=12, frames=12, ticks=144))
        self.assertEqual(result['selected_work'], dict(native=12, interpreted=6, frames=6, ticks=72))
        self.assertEqual(len(backend.calls), 3)
        self.assertEqual(set(backend.states), {'seed'})
        self.assertFalse(result['qualified']); self.assertFalse(result['equality_claim'])
        self.assertEqual(result['imported_work'], 'excluded')

    def test_stable_ties_preserve_action_order_and_distinct_states(self):
        p = policy(); p['limits'].update(width=2, depth=2)
        p['actions'][1]['steps'][0]['masks'][0] = 1
        result = beam.search(Backend(p), 'seed', p)
        self.assertEqual(result['selected_actions'], ['slow', 'slow'])
        self.assertEqual(len(result['candidates']), 6)
        self.assertEqual(result['depths'][0]['retained'], [0, 1])

    def test_lexicographic_order_and_min_direction(self):
        p = policy(); p['score'][0]['direction'] = 'min'
        result = beam.search(Backend(p), 'seed', p)
        self.assertEqual(result['selected_actions'], ['slow']*3)
        self.assertEqual(result['candidates'][0]['score'], [-2, 10])

    def test_novelty_terms_rank_new_code_and_are_policy_gated(self):
        class NoveltyBackend(Backend):
            # 'fast' reaches more never-seen code than 'slow' despite equal RAM progress.
            def evaluate(self, base, plans):
                rows = super().evaluate(base, plans)
                for plan, row in zip(plans, rows):
                    novel = 5 if plan['id'] == 'fast' else 1
                    row['novelty'] = dict(distinct=novel+2, novel=novel, unreadable=0, complete=True)
                return rows
        p = policy(); p['novelty'] = True
        p['score'] = [dict(name='novel_identities', direction='max')]
        p['limits']['depth'] = 1
        result = beam.search(NoveltyBackend(p), 'seed', p)
        self.assertEqual(result['selected_actions'], ['fast'])
        self.assertEqual(sorted(c['score'] for c in result['candidates']), [[1], [5]])
        for bad in (dict(policy(), score=[dict(name='novel_identities', direction='max')]),
                    dict(policy(), novelty='yes'),
                    dict(policy(), novelty=True, observations=[dict(name='novel_identities', address=0x100000, bytes=1)])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                beam.validate_policy(bad)
        missing = beam.search(Backend(p), 'seed', p)  # novelty policy, backend omitted novelty
        self.assertNotEqual(missing['status'], 'goal')
        self.assertFalse(missing['accounting_complete'])

    def test_goal_is_all_of_and_hard_constraint_precedes_goal(self):
        p = policy(); p['checks']['goals'] = [dict(name='progress', op='ge', value=4),
                                            dict(name='health', op='eq', value=10)]
        result = beam.search(Backend(p), 'seed', p)
        self.assertEqual(result['status'], 'goal')
        self.assertEqual(result['selected_actions'], ['fast'])
        self.assertEqual(result['selected_work']['frames'], 2)
        observations = dict(progress=10, health=0)
        self.assertEqual(beam.classify(p['checks'], observations), 'invariant')

    def test_terminal_and_reject_are_not_goals_or_retained(self):
        p = policy(); p['checks']['terminal'] = [dict(name='progress', op='ge', value=4)]
        p['checks']['reject'] = [dict(name='progress', op='eq', value=2)]
        result = beam.search(Backend(p), 'seed', p)
        self.assertEqual(result['status'], 'exhausted')
        self.assertEqual(result['selected_actions'], [])
        self.assertEqual([c['classification'] for c in result['candidates']], ['reject', 'terminal'])

    def test_transient_invariant_cannot_hide_behind_endpoint_recovery(self):
        p = policy()
        class Invalid(Backend):
            def evaluate(self, base, plans):
                results = super().evaluate(base, plans)
                results[0]['samples'][1]['observations']['health'] = 0
                return results
        backend = Invalid(p); result = beam.search(backend, 'seed', p)
        self.assertEqual(result['status'], 'backend_failure')
        self.assertIn('continued after per-frame stop', result['reason'])
        self.assertTrue(result['unaccounted_work_possible'])
        self.assertEqual(set(backend.states), {'seed'})
        self.assertEqual(len(result['batches'][0]['results']), 2)

    def test_missing_frame_sample_rejects(self):
        p = policy()
        class Missing(Backend):
            def evaluate(self, base, plans):
                results = super().evaluate(base, plans)
                results[0]['samples'].pop(1)
                return results
        result = beam.search(Missing(p), 'seed', p)
        self.assertEqual(result['status'], 'backend_failure')
        self.assertIn('per-frame', result['reason'])

    def test_branch_and_frame_caps_do_not_run_extra_actions(self):
        for name, value in [('branches', 1), ('frames', 2)]:
            with self.subTest(name=name):
                p = policy(); p['limits'][name] = value
                backend = Backend(p); result = beam.search(backend, 'seed', p)
                self.assertEqual(result['status'], 'cap')
                self.assertEqual(result['reason'], name)
                self.assertEqual(len(result['candidates']), 1)
                self.assertEqual(result['executed_work']['frames'], 2)
                self.assertEqual(len(backend.calls[0][1]), 1)

    def test_wall_cap_and_batch_deadline(self):
        p = policy(); times = iter([0, 0, 11, 11])
        backend = Backend(p)
        result = beam.search(backend, 'seed', p, clock=lambda: next(times))
        self.assertEqual(result['reason'], 'wall_ms')
        self.assertEqual(len(result['candidates']), 2)
        self.assertLessEqual(sum(x['limits']['wall_ms'] for x in backend.calls[0][1]), 10000)

    def test_backend_failure_and_cap_are_preserved(self):
        p = policy()
        class Fault(Backend):
            def evaluate(self, base, plans):
                results = super().evaluate(base, plans)
                results[0].update(outcome='fault', detail='authored device fault')
                results[1].update(outcome='cap', detail='authored instruction bound')
                return results
        result = beam.search(Fault(p), 'seed', p)
        self.assertEqual(result['status'], 'exhausted')
        self.assertEqual([f['outcome'] for f in result['failures']], ['fault', 'cap'])
        self.assertEqual(result['executed_work']['native'], 8)

    def test_incremental_pruning_bounds_immutable_handle_lifetime(self):
        p = policy()
        p['limits'].update(width=16, batch=16, depth=2, frames=100000, branches=10000)
        p['actions'] = [dict(id='action'+str(n), steps=[dict(frames=1, masks=[1,0,0,0,0])])
                        for n in range(64)]
        class Counted(Backend):
            peak = 1
            def evaluate(self, base, plans):
                result = super().evaluate(base, plans)
                self.peak = max(self.peak, len(self.states))
                if self.peak > 49:
                    raise AssertionError('unbounded live endpoints')
                return result
        backend = Counted(p)
        result = beam.search(backend, 'seed', p)
        self.assertEqual(result['reason'], 'depth')
        self.assertEqual(len(result['candidates']), 1088)
        self.assertLessEqual(backend.peak, 49)
        self.assertEqual([d['generated'] for d in result['depths']], [64, 1024])
        self.assertEqual(set(backend.states), {'seed'})

    def test_source_binding_mismatch_fails_before_execution(self):
        p = policy(); backend = Backend(p); backend.bindings = dict(machine='9'*64)
        with self.assertRaisesRegex(beam.BeamError, 'bindings'):
            beam.search(backend, 'seed', p)
        self.assertEqual(backend.calls, [])

    def test_strict_data_only_policy_and_boolean_rejection(self):
        for mutate in [lambda p: p.update(code='eval'),
                       lambda p: p['limits'].update(width=True),
                       lambda p: p['score'][0].update(direction='python'),
                       lambda p: p['checks']['goals'].append(dict(name='unknown', op='eq', value=0)),
                       lambda p: p['actions'][0]['steps'][0].update(masks=[0])]:
            p = policy(); mutate(p)
            with self.assertRaises(beam.BeamError):
                beam.validate_policy(p)

    def test_policy_copy_and_canonical_hash(self):
        p = policy(); q = beam.validate_policy(p)
        q['actions'][0]['id'] = 'other'
        self.assertNotEqual(p, q)
        self.assertEqual(beam.digest(p), beam.digest(copy.deepcopy(p)))

    def test_cleanup_failure_is_reported(self):
        p = policy(); p['limits'].update(width=2, depth=1)
        class Cleanup(Backend):
            def release(self, handles):
                raise RuntimeError('authored release failure')
        result = beam.search(Cleanup(p), 'seed', p)
        self.assertEqual(result['status'], 'backend_failure')
        self.assertEqual(result['reason'], 'endpoint_cleanup_failed')

    def test_backend_diagnostic_raw_batch_is_never_accepted_work(self):
        p=policy()
        class PartialError(RuntimeError):
            raw_branch_batch={'schema':1,'results':[{'fresh_native':9,'samples':[]},
                                                   {'fresh_interpreted':11,'samples':[]}]}
            cleanup_failures=['authored release error']
        class Partial(Backend):
            def evaluate(self,base,plans):raise PartialError('missing settled frame')
        report=beam.search(Partial(p),'seed',p)
        self.assertEqual(report['status'],'backend_failure')
        self.assertFalse(report['accounting_complete'])
        self.assertEqual(report['executed_work'],dict(native=0,interpreted=0,frames=0,ticks=0))
        self.assertEqual(report['failed_branch_batches'][0]['raw_batch'],PartialError.raw_branch_batch)
        self.assertEqual(report['backend_cleanup_failures'],['authored release error'])
        self.assertIn('inflight_batch',report)


class BeamCLITests(unittest.TestCase):
    def test_exclusive_report_and_seed_cleanup(self):
        from scripts import dev_beam
        p = policy()
        class Client:
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
        class Adapter(Backend):
            instances = []
            def __init__(self, client, *, bindings, reference):
                super().__init__(p)
                self.instances.append(self)
            def seed(self): return 'seed'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'policy.json').write_bytes(beam.canonical(p))
            transport = types.ModuleType('scripts.dev_branches')
            transport.TCPBranchBackend = Adapter
            with patch.dict('sys.modules', {'scripts.dev_branches': transport}), \
                    patch('scripts.dev_client.DevClient', Client), patch('builtins.print'):
                argv = ['--port','12345','--policy',str(root/'policy.json'),'--output',str(root/'result.json')]
                self.assertEqual(dev_beam.main(argv), 0)
                saved = (root/'result.json').read_bytes()
                self.assertEqual(saved, beam.canonical(json.loads(saved)))
                self.assertEqual(Adapter.instances[-1].states, {})
                with self.assertRaises(FileExistsError):
                    dev_beam.main(argv)
                self.assertEqual(len(Adapter.instances), 1)
                self.assertEqual((root/'result.json').read_bytes(), saved)

    def test_duplicate_json_is_not_admitted(self):
        from scripts import dev_beam
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'policy.json'
            path.write_bytes(b'{"format":1,"format":2}')
            with self.assertRaisesRegex(beam.BeamError, 'Duplicate'):
                dev_beam.load_policy(path)


if __name__ == '__main__':
    unittest.main()
