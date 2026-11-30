"""History derivation memo: reuse only on exact inputs, never in place of a hash check."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import history, observations
from test_history import capture, row


class HistoryMemoTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.memo = self.root/'memo'
        environment = patch.dict(os.environ, {history.MEMO_ENV: str(self.memo)})
        environment.start()
        self.addCleanup(environment.stop)
        paths = []
        for index, rows in enumerate(([row(), row(0x4002, (0xE8,))], [row(0x4003, (0x80, 0xFE), native=2)])):
            path = self.root/f'capture-{index}.json'
            path.write_bytes(json.dumps(capture(rows)).encode())
            paths.append(path)
        self.admitted = history.compose_history(paths, self.root/'history')
        self.index = self.admitted.index_path

    def memos(self):
        return sorted(self.memo.glob('*.json'))

    def derive_forbidden(self):
        return patch.object(history, '_derive_raw_observations',
                            side_effect=AssertionError('memo hit re-derived the captures'))

    def facts(self, admitted):
        return admitted.instructions, admitted.input_metadata, admitted.accounting, admitted.artifact_bindings

    def test_identical_inputs_reuse_the_proof_and_admit_identical_facts(self):
        self.assertEqual(len(self.memos()), 1)  # Written by composition's own full admission.
        full = history.load_history(self.index)
        with self.derive_forbidden():
            reused = history.load_history(self.index)
        self.assertEqual(self.facts(reused), self.facts(full))
        reused.revalidate()

    def test_full_derivation_ignores_the_memo(self):
        with history.full_derivation(), patch.object(history, '_derive_raw_observations',
                wraps=history._derive_raw_observations) as derive:
            history.load_history(self.index)
        self.assertEqual(derive.call_count, 1)

    def test_changed_original_catalogue_or_index_still_refuses(self):
        root = self.index.parent
        capture_path = next((root/'captures').iterdir())
        shard = next((root/'catalogue').iterdir())
        for target in (capture_path, shard, self.index):
            with self.subTest(target=target.parent.name):
                original = target.read_bytes()
                changed = bytearray(original)
                changed[len(changed)//2] ^= 1
                target.write_bytes(bytes(changed))
                try:
                    with self.assertRaises(ValueError):
                        history.load_history(self.index)
                finally:
                    target.write_bytes(original)
        history.load_history(self.index)

    def test_a_forged_catalogue_with_rehashed_index_is_rederived_and_refused(self):
        root = self.index.parent
        index = json.loads(self.index.read_bytes())
        old = root/'catalogue'/(index['catalogue'][0]['sha256']+'.jsonl')
        lines = old.read_bytes().splitlines(keepends=True)
        value = json.loads(lines[0])
        value['native_hits'] += 1
        lines[0] = observations._canonical(value)+b'\n'
        raw = b''.join(lines)
        import hashlib
        digest = hashlib.sha256(raw).hexdigest()
        old.unlink()
        (root/'catalogue'/(digest+'.jsonl')).write_bytes(raw)
        index['catalogue'][0].update(sha256=digest, size_bytes=len(raw))
        index['catalogue_sha256'] = hashlib.sha256(raw).hexdigest()
        self.index.write_bytes(observations._canonical(index)+b'\n')
        with patch.object(history, '_derive_raw_observations', wraps=history._derive_raw_observations) as derive:
            with self.assertRaisesRegex(ValueError, 'catalogue rows'):
                history.load_history(self.index)
        self.assertEqual(derive.call_count, 1)

    def test_damaged_or_foreign_memos_are_misses(self):
        path = self.memos()[0]
        value = json.loads(path.read_bytes())
        for damage in (lambda v: v.update(identity_count=v['identity_count']+1),
                       lambda v: v['historical_totals'].update(native_hits=99),
                       lambda v: v.update(schema=2),
                       lambda v: v.update(key='0'*64)):
            with self.subTest(damage=damage):
                broken = json.loads(json.dumps(value))
                damage(broken)
                path.write_bytes(json.dumps(broken).encode())
                with patch.object(history, '_derive_raw_observations', wraps=history._derive_raw_observations) as derive:
                    history.load_history(self.index)
                self.assertEqual(derive.call_count, 1)
        path.write_bytes(b'not json')
        history.load_history(self.index)
        self.assertEqual(json.loads(path.read_bytes())['key'], path.stem)  # Rewritten after a full derivation.

    def test_a_different_toolkit_source_never_reuses_a_memo(self):
        with patch.object(history, '_code_identity', return_value='f'*64), \
                patch.object(history, '_derive_raw_observations', wraps=history._derive_raw_observations) as derive:
            history.load_history(self.index)
        self.assertEqual(derive.call_count, 1)
        self.assertEqual(len(self.memos()), 2)

    def test_off_writes_nothing(self):
        for path in self.memos():
            path.unlink()
        with patch.dict(os.environ, {history.MEMO_ENV: 'off'}):
            history.load_history(self.index)
        self.assertEqual(self.memos(), [])


if __name__ == '__main__':
    unittest.main()
