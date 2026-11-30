"""Consumer port-renderer sources bound in descriptors and preparation recipes.

A port renderer is consumer C++ implementing pce::render_desktop_frame. It is
compiled only into desktop builds (CMake PORT_RENDERER). Its sources are a closed,
hash-bound directory: exactly one C++ source plus at most 64 explicit headers,
the same discipline as title adapters, without a settings manifest.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re

from .title_adapter import _fields, _read, MAX_GRAPH_BYTES

SOURCE_SUFFIXES = ('.cpp', '.cc', '.cxx')
HEADER_SUFFIXES = ('.h', '.hpp', '.hh', '.hxx', '.inc')
PORTABLE = re.compile('[A-Za-z0-9_][A-Za-z0-9_.-]*')
VIEWS = ('guest', '4:3', '16:9', '21:9', 'auto')


def _links(path, stop):
    for parent in (path, *path.parents):
        if parent == stop:
            return
        if parent.is_symlink() or getattr(parent.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('Port renderer input graph cannot contain links or reparse points')


@dataclass(frozen=True)
class SourceGraph:
    source: Path
    headers: list
    raw: dict

    def revalidate(self):
        for path, data in self.raw.items():
            if _read(path) != data:
                raise ValueError('Port renderer source changed during preparation')


def recipe_graph(base, entry):
    """A recipe's renderer: {source = "dir/x.cpp", headers = ["dir/x.hpp", ...]}."""
    _fields(entry, {'source'}, {'headers'}, 'port renderer recipe')
    base = Path(base)

    def path(value):
        if type(value) is not str or not value or '\0' in value or '..' in Path(value).parts:
            raise ValueError('Invalid port renderer input path')
        return Path(os.path.abspath(base/value))
    source = path(entry['source'])
    if source.suffix.lower() not in SOURCE_SUFFIXES or PORTABLE.fullmatch(source.name) is None:
        raise ValueError('Port renderer source requires one portable C++ file')
    root = source.parent
    values = entry.get('headers', [])
    if type(values) is not list or len(values) > 64:
        raise ValueError('Port renderer allows at most 64 explicit headers')
    headers, names = [], {source.name.casefold()}
    for value in values:
        header = path(value)
        if not header.is_relative_to(root) or header.suffix.lower() not in HEADER_SUFFIXES:
            raise ValueError('Port renderer header must be within the source directory')
        relative = header.relative_to(root)
        if any(PORTABLE.fullmatch(part) is None for part in relative.parts):
            raise ValueError('Port renderer header requires a portable relative path')
        key = relative.as_posix().casefold()
        if key in names:
            raise ValueError('Duplicate or case-colliding port renderer path')
        names.add(key);headers.append(header);_links(header, root.parent)
    _links(source, root.parent)
    raw = {item: _read(item) for item in (source, *headers)}
    if sum(map(len, raw.values())) > MAX_GRAPH_BYTES:
        raise ValueError('Port renderer source graph exceeds 16 MiB')
    return SourceGraph(source, headers, raw)


def copy_graph(graph, output):
    """Copy the exact sources into a new directory; return descriptor bindings."""
    output = Path(output)
    output.mkdir(exist_ok=False)
    bindings = {}
    for path, raw in graph.raw.items():
        target = output/path.relative_to(graph.source.parent)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(raw)
        bindings[path] = dict(path=target, sha256=hashlib.sha256(raw).hexdigest())
    graph.revalidate()
    return dict(source=bindings[graph.source],
                headers={f'h{index:03d}': bindings[path] for index, path in enumerate(graph.headers)})


def verify_descriptor(base, entry, files):
    """Admit the descriptor's closed renderer directory into the bound file set."""
    from . import project
    _fields(entry, {'source'}, {'headers'}, 'port renderer binding')

    def bound(binding, label):
        _fields(binding, {'path', 'sha256'}, label=label)
        value = binding['path']
        if type(value) is not str or not value or '\0' in value:
            raise ValueError('Invalid port renderer source path')
        spelling = Path(os.path.abspath(Path(base)/value))
        _links(spelling, spelling.anchor and Path(spelling.anchor))
        _read(spelling)
        return project._file(base, binding, label)
    source = bound(entry['source'], 'port_renderer.source')
    if source.suffix.lower() not in SOURCE_SUFFIXES:
        raise ValueError('Port renderer source requires C++')
    root = source.parent
    files['port_renderer_source'] = source
    declared = {source.resolve()}
    headers = entry.get('headers', {})
    if type(headers) is not dict or len(headers) > 64 or set(headers) != {f'h{index:03d}' for index in range(len(headers))}:
        raise ValueError('Port renderer headers require contiguous explicit h000..h063 bindings')
    for name, binding in sorted(headers.items()):
        path = bound(binding, 'port_renderer.headers.'+name)
        if not path.is_relative_to(root) or path.suffix.lower() not in HEADER_SUFFIXES:
            raise ValueError('Port renderer header is outside its closed source directory')
        declared.add(path.resolve())
        files['port_renderer_header:'+name] = path
    actual = set()
    for path in root.rglob('*'):
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('Port renderer source graph cannot contain links or reparse points')
        if path.is_file():
            actual.add(path.resolve())
    if actual != declared or sum(path.stat().st_size for path in declared) > MAX_GRAPH_BYTES:
        raise ValueError('Port renderer directory must contain exactly its bound source and headers')
