"""Real authored lowering, operation-local reuse, and fresh raw-closure refusals.

These tests emit translated C++, not compiled consumers or execution evidence.
The tiny authored SDK fixture supplies identity bytes only; no SDK is imported.
"""
import copy
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import tomllib
import unittest
from unittest.mock import patch

from pcerecomp import checkpoint_continuation as continuation, emitter, history, observations, prepare, project
from pcerecomp.verification_epoch import current_epoch, verified_input_epoch
from tests import test_project
from tests.test_history import capture, row


def actual_consumer(owner, *, rows=None, mode='history', **emission):
    fixture=test_project.ConsumerProjectTests();fixture.setUp();owner.addCleanup(fixture.doCleanups)
    root=fixture.root;source=root/'authored-capture.json'
    source.write_text(json.dumps(capture([row()] if rows is None else rows,abi=project.ABI)),encoding='utf-8')
    module=root/'generated'
    options=dict(partition_layout='stable',**emission)
    config=tomllib.loads(fixture.text)
    binding=None
    if mode=='history':
        admitted=history.compose_history([source],root/'history')
        selected=admitted.index_path
        emitter.emit_history(selected,module,**options)
        binding=('observation_history',selected,admitted.index_sha256)
    elif mode=='profile':
        value=observations.compose_observation_profile([source])
        selected=root/'profile.json';selected.write_bytes(observations._canonical(value)+b'\n')
        emitter.emit_observation_profile(value,module,project.sha256(selected),**options)
        binding=('observation_profile',selected,project.sha256(selected))
    else:
        assert mode=='capture';selected=source
        emitter.emit_capture(json.loads(source.read_bytes()),module,project.sha256(source),**options)
    config['module']=dict(source=dict(path='generated/module.cpp',sha256=project.sha256(module/'module.cpp')),
        manifest=dict(path='generated/module.json',sha256=project.sha256(module/'module.json')))
    if binding is not None:
        name,path,digest=binding
        config['module'][name]=dict(path=path.relative_to(root).as_posix(),sha256=digest)
    fixture.descriptor.write_text(prepare._toml(config),encoding='utf-8',newline='\n')
    checked=fixture.verify()
    return SimpleNamespace(fixture=fixture,root=root,source=source,observations=selected,module=module,
        checked=checked,mode=mode,emitter={'history':'emit_history','profile':'emit_observation_profile','capture':'emit_capture'}[mode])


def proof(bundle, **arguments):
    return continuation._reemit(bundle.checked,bundle.observations,arguments)


def alter_same_metadata(path):
    before=path.stat();raw=path.read_bytes()
    assert raw
    path.write_bytes(bytes([raw[0]^1])+raw[1:])
    os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
    assert path.stat().st_size==before.st_size and path.stat().st_mtime_ns==before.st_mtime_ns


def file_bytes(root):
    return {path.relative_to(root).as_posix():path.read_bytes() for path in root.rglob('*') if path.is_file()}


class LoweringEpochTests(unittest.TestCase):
    def test_first_real_translation_reuses_only_inside_one_outer_epoch(self):
        bundle=actual_consumer(self)
        original=file_bytes(bundle.root)
        # This is actual operation lowering, including guarded source checks.
        translated='\n'.join(p.read_text() for p in bundle.module.glob('*.cpp'))
        self.assertIn('s.a',translated)
        self.assertNotIn('interpret_one',translated)
        expected=dict(policy='exact-sdk-reemission-v1',manifest_sha256=project.sha256(bundle.module/'module.json'))
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with verified_input_epoch() as epoch:
                first=proof(bundle);self.assertEqual(first,expected)
                first['policy']='caller-mutated-copy'
                with verified_input_epoch():self.assertEqual(proof(bundle),expected)
                self.assertEqual(proof(bundle),expected)
                self.assertEqual(emitted.call_count,1)
            self.assertEqual(epoch._proofs,{})
            self.assertEqual(epoch._entries,{})
            self.assertIsNone(current_epoch())
            self.assertEqual(proof(bundle),expected);self.assertEqual(proof(bundle),expected)
            self.assertEqual(emitted.call_count,3)
            with verified_input_epoch():
                self.assertEqual(proof(bundle),expected);self.assertEqual(proof(bundle),expected)
            self.assertEqual(emitted.call_count,4)
        self.assertEqual(file_bytes(bundle.root),original)

    def test_capture_history_and_profile_each_run_real_producer_then_reuse(self):
        for mode in ('capture','history','profile'):
            bundle=actual_consumer(self,mode=mode)
            with self.subTest(mode=mode),patch.object(emitter,bundle.emitter,wraps=getattr(emitter,bundle.emitter)) as emitted:
                with verified_input_epoch():self.assertEqual(proof(bundle),proof(bundle))
                self.assertEqual(emitted.call_count,1)

    def test_identical_module_bytes_in_different_namespaces_have_separate_proofs(self):
        left,right=actual_consumer(self),actual_consumer(self)
        self.assertEqual((left.module/'module.json').read_bytes(),(right.module/'module.json').read_bytes())
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with verified_input_epoch():
                a=proof(left);b=proof(right)
                self.assertEqual(a,b)
                self.assertEqual(proof(left),a);self.assertEqual(proof(right),b)
            self.assertEqual(emitted.call_count,2)

    def test_same_bytes_in_an_extra_capture_alias_bind_both_actual_paths(self):
        bundle=actual_consumer(self,mode='capture')
        alias=bundle.root/'capture-alias.json';alias.write_bytes(bundle.observations.read_bytes())
        with patch.object(emitter,'emit_capture',wraps=emitter.emit_capture) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    original=proof(bundle)
                    self.assertEqual(continuation._reemit(bundle.checked,alias,{}),original)
                    self.assertEqual(emitted.call_count,2)
                    alter_same_metadata(alias)
                    with self.assertRaises(ValueError):continuation._reemit(bundle.checked,alias,{})
                    with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
            self.assertEqual(emitted.call_count,2)
            self.assertEqual(epoch._proofs,{})

    def test_alternate_relative_history_graph_stays_fresh_and_cannot_borrow_member_callbacks(self):
        bundle=actual_consumer(self)
        alternate=bundle.root/'alternate-history';shutil.copytree(bundle.root/'history',alternate)
        alias=alternate/'history.json'
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    expected=proof(bundle);self.assertEqual(proof(bundle),expected)
                    self.assertEqual(emitted.call_count,1)
                    self.assertEqual(continuation._reemit(bundle.checked,alias,{}),expected)
                    self.assertEqual(continuation._reemit(bundle.checked,alias,{}),expected)
                    self.assertEqual(emitted.call_count,3)
                    alter_same_metadata(next((alternate/'captures').iterdir()))
                    with self.assertRaises(ValueError):continuation._reemit(bundle.checked,alias,{})
                    with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
            self.assertEqual(epoch._proofs,{})

    def test_full_checked_fresh_fallback_revalidates_before_another_emission(self):
        for fallback in ('history-alias','noncanonical-arguments'):
            bundle=actual_consumer(self)
            alternate=bundle.root/'alternate-history';shutil.copytree(bundle.root/'history',alternate)
            alias=alternate/'history.json'
            with self.subTest(fallback=fallback),patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
                with self.assertRaises(ValueError):
                    with verified_input_epoch() as epoch:
                        proof(bundle);self.assertEqual(emitted.call_count,1)
                        if fallback=='history-alias':
                            alter_same_metadata(bundle.fixture.tool/'pcerecomp/logic.py')
                            selected,arguments=alias,{}
                        else:
                            alter_same_metadata(bundle.root/'program.bin')
                            selected,arguments=bundle.observations,{'image_path':bundle.root/'program.bin'}
                        with self.assertRaises(ValueError):
                            continuation._reemit(bundle.checked,selected,arguments)
                        self.assertEqual(emitted.call_count,1)
                        with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
                self.assertEqual(epoch._proofs,{})

    def test_minimal_unadmitted_checked_graph_stays_fresh_inside_epoch(self):
        bundle=actual_consumer(self)
        minimal=dict(files=bundle.checked['files'])
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with verified_input_epoch():
                one=continuation._reemit(minimal,bundle.observations,{})
                self.assertEqual(continuation._reemit(minimal,bundle.observations,{}),one)
            self.assertEqual(emitted.call_count,2)

    def assert_poisoned_hit(self, mutate, *, mode='history'):
        bundle=actual_consumer(self,mode=mode)
        with patch.object(emitter,bundle.emitter,wraps=getattr(emitter,bundle.emitter)) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    proof(bundle);self.assertEqual(emitted.call_count,1)
                    mutate(bundle)
                    with self.assertRaises(ValueError):proof(bundle)
                    with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
            self.assertEqual(emitted.call_count,1)
            self.assertEqual(epoch._proofs,{})
        self.assertIsNone(current_epoch())

    def test_bound_payload_descriptor_sdk_cpp_and_header_same_size_mtime_edits_refuse(self):
        targets=[lambda b:b.root/'program.bin',lambda b:b.fixture.descriptor,
            lambda b:b.fixture.tool/'pcerecomp/logic.py',lambda b:next(b.module.glob('*.cpp')),
            lambda b:next(b.module.glob('*.hpp'))]
        for index,target in enumerate(targets):
            with self.subTest(target=index):self.assert_poisoned_hit(lambda b:alter_same_metadata(target(b)))

    def test_source_history_and_extra_raw_capture_same_size_mtime_edits_refuse(self):
        self.assert_poisoned_hit(lambda b:alter_same_metadata(next((b.root/'history/captures').iterdir())))
        self.assert_poisoned_hit(lambda b:alter_same_metadata(b.observations),mode='capture')
        self.assert_poisoned_hit(lambda b:alter_same_metadata(b.observations),mode='profile')

    def test_source_generated_and_sdk_member_additions_and_removals_refuse(self):
        mutations=[lambda b:(b.root/'history/captures/unlisted.json').write_bytes(b'{}'),
            lambda b:next((b.root/'history/captures').iterdir()).unlink(),
            lambda b:(b.module/'unlisted.hpp').write_bytes(b'// authored\n'),
            lambda b:(b.module/'unlisted.cpp').write_bytes(b'// authored\n'),
            lambda b:next(b.module.glob('*.hpp')).unlink(),
            lambda b:(b.fixture.tool/'pcerecomp/new.py').write_bytes(b'# authored\n'),
            lambda b:(b.fixture.tool/'pcerecomp/logic.py').unlink()]
        for index,mutate in enumerate(mutations):
            with self.subTest(change=index):self.assert_poisoned_hit(mutate)

    def test_initial_unlisted_code_sibling_edit_refuses_before_key_drift_can_emit_again(self):
        for suffix in ('hpp','h','inc','cpp'):
            bundle=actual_consumer(self)
            unused=bundle.module/('initial-unused.'+suffix);unused.write_bytes(b'// initial authored code sibling\n')
            with self.subTest(suffix=suffix),patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
                with self.assertRaises(ValueError):
                    with verified_input_epoch() as epoch:
                        proof(bundle);self.assertEqual(emitted.call_count,1)
                        alter_same_metadata(unused)
                        with self.assertRaises(ValueError):proof(bundle)
                        self.assertEqual(emitted.call_count,1)
                        with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
                self.assertEqual(epoch._proofs,{})

    def test_mutable_checked_options_cannot_borrow_an_old_success(self):
        self.assert_poisoned_hit(lambda b:b.checked['config']['runtime'].__setitem__('joypad',6))
        self.assert_poisoned_hit(lambda b:b.checked['config']['limits'].__setitem__('steps',201))

    def test_mutation_during_first_real_emission_refuses_and_never_stores_proof(self):
        for kind in ('capture','cpp','member','sdk'):
            bundle=actual_consumer(self)
            actual=emitter.emit_history
            def changed(*args,**kwargs):
                result=actual(*args,**kwargs)
                if kind=='capture':alter_same_metadata(next((bundle.root/'history/captures').iterdir()))
                elif kind=='cpp':alter_same_metadata(next(bundle.module.glob('*.cpp')))
                elif kind=='member':(bundle.module/'appeared.hpp').write_bytes(b'// authored\n')
                else:alter_same_metadata(bundle.fixture.tool/'pcerecomp/logic.py')
                return result
            with self.subTest(kind=kind),patch.object(emitter,'emit_history',side_effect=changed) as emitted:
                with self.assertRaises(ValueError):
                    with verified_input_epoch() as epoch:
                        with self.assertRaises(ValueError):proof(bundle)
                        self.assertEqual(epoch._proofs,{})
                        with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
                self.assertEqual(emitted.call_count,1)

    def test_changed_raw_input_before_first_miss_stops_before_the_emitter(self):
        bundle=actual_consumer(self)
        alter_same_metadata(next(bundle.module.glob('*.cpp')))
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    with self.assertRaises(ValueError):proof(bundle)
                    self.assertEqual(epoch._proofs,{})
                    with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
            emitted.assert_not_called()

    def test_successful_outer_and_nested_exit_recheck_even_without_another_hit(self):
        for nested in (False,True):
            bundle=actual_consumer(self,mode='capture')
            with self.subTest(nested=nested),self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    proof(bundle)
                    if nested:
                        with verified_input_epoch():alter_same_metadata(bundle.observations)
                    else:alter_same_metadata(bundle.observations)
            self.assertEqual(epoch._proofs,{})
            self.assertIsNone(current_epoch())

    def test_real_emitter_failure_is_not_success_and_caught_failure_poisons_scope(self):
        bundle=actual_consumer(self)
        with patch.object(emitter,'emit_history',side_effect=ValueError('authored emitter failure')) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    with self.assertRaisesRegex(ValueError,'authored emitter failure'):proof(bundle)
                    self.assertEqual(epoch._proofs,{})
                    with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
            self.assertEqual(emitted.call_count,1)
        self.assertEqual(epoch._proofs,{})
        # The failed capability ended; a new standalone attempt is genuinely fresh.
        self.assertEqual(proof(bundle)['policy'],'exact-sdk-reemission-v1')

    def test_caught_nested_exception_poisons_warmed_proof_and_close_clears_it(self):
        bundle=actual_consumer(self)
        with self.assertRaisesRegex(ValueError,'failed'):
            with verified_input_epoch() as epoch:
                proof(bundle)
                try:
                    with verified_input_epoch():raise RuntimeError('authored nested failure')
                except RuntimeError:pass
                proof(bundle)
        self.assertEqual(epoch._proofs,{})
        with self.assertRaisesRegex(ValueError,'closed'):epoch.revalidate()
        self.assertIsNone(current_epoch())

    def test_stored_validator_cannot_be_replaced_by_a_weaker_hit_callback(self):
        bundle=actual_consumer(self)
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    checked=bundle.fixture.verify();validate=epoch.project_revalidator(checked)
                    first=epoch.proven_derivation('test-real-lowering',lambda:proof(bundle),validate)
                    self.assertEqual(first['policy'],'exact-sdk-reemission-v1')
                    alter_same_metadata(bundle.root/'program.bin')
                    with self.assertRaises(ValueError):
                        epoch.proven_derivation('test-real-lowering',lambda:proof(bundle),lambda:None)
            self.assertEqual(emitted.call_count,1)
            self.assertEqual(epoch._proofs,{})

    def test_successful_real_producer_with_failed_after_validator_is_not_cached(self):
        bundle=actual_consumer(self)
        with patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    checked=bundle.fixture.verify();base=epoch.project_revalidator(checked);calls=0
                    def validate():
                        nonlocal calls
                        calls+=1;base()
                        if calls==2:raise ValueError('authored after-producer refusal')
                    with self.assertRaisesRegex(ValueError,'after-producer refusal'):
                        epoch.proven_derivation('test-after-validation',lambda:proof(bundle),validate)
                    self.assertNotIn('test-after-validation',epoch._proofs)
                    with self.assertRaisesRegex(ValueError,'failed'):proof(bundle)
            self.assertEqual(emitted.call_count,1)
            self.assertEqual(epoch._proofs,{})

    def test_project_callback_requires_an_admitted_typed_snapshot_not_a_path_token_dict(self):
        bundle=actual_consumer(self)
        with self.assertRaises(ValueError):
            with verified_input_epoch() as epoch:
                with self.assertRaises(ValueError):epoch.project_revalidator(bundle.checked)
        self.assertEqual(epoch._proofs,{})
        # A JSON dictionary resembling a serializer's internal Path token must
        # not compare equal to a real Path object in the admitted project.
        with self.assertRaises(ValueError):
            with verified_input_epoch() as epoch:
                checked=bundle.fixture.verify();forged=copy.deepcopy(checked)
                path=checked['files']['module_source']
                forged['files']['module_source']={'pce_absolute_path':os.path.abspath(path)}
                with self.assertRaises(ValueError):epoch.project_revalidator(forged)
        self.assertEqual(epoch._proofs,{})


if __name__=='__main__':unittest.main()
