"""Authored Git config preservation; never writes or logs inherited values."""
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from scripts.check_environment import normalized_test_environment


def authored_environment(values):
    result = {k: v for k, v in os.environ.items()
              if k not in ('GIT_CONFIG_COUNT', 'GIT_CONFIG_PARAMETERS')
              and not k.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_'))}
    result.update(GIT_CONFIG_COUNT=str(len(values)), GIT_CONFIG_NOSYSTEM='1',
                  GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    for index, value in enumerate(values):
        result[f'GIT_CONFIG_KEY_{index}'] = 'authored.value'
        result[f'GIT_CONFIG_VALUE_{index}'] = value
    return result


def inherited_digest():
    return hashlib.sha256(json.dumps(dict(os.environ), sort_keys=True).encode()).digest()


def native_empty_state():
    if os.name != 'nt':
        return None
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetEnvironmentVariableW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong)
    buffer = ctypes.create_unicode_buffer(65536)
    ctypes.set_last_error(0)
    length = kernel.GetEnvironmentVariableW('GIT_CONFIG_VALUE_0', buffer, len(buffer))
    return length, ctypes.get_last_error()


class CheckEnvironmentTests(unittest.TestCase):
    def test_launcher_uses_only_unittest_and_forwards_child_exit_code(self):
        from scripts import check_environment
        synthetic = {'AUTHORED': 'only-test-values'}
        for arguments, suffix in (([], ['discover', '-s', 'tests', '-p', 'test_*.py', '-v']),
                                  (['tests.test_check_environment'], ['tests.test_check_environment'])):
            with patch.object(check_environment, 'normalized_test_environment', return_value=synthetic), \
                    patch.object(check_environment.subprocess, 'run', return_value=SimpleNamespace(returncode=7)) as run:
                self.assertEqual(check_environment.main(arguments), 7)
                self.assertEqual(run.call_args.args[0], [sys.executable, '-m', 'unittest', *suffix])
                self.assertEqual(run.call_args.kwargs['env'], synthetic)

    def test_copy_only_preserves_parent_mapping_and_native_empty_state(self):
        python_before, native_before = inherited_digest(), native_empty_state()
        original = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'authored.value',
                    'GIT_CONFIG_VALUE_0': '', 'UNRELATED': 'retained'}
        normalized = normalized_test_environment(original, windows=True)
        self.assertEqual(normalized, {'GIT_CONFIG_PARAMETERS': "'authored.value'=''", 'UNRELATED': 'retained'})
        self.assertIn('GIT_CONFIG_COUNT', original)
        self.assertTrue(inherited_digest() == python_before)
        self.assertTrue(native_empty_state() == native_before)

    def test_nonwindows_and_zero_count_are_detached_without_conversion(self):
        original = {'GIT_CONFIG_COUNT': '0', 'GIT_CONFIG_PARAMETERS': "'authored.flag'="}
        for windows in (False, True):
            result = normalized_test_environment(original, windows=windows)
            self.assertEqual(result, original)
            self.assertIsNot(result, original)

    def test_malformed_input_fails_without_echoing_values(self):
        secret = 'AUTHORED_VALUE_MUST_NOT_APPEAR'
        cases = [dict(GIT_CONFIG_COUNT='bad'), dict(GIT_CONFIG_COUNT='-1'),
                 dict(GIT_CONFIG_COUNT='2147483648'), dict(GIT_CONFIG_COUNT='1'),
                 dict(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='authored.value'),
                 dict(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='', GIT_CONFIG_VALUE_0=secret),
                 dict(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='authored.value', GIT_CONFIG_VALUE_0=secret+'\0'),
                 dict(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='authored.value', GIT_CONFIG_VALUE_0='',
                      GIT_CONFIG_PARAMETERS=" 'authored.invalid'='"+secret+"'")]
        for environment in cases:
            with self.subTest(keys=sorted(environment)):
                with self.assertRaises(ValueError) as caught:
                    normalized_test_environment(environment, windows=True)
                self.assertNotIn(secret, str(caught.exception))

    @unittest.skipUnless(shutil.which('git'), 'Git required for config semantic checks')
    def test_actual_git_roundtrips_empty_quoting_unicode_and_order(self):
        values = ['', "apostrophe' ! slash\\ spaces\tline\nnext 日本 $(literal)", 'last-array']
        original = authored_environment(values)
        existing = "'authored.value'='existing-wins' 'authored.boolean'= "
        original['GIT_CONFIG_PARAMETERS'] = existing
        normalized = normalized_test_environment(original, windows=True)
        self.assertTrue(normalized['GIT_CONFIG_PARAMETERS'].endswith(existing))
        for environment in (original, normalized):
            result = subprocess.run(['git', 'config', '--null', '--get-all', 'authored.value'],
                                    env=environment, capture_output=True, check=True)
            self.assertEqual(result.stdout, b''.join(v.encode()+b'\0' for v in values+['existing-wins']))
            boolean = subprocess.run(['git', 'config', '--bool', '--get', 'authored.boolean'],
                                     env=environment, capture_output=True, check=True)
            self.assertEqual(boolean.stdout.strip(), b'true')
            cli = subprocess.run(['git', '-c', 'authored.value=cli', 'config', '--get', 'authored.value'],
                                 env=environment, capture_output=True, check=True)
            self.assertEqual(cli.stdout.strip(), b'cli')

    @unittest.skipUnless(os.name == 'nt' and shutil.which('git'), 'Windows/Git regression')
    def test_normalized_child_survives_environment_clear_and_restore(self):
        environment = normalized_test_environment(authored_environment(['']), windows=True)
        code = """import os,subprocess
from unittest.mock import patch
def read():
    r=subprocess.run(['git','config','--null','--get','authored.value'],capture_output=True)
    assert r.returncode==0 and r.stdout==b'\\0', 'authored Git environment failed'
read()
with patch.dict(os.environ,dict(os.environ),clear=True):read()
read()
print('passed')
"""
        before = inherited_digest(), native_empty_state()
        result = subprocess.run([sys.executable, '-c', code], env=environment,
                                capture_output=True, text=True, timeout=15, check=True)
        self.assertEqual(result.stdout.strip(), 'passed')
        self.assertTrue(before == (inherited_digest(), native_empty_state()))


if __name__ == '__main__':
    unittest.main()
