"""Authored continuation final-seal refusal; no binaries or probes execute."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from pcerecomp import checkpoint_continuation as continuation
from pcerecomp.verification_epoch import VerifiedInputEpoch, current_epoch
from tests import test_project


class ContinuationEpochTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_project.ConsumerProjectTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root

    def alter_payload(self):
        path = self.root/'program.bin'
        stamp = path.stat()
        path.write_bytes(b'\x00'+path.read_bytes()[1:])
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    def test_final_seal_failure_revokes_permit_and_preserves_unissued_receipt(self):
        output = self.root/'admission'
        original = dict(identity='a'*64, sha256='b'*64)
        binding = dict(authored_fixture=True)
        source = dict(host=dict(checkpoint=dict(resumed=True, origin=dict(sha256='b'*64),
            window=dict(ticks=0,native_steps=0,interpreter_steps=0)), checkpoint_identity='a'*64))
        destination = dict(host=dict(native_steps=0,interpreter_steps=0,checkpoint_identity='c'*64))
        issued = []
        revalidate = VerifiedInputEpoch.revalidate
        def seal(epoch):
            receipt = output/'receipt.json'
            if (output/'permit.pcecp').exists() and receipt.exists() and not issued:
                issued.append(receipt.read_bytes())
                self.alter_payload()
            return revalidate(epoch)
        def admit(*args):
            self.fixture.verify()
            return None, None, binding
        with patch.object(continuation,'_checkpoint',return_value=original), \
             patch.object(continuation,'_admit',side_effect=admit), \
             patch.object(continuation.project,'prepare_launch',return_value=dict(command=['authored-no-execution'])), \
             patch.object(continuation,'_probe',side_effect=[dict(status=source),dict(status=destination)]) as probes, \
             patch.object(VerifiedInputEpoch,'revalidate',new=seal):
            with self.assertRaises(ValueError):
                continuation.create_continuation(self.fixture.descriptor,self.root/'source-build',
                    self.fixture.descriptor,self.root/'destination-build',self.root/'source-observations',
                    self.root/'destination-observations',self.root,'source.pcec',output)
        self.assertEqual(probes.call_count,2)
        self.assertEqual(len(issued),1)
        self.assertFalse((output/'permit.pcecp').exists())
        self.assertEqual((output/'unissued-receipt.json').read_bytes(),issued[0])
        unissued=json.loads(issued[0]);self.assertIs(unissued['migration_authorized'],True)
        failure=json.loads((output/'receipt.json').read_bytes())
        self.assertIs(failure['migration_authorized'],False)
        self.assertIs(failure['qualified'],False)
        self.assertIs(failure['execution_evidence'],False)
        self.assertIsNone(current_epoch())

    def test_launch_final_seal_failure_never_returns_argv_or_modifies_receipt(self):
        receipt=self.root/'receipt.json';receipt.write_bytes(b'authored retained receipt\n')
        def prepared(*args,**kwargs):
            self.fixture.verify()
            self.alter_payload()
            return dict(command=['authored-must-not-be-returned'])
        with patch.object(continuation,'_prepare_continuation_launch',side_effect=prepared):
            with self.assertRaises(ValueError):
                continuation.prepare_continuation_launch(receipt)
        self.assertEqual(receipt.read_bytes(),b'authored retained receipt\n')
        self.assertIsNone(current_epoch())

    def test_racing_existing_output_is_not_this_operations_property(self):
        output=self.root/'someone-else'
        def other_owner(*args,**kwargs):
            output.mkdir()
            (output/'permit.pcecp').write_bytes(b'other operation permit\n')
            (output/'receipt.json').write_bytes(b'other operation receipt\n')
            raise ValueError('requires a new output directory')
        with patch.object(continuation,'_create_continuation',side_effect=other_owner):
            with self.assertRaises(ValueError):
                continuation.create_continuation(None,None,None,None,None,None,None,None,output)
        self.assertEqual((output/'permit.pcecp').read_bytes(),b'other operation permit\n')
        self.assertEqual((output/'receipt.json').read_bytes(),b'other operation receipt\n')
        self.assertFalse((output/'unissued-receipt.json').exists())

    def test_final_seal_keyboard_interrupt_retires_only_owned_artifacts(self):
        output=self.root/'interrupted';issued=b'{"authored_unissued_fixture":true}\n'
        def reserve(*args,**kwargs):
            output.mkdir();kwargs['_reservation']['owned']=True
            (output/'permit.pcecp').write_bytes(b'authored unissued permit\n')
            (output/'receipt.json').write_bytes(issued)
            return dict(authored_fixture=True)
        with patch.object(continuation,'_create_continuation',side_effect=reserve), \
             patch.object(VerifiedInputEpoch,'revalidate',side_effect=KeyboardInterrupt('authored interrupt')):
            with self.assertRaises(KeyboardInterrupt):
                continuation.create_continuation(None,None,None,None,None,None,None,None,output)
        self.assertFalse((output/'permit.pcecp').exists())
        self.assertEqual((output/'unissued-receipt.json').read_bytes(),issued)
        failure=json.loads((output/'receipt.json').read_bytes())
        self.assertIs(failure['migration_authorized'],False)
        self.assertEqual(failure['error']['type'],'KeyboardInterrupt')
        self.assertIsNone(current_epoch())


# Lowering tests use real emitted source graphs. Package/compiler/probe boundaries
# are mocked and do not represent audited producer or runtime qualification.
import copy
from pcerecomp import emitter, project
from pcerecomp.verification_epoch import verified_input_epoch
from tests.test_lowering_epoch import actual_consumer, alter_same_metadata, proof
from tests.test_history import row
from tests import test_checkpoint_continuation as continuation_fixtures


class LoweringContinuationEpochTests(unittest.TestCase):
    def pair(self):
        source=actual_consumer(self)
        destination=actual_consumer(self,rows=[row(),row(0x4002,(0xA2,7))])
        bundles={str(b.fixture.descriptor.resolve()):b for b in (source,destination)}
        def package(descriptor,build):
            bundle=bundles[str(Path(descriptor).resolve())]
            tag='a' if bundle is source else 'b'
            binary=Path(build)/'pce-consumer.exe'
            built=dict(binary=str(binary),output_files={'pce-consumer.exe':tag*64})
            return copy.deepcopy(bundle.checked),built,binary,tag*64
        original_identity=project.source_identity
        implementation_root=Path(continuation.__file__).resolve().parent.parent
        def sdk_identity(path):
            # Authenticate the tiny fixture SDK normally. Only _admit's check
            # that its *controller* is that SDK is replaced for this unit test.
            if Path(path).resolve()==implementation_root:return source.checked['tool_identity']
            return original_identity(path)
        arguments=(source.fixture.descriptor,source.root/'source-build',
                   destination.fixture.descriptor,destination.root/'destination-build',
                   source.observations,destination.observations)
        audit=dict(shared=dict(compiler='authored-boundary-only'),effective_policy=dict(flags=['-O2']))
        return source,destination,arguments,package,sdk_identity,audit

    def test_source_destination_each_lower_once_but_both_outer_audits_run_every_time(self):
        source,destination,args,package,identity,audit=self.pair()
        with patch.object(project,'_verified_package',side_effect=package) as packages, \
             patch.object(project,'source_identity',side_effect=identity), \
             patch.object(continuation,'_audit',return_value=audit) as audits, \
             patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with verified_input_epoch() as epoch:
                first=continuation._admit(*args)
                second=continuation._admit(*args)
                self.assertEqual(first,second)
                self.assertTrue(first[2]['comparison']['strict_additive'])
                self.assertEqual([x['policy'] for x in first[2]['lowering']],['exact-sdk-reemission-v1']*2)
                self.assertEqual(emitted.call_count,2)
                self.assertEqual(packages.call_count,4)
                self.assertEqual(audits.call_count,4)
            self.assertEqual(epoch._proofs,{})
            # No result is retained across outer operations or standalone calls.
            continuation._admit(*args);continuation._admit(*args)
            self.assertEqual(emitted.call_count,6)
            self.assertEqual(packages.call_count,8)
            self.assertEqual(audits.call_count,8)

    def test_changed_compiler_audit_after_warm_lowerings_still_refuses(self):
        source,destination,args,package,identity,audit=self.pair()
        calls=0
        def fresh_audit(*values):
            nonlocal calls
            calls+=1
            if calls==3:raise ValueError('authored compiled dependency changed')
            return copy.deepcopy(audit)
        with patch.object(project,'_verified_package',side_effect=package) as packages, \
             patch.object(project,'source_identity',side_effect=identity), \
             patch.object(continuation,'_audit',side_effect=fresh_audit), \
             patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaisesRegex(ValueError,'compiled dependency changed'):
                with verified_input_epoch() as epoch:
                    continuation._admit(*args)
                    continuation._admit(*args)
            self.assertEqual(emitted.call_count,2)
            self.assertEqual(packages.call_count,4)
            self.assertEqual(calls,3)
            self.assertEqual(epoch._proofs,{})

    def test_changed_package_after_warm_lowerings_is_not_hidden_by_reuse(self):
        source,destination,args,package,identity,audit=self.pair()
        calls=0
        def fresh_package(*values):
            nonlocal calls
            calls+=1
            if calls==3:raise ValueError('authored package bytes changed')
            return package(*values)
        with patch.object(project,'_verified_package',side_effect=fresh_package), \
             patch.object(project,'source_identity',side_effect=identity), \
             patch.object(continuation,'_audit',return_value=audit) as audits, \
             patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaisesRegex(ValueError,'package bytes changed'):
                with verified_input_epoch() as epoch:
                    continuation._admit(*args)
                    continuation._admit(*args)
            self.assertEqual(emitted.call_count,2)
            self.assertEqual(audits.call_count,2)
            self.assertEqual(calls,3)
            self.assertEqual(epoch._proofs,{})

    def test_mutated_destination_generated_header_refuses_before_a_new_audit(self):
        source,destination,args,package,identity,audit=self.pair()
        with patch.object(project,'_verified_package',side_effect=package), \
             patch.object(project,'source_identity',side_effect=identity), \
             patch.object(continuation,'_audit',return_value=audit) as audits, \
             patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    continuation._admit(*args)
                    alter_same_metadata(next(destination.module.glob('*.hpp')))
                    continuation._admit(*args)
            self.assertEqual(emitted.call_count,2)
            self.assertEqual(audits.call_count,2)
            self.assertEqual(epoch._proofs,{})

    def test_receipt_permit_is_read_again_despite_an_unrelated_warm_lowering_proof(self):
        bundle=actual_consumer(self)
        fixture=continuation_fixtures.CheckpointContinuationTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        receipt=fixture.admission_fixture()
        receipt['source_checkpoint']=continuation._checkpoint(fixture.checkpoint())
        path=fixture.write_admission(receipt)
        with patch.object(continuation,'_admit',return_value=(None,None,receipt['binding'])) as admitted, \
             patch.object(project,'prepare_launch',return_value=dict(command=[])) as planned, \
             patch.object(emitter,'emit_history',wraps=emitter.emit_history) as emitted:
            with self.assertRaises(ValueError):
                with verified_input_epoch() as epoch:
                    proof(bundle)
                    plan=continuation.prepare_continuation_launch(path)
                    self.assertIn('--checkpoint-continuation',plan['command'])
                    alter_same_metadata(fixture.root/'permit.pcecp')
                    with self.assertRaisesRegex(ValueError,'permit changed'):
                        continuation.prepare_continuation_launch(path)
            self.assertEqual(emitted.call_count,1)
            self.assertEqual(admitted.call_count,2)
            self.assertEqual(planned.call_count,1)
            self.assertEqual(epoch._proofs,{})


if __name__ == '__main__':
    unittest.main()
