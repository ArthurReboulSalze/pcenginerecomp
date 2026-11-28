"""Operation-local reuse of admitted graphs and successful proofs, with fresh checks.

An epoch is a scoped capability, never a timestamp or persistent validation
cache. Every hit and successful scope exit rereads its admitted raw closure.
Package/compiler/permit verification remains the caller's responsibility.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json
import os
from pathlib import Path

from .snapshots import SnapshotStore


_current = ContextVar('pce_verified_input_epoch', default=None)


def _checked_identity(value):
    def tagged(item):
        if isinstance(item, Path):
            return ['path', os.path.abspath(os.fspath(item))]
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise TypeError('Checked input object keys must be text')
            return ['dict', [[key, tagged(child)] for key, child in sorted(item.items())]]
        if type(item) in (list, tuple):
            return ['list' if type(item) is list else 'tuple', [tagged(child) for child in item]]
        if item is None:return ['null']
        for kind, label in ((bool, 'bool'), (int, 'int'), (float, 'float'), (str, 'str')):
            if type(item) is kind:return [label, item]
        raise TypeError('Unsupported checked input identity value')
    return json.dumps(tagged(value), separators=(',', ':'), allow_nan=False)


class VerifiedInputEpoch:
    def __init__(self):
        self._entries = {}
        self._proofs = {}
        self._deriving = set()
        self._closed = False
        self._failed = False

    def _active(self):
        if self._closed or self._failed:
            raise ValueError('Verified input epoch is closed or failed')

    def key(self, descriptor, allow_revision_override):
        self._active()
        return (os.path.abspath(os.fspath(descriptor)), allow_revision_override)

    def lookup(self, key):
        self._active()
        entry = self._entries.get(key)
        if entry is None:
            return None
        self._validate(entry)
        return deepcopy(entry[0])

    def admit(self, key, checked, descriptor_store, callbacks):
        self._active()
        store = SnapshotStore()
        for name, path in checked['files'].items():
            store.bind(path, expected_sha256=checked['identities'][name])
        if 'title_adapter' in checked['config']:
            root = checked['files']['title_adapter_source'].parent
            members = {path for name, path in checked['files'].items()
                       if name.startswith('title_adapter_')}
            def title_membership():
                actual = set()
                for path in root.rglob('*'):
                    if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
                        raise ValueError('Title input graph contains a new link')
                    if path.is_file():
                        actual.add(path)
                if actual != members:
                    raise ValueError('Title input graph membership changed within epoch')
            callbacks = (*callbacks, title_membership)
        entry = (deepcopy(checked), descriptor_store, store, tuple(callbacks))
        self._validate(entry)
        self._entries[key] = entry

    def project_revalidator(self, checked, *, missing_ok=False):
        """Return the exact admitted graph's validator, without running it.

        A missing probe is metadata-only, not a freshness claim. Proof admission
        invokes the returned callback at every required validation boundary.
        An existing descriptor with different checked inputs always poisons.
        """
        self._active()
        try:
            if type(missing_ok) is not bool:
                raise ValueError('Derivation missing-project selection requires a boolean')
            expected = _checked_identity(checked)
            descriptor = os.path.abspath(os.fspath(checked['descriptor']))
            found = False
            for key, entry in self._entries.items():
                if key[0] != descriptor:continue
                found = True
                if _checked_identity(entry[0]) == expected:
                    def validate():
                        self._active()
                        self._validate(entry)
                    return validate
            if missing_ok and not found:return None
            raise ValueError('Derivation proof requires the exact admitted project')
        except BaseException:
            self._failed = True
            raise

    def proven_derivation(self, key, producer, revalidate):
        """Reuse a successful proof only while its raw-input validator passes.

        Callers bind a namespaced key to every semantic input. Results are
        detached; no generated source or persistent/timestamp cache is kept.
        Compiler/package/permit admission remains separate from this proof.
        """
        self._active()
        try:
            if type(key) is not str or not key or not callable(producer) or not callable(revalidate):
                raise ValueError('Derivation proof requires a text key, producer and validator')
            if key in self._proofs:
                value, validator = self._proofs[key]
                validator()
                self._active()
                return deepcopy(value)
            if key in self._deriving:
                raise ValueError('Derivation proof cannot recursively admit itself')
            self._deriving.add(key)
            try:
                # A changed input may alter a new key. Recheck every held
                # proof before admitting another, rather than postpone failure
                # until the final seal after unnecessary lowering work.
                for _, validator in tuple(self._proofs.values()):
                    validator()
                    self._active()
                revalidate()
                self._active()
                value = producer()
                self._active()
                revalidate()
                self._active()
                self._proofs[key] = (deepcopy(value), revalidate)
                return deepcopy(value)
            finally:
                self._deriving.discard(key)
        except BaseException:
            self._failed = True
            raise

    def _validate(self, entry):
        try:
            checked, descriptor, files, callbacks = entry
            descriptor.revalidate()
            files.revalidate()
            for callback in callbacks:
                callback()
            from .project import source_identity
            if source_identity(checked['tool_root']) != checked['tool_identity']:
                raise ValueError('Tool source identity changed within verified input epoch')
            descriptor.revalidate()
        except BaseException:
            self._failed = True
            raise

    def revalidate(self):
        self._active()
        for entry in self._entries.values():
            self._validate(entry)
        try:
            for _, validator in tuple(self._proofs.values()):
                validator()
                self._active()
        except BaseException:
            self._failed = True
            raise


def current_epoch():
    epoch = _current.get()
    if epoch is not None:
        epoch._active()
    return epoch


@contextmanager
def verified_input_epoch():
    """Reuse parsed graphs and successful derivation proofs in this operation only.

    Nested scopes share the capability. Any escaping nested exception poisons
    it even if an outer caller catches that exception. A closed capability
    cannot be used again; no entry survives the outermost scope.
    """
    active = current_epoch()
    if active is not None:
        try:
            yield active
            active.revalidate()
        except BaseException:
            active._failed = True
            raise
        return
    epoch = VerifiedInputEpoch()
    token = _current.set(epoch)
    try:
        yield epoch
        epoch.revalidate()
    except BaseException:
        epoch._failed = True
        raise
    finally:
        epoch._closed = True
        epoch._entries.clear()
        epoch._proofs.clear()
        epoch._deriving.clear()
        _current.reset(token)
