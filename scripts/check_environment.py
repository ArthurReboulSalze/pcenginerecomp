"""Preserve inherited Git settings in a Windows test subprocess environment.

Windows Python's environment clear/update can drop native empty-valued entries.
Git then rejects COUNT/KEY/VALUE configuration if one of those values was empty.
Only a detached child environment changes; SDK admission stays unchanged.
Configuration values are never logged or written to files.
"""
import os
import re
from pathlib import Path
import subprocess
import sys


def _quote(value):
    # Git v2.50.1 quote.c sq_quote_buf/sq_dequote_step, not shell execution:
    # https://github.com/git/git/blob/v2.50.1/quote.c
    return "'" + ''.join("'\\" + c + "'" if c in "'!" else c for c in value) + "'"


def normalized_test_environment(environment, *, windows=None):
    """Return a detached environment retaining Git configuration order/values.

    Git parses COUNT before PARAMETERS (config.c git_config_from_parameters).
    Prefix converted entries so existing PARAMETERS retains its precedence:
    https://github.com/git/git/blob/v2.50.1/config.c
    """
    result = dict(environment)
    windows = os.name == 'nt' if windows is None else windows
    if type(windows) is not bool:
        raise ValueError('Windows environment selection requires a boolean')
    if not windows or 'GIT_CONFIG_COUNT' not in result:
        return result
    raw = result['GIT_CONFIG_COUNT']
    if type(raw) is not str or len(raw) > 32767:
        raise ValueError('Invalid inherited Git configuration count')
    # strtoul accepts leading whitespace/sign; Git subsequently gates INT_MAX.
    match = re.fullmatch(r'[ \t\n\r\v\f]*([+-]?)([0-9]+)', raw) if raw else None
    if raw and match is None:
        raise ValueError('Invalid inherited Git configuration count')
    digits = (match[2].lstrip('0') or '0') if match else '0'
    if len(digits) > 10:
        raise ValueError('Invalid inherited Git configuration count')
    count = int(digits)
    if count > 2147483647 or (match and match[1] == '-' and count) or count > len(result) // 2:
        raise ValueError('Invalid inherited Git configuration count')
    if not count:
        return result
    existing = result.get('GIT_CONFIG_PARAMETERS', '')
    if type(existing) is not str or '\0' in existing or (existing and not existing.startswith("'")):
        raise ValueError('Invalid inherited Git configuration parameters')
    converted = []
    for index in range(count):
        key_name, value_name = f'GIT_CONFIG_KEY_{index}', f'GIT_CONFIG_VALUE_{index}'
        if key_name not in result or value_name not in result:
            raise ValueError('Incomplete inherited Git configuration entry')
        key, value = result[key_name], result[value_name]
        if type(key) is not str or type(value) is not str or not key or '\0' in key or '\0' in value:
            raise ValueError('Invalid inherited Git configuration entry')
        converted.append(_quote(key) + '=' + _quote(value))
    result['GIT_CONFIG_PARAMETERS'] = ' '.join(converted) + (' ' + existing if existing else '')
    del result['GIT_CONFIG_COUNT']
    for index in range(count):
        del result[f'GIT_CONFIG_KEY_{index}']
        del result[f'GIT_CONFIG_VALUE_{index}']
    return result


def main(arguments=None):
    """Launch unittest in a normalized child; no shell or arbitrary executable."""
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    if not arguments:
        arguments = ['discover', '-s', 'tests', '-p', 'test_*.py', '-v']
    result = subprocess.run([sys.executable, '-m', 'unittest', *arguments],
        cwd=Path(__file__).resolve().parent.parent,
        env=normalized_test_environment(os.environ))
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
