"""Authored branch wire validation, ownership and beam adapter integration."""
import copy
import struct
import unittest

from pcerecomp import beam_search as beam
from scripts import dev_branches as branches
from scripts.dev_client import DevError
from tests.test_beam_search import policy


BINDINGS = dict(checkpoint_identity='1'*64, seed_core_sha256='2'*64)


def plans():
    p = policy()
    return [dict(id=action['id'], steps=copy.deepcopy(action['steps']),
                 observations=p['observations'], checks=p['checks'],
                 limits=dict(instructions=100, ticks=1000, wall_ms=100))
            for action in p['actions']]


def result(handle, gain):
    return dict(stop='complete', detail='', handle=handle, core_sha256='3'*64,
        initial_frame=10, initial_ticks=1000, fresh_ticks=24, advanced_frames=2,
        imported_native=400, imported_interpreted=500, fresh_native=4, fresh_interpreted=2,
        fresh_guard_misses=0, drained_pcm_frames=1, drained_pcm_hash=123,
        samples=[dict(frame=10+n, ticks=1000+n*12, values=[n*gain,10]) for n in range(3)])


class Client:
    timeout = 90
    def __init__(self):
        self.calls = []
        self.rows = [result('authored.2', 1), result('authored.3', 3)]
        self.seed_changes = {}
        self.batch_changes = {}
        self.drop_failure = None
        self.session = 'authored'
    def call(self, command, **kwargs):
        self.calls.append((command, kwargs))
        data = dict(schema=1, session=self.session)
        if command == 'branch_seed':
            data.update(handle='authored.1', checkpoint_identity='1'*64, core_sha256='2'*64)
            data.update(self.seed_changes)
        elif command == 'branch_batch':
            data.update(checkpoint_identity='1'*64, results=copy.deepcopy(self.rows))
            data.update(self.batch_changes)
        elif command == 'branch_drop':
            if kwargs['handle'] == self.drop_failure:
                raise DevError('authored drop failure')
            data.update(dropped=kwargs['handle'])
        else:
            raise AssertionError(command)
        return dict(branch=data)


class BranchAdapterTests(unittest.TestCase):
    def test_six_button_masks_survive_wire_encoding(self):
        value=plans()
        value[0]['steps'][0]['masks']=[0xFFF,0x801,0x400,0x100,0]
        raw=bytes.fromhex(branches.encode_plans(value))
        offset=4+struct.calcsize('<7BQQIII')+10+11
        self.assertEqual(struct.unpack_from('<BII5H',raw,offset),
                         (1,100,2,0xFFF,0x801,0x400,0x100,0))
        value[0]['steps'][0]['masks'][0]=0x1000
        with self.assertRaises(DevError):branches.encode_plans(value)

    def test_reference_branch_cannot_claim_fresh_native_work(self):
        client=Client()
        backend=branches.TCPBranchBackend(client,bindings=BINDINGS,reference=True)
        with self.assertRaisesRegex(DevError,'fresh native'):
            backend.evaluate(backend.seed(),plans())
        self.assertEqual(backend.handles,{'authored.1'})
        backend.close()

    def test_packet_header_counts_and_predicate_order(self):
        value = plans()
        value[0]['checks'] = dict(
            invariants=[dict(name='health',op='gt',value=0)],
            reject=[dict(name='progress',op='eq',value=13)],
            terminal=[dict(name='progress',op='eq',value=14)],
            goals=[dict(name='progress',op='ge',value=20)])
        value[1]['checks'] = value[0]['checks']
        raw = bytes.fromhex(branches.encode_plans(value, reference=True))
        self.assertEqual(raw[:4], b'PBR1')
        header = struct.unpack_from('<7BQQIII', raw, 4)
        self.assertEqual(header[:7], (2,2,2,1,1,1,1))
        self.assertEqual(header[7:12], (100,1000,2,200,1048576))
        offset = 4 + struct.calcsize('<7BQQIII')
        self.assertEqual(struct.unpack_from('<IB',raw,offset), (0x100000,2))
        offset += 10
        decoded = [struct.unpack_from('<HBQ',raw,offset+n*11) for n in range(4)]
        self.assertEqual(decoded, [(1,4,0),(0,0,13),(0,0,14),(0,5,20)])
        self.assertEqual(struct.unpack_from('<BII5H',raw,offset+44), (1,100,2,1,0,0,0,0))

    def test_actual_seed_binding_and_cleanup_on_mismatch(self):
        for changes in [dict(checkpoint_identity='9'*64), dict(core_sha256='bad')]:
            with self.subTest(changes=changes):
                client = Client(); client.seed_changes = changes
                with self.assertRaises(DevError):
                    branches.TCPBranchBackend(client, bindings=BINDINGS)
                self.assertEqual(client.calls[-1], ('branch_drop',dict(handle='authored.1')))

    def test_conversion_preserves_core_imported_and_pcm_evidence(self):
        client = Client(); backend = branches.TCPBranchBackend(client, bindings=BINDINGS)
        converted = backend.evaluate(backend.seed(), plans())
        self.assertEqual(converted[1]['observations'], dict(progress=6,health=10))
        self.assertEqual([s['frame'] for s in converted[0]['samples']], [0,1,2])
        self.assertEqual(converted[0]['work'], dict(native=4,interpreted=2,frames=2,ticks=24))
        self.assertEqual(converted[0]['evidence']['core_sha256'],'3'*64)
        self.assertEqual(converted[0]['evidence']['imported_native'],400)
        self.assertEqual(converted[0]['evidence']['drained_pcm_hash'],123)
        backend.close(); self.assertEqual(backend.handles,set())
        self.assertEqual(len([c for c in client.calls if c[0]=='branch_drop']),3)

    def test_malformed_batch_cleans_every_known_returned_handle(self):
        mutations = [lambda c: c.rows[1]['samples'].pop(),
                     lambda c: c.rows[0]['samples'][0].update(frame=True),
                     lambda c: c.rows[1].update(fresh_guard_misses=1),
                     lambda c: c.rows[0].update(core_sha256=None),
                     lambda c: c.rows[0]['samples'][0].update(ticks=1001)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                client=Client(); mutate(client)
                backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
                with self.assertRaises(DevError):
                    backend.evaluate(backend.seed(),plans())
                dropped={args['handle'] for command,args in client.calls if command=='branch_drop'}
                self.assertEqual(dropped,{'authored.2','authored.3'})
                self.assertEqual(backend.handles,{'authored.1'})
                backend.close()

    def test_reused_owned_handle_is_not_dropped(self):
        client=Client();client.rows[1]['handle']='authored.1'
        backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        with self.assertRaises(DevError):
            backend.evaluate(backend.seed(),plans())
        self.assertEqual(backend.handles,{'authored.1'})
        self.assertNotIn(('branch_drop',dict(handle='authored.1')),client.calls)
        self.assertIn(('branch_drop',dict(handle='authored.2')),client.calls)
        backend.close()

    def test_foreign_session_rejected_without_trusting_handles(self):
        client=Client();backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        client.batch_changes['session']='foreign'
        with self.assertRaisesRegex(DevError,'session'):
            backend.evaluate(backend.seed(),plans())
        self.assertEqual(backend.handles,{'authored.1'})
        self.assertFalse(any(command=='branch_drop' for command,_ in client.calls))
        backend.close()

    def test_release_attempts_remaining_handles_after_failure(self):
        client=Client();backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        backend.evaluate(backend.seed(),plans())
        client.drop_failure='authored.2'
        with self.assertRaisesRegex(DevError,'cleanup'):
            backend.release(['authored.2','authored.3'])
        self.assertEqual(backend.handles,{'authored.1','authored.2'})
        self.assertIn(('branch_drop',dict(handle='authored.3')),client.calls)
        client.drop_failure=None;backend.close()
        self.assertEqual(backend.handles,set())

    def test_encoder_limits_reject_before_network(self):
        mutations = [lambda p:p[0]['limits'].update(instructions=100000001),
                     lambda p:p[0]['limits'].update(ticks=2000000001),
                     lambda p:p[0]['limits'].update(wall_ms=60000),
                     lambda p:p[0]['steps'][0].update(frames=601),
                     lambda p:p[0]['steps'][0].update(masks=[True,0,0,0,0]),
                     lambda p:p[0]['observations'][0].update(bytes=3)]
        for mutate in mutations:
            value=plans();mutate(value)
            with self.subTest(mutate=mutate),self.assertRaises(DevError):
                branches.encode_plans(value)
        with self.assertRaises(DevError):branches.encode_plans(plans()*17)

    def test_per_frame_transient_rejection_reaches_beam_controller(self):
        client=Client();client.rows[0]['samples'][1]['values'][1]=0
        backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        p=policy();p['limits']['depth']=1
        report=beam.search(backend,backend.seed(),p)
        self.assertEqual(report['status'],'backend_failure')
        self.assertIn('continued after per-frame stop',report['reason'])
        self.assertFalse(report['accounting_complete'])
        backend.close()

    def test_complete_beam_adapter_fresh_work_excludes_imported(self):
        client=Client();backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        p=policy();p['limits']['depth']=1
        report=beam.search(backend,backend.seed(),p)
        self.assertEqual(report['selected_actions'],['fast'])
        self.assertEqual(report['executed_work']['native'],8)
        self.assertEqual(report['selected_work']['native'],4)
        self.assertEqual(report['candidates'][0]['result']['evidence']['imported_interpreted'],500)
        self.assertEqual(backend.handles,{'authored.1'})
        backend.close()

    def test_timeout_too_short_has_no_batch_request(self):
        client=Client();client.timeout=30
        backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        with self.assertRaisesRegex(DevError,'timeout'):
            backend.evaluate(backend.seed(),plans())
        self.assertFalse(any(command=='branch_batch' for command,_ in client.calls))
        backend.close()

    def test_failed_wire_conversion_preserves_raw_sibling_work(self):
        for mutate in (
            lambda c: c.rows[0].update(stop='skipped_frame', advanced_frames=3),
            lambda c: c.rows[0].update(fresh_guard_misses=1),
            lambda c: c.rows[0].update(stop='tick_limit', fresh_ticks=1001),
            lambda c: c.rows[0].update(stop='report_limit', samples=[]),
        ):
            with self.subTest(mutate=mutate):
                client=Client();mutate(client)
                original=copy.deepcopy(client.rows)
                backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
                p=policy();p['limits']['depth']=1
                report=beam.search(backend,backend.seed(),p)
                self.assertEqual(report['status'],'backend_failure')
                self.assertFalse(report['accounting_complete'])
                self.assertTrue(report['unaccounted_work_possible'])
                failure=report['failed_branch_batches'][0]
                self.assertTrue(failure['diagnostic_only'])
                self.assertFalse(failure['accepted_work'])
                self.assertEqual(failure['raw_batch']['results'],original)
                self.assertEqual(report['executed_work']['native'],0)
                self.assertEqual(backend.handles,{'authored.1'})
                backend.close()

    def test_conversion_error_and_cleanup_error_both_survive(self):
        client=Client();client.rows[0]['samples'].pop();client.drop_failure='authored.2'
        backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        with self.assertRaises(branches.BranchBatchError) as caught:
            backend.evaluate(backend.seed(),plans())
        error=caught.exception
        self.assertIn('per-frame',str(error))
        self.assertIsInstance(error.__cause__,DevError)
        self.assertEqual(error.raw_branch_batch['results'],client.rows)
        self.assertTrue(error.cleanup_failures)
        self.assertEqual(backend.handles,{'authored.1','authored.2'})
        client.drop_failure=None;backend.close()

    def test_bad_first_handle_still_releases_valid_later_handle(self):
        client=Client();client.rows[0]['handle']='invalid handle'
        backend=branches.TCPBranchBackend(client,bindings=BINDINGS)
        with self.assertRaises(branches.BranchBatchError):
            backend.evaluate(backend.seed(),plans())
        self.assertIn(('branch_drop',dict(handle='authored.3')),client.calls)
        self.assertEqual(backend.handles,{'authored.1'})
        backend.close()

    def test_raw_diagnostic_bound_and_detachment(self):
        raw=dict(results=[dict(detail='authored')])
        error=branches.BranchBatchError('failed',raw_branch_batch=raw)
        raw['results'][0]['detail']='changed'
        self.assertEqual(error.raw_branch_batch['results'][0]['detail'],'authored')
        huge=branches.BranchBatchError('original failure',raw_branch_batch={'large':'x'*(4*1024*1024)})
        self.assertEqual(str(huge),'original failure')
        self.assertIsNone(huge.raw_branch_batch)
        self.assertIn('four MiB',huge.raw_branch_batch_error)


if __name__=='__main__':
    unittest.main()
