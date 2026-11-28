"""Legacy-exact SDK fingerprints and real, local Git revision discovery.

All inputs are authored temporary files; no owner SDK or repository is mutated.
The independent oracle retains the old traversal and canonical byte encoding.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import project


def legacy_fingerprint(root):
    root=Path(root).resolve()
    paths=[root/'CMakeLists.txt']
    for directory in ('pcerecomp','runtime','cmake'):
        base=root/directory
        if not base.is_dir():raise ValueError('Missing authored source directory')
        paths.extend(path for path in base.rglob('*') if path.is_file()
            and '__pycache__' not in path.parts
            and path.suffix in {'.py','.cpp','.hpp','.h','.cmake'})
    canonical=bytearray()
    for path in sorted(paths,key=lambda item:item.relative_to(root).as_posix()):
        raw=path.read_bytes()
        canonical.extend(path.relative_to(root).as_posix().encode('utf-8'))
        canonical.extend(b'\0'+str(len(raw)).encode('ascii')+b'\0'+raw)
    return dict(source_sha256=hashlib.sha256(canonical).hexdigest(),source_files=len(paths))


def authored_sdk(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    files={'CMakeLists.txt':b'# authored root\r\n',
        'pcerecomp/z.py':b'VALUE = 1\n',
        'pcerecomp/nested/a.py':b'# nested\x00bytes\n',
        'runtime/z.cpp':b'void authored() {}\n',
        'runtime/include/a.hpp':b'#pragma once\n',
        'runtime/include/b.h':b'/* header */\n',
        'cmake/options.cmake':b'set(AUTHORED ON)\n'}
    for name,raw in files.items():
        path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
    return root


class SourceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name).resolve()
        self.sdk=authored_sdk(self.root/'sdk')

    def git(self,root,*arguments,check=True):
        return subprocess.run(['git','-C',str(root),*arguments],capture_output=True,
            text=True,check=check)

    def repository(self,root):
        self.git(root,'init','-q')
        self.git(root,'add','.')
        self.git(root,'-c','user.name=Authored Fixture','-c','user.email=fixture@example.invalid',
            '-c','commit.gpgsign=false','commit','-q','-m','Authored source identity fixture')
        return self.git(root,'rev-parse','HEAD').stdout.strip()

    def assert_fingerprint(self,root=None,revision=None):
        root=self.sdk if root is None else root
        expected=dict(revision=revision,**legacy_fingerprint(root))
        self.assertEqual(project.source_identity(root),expected)
        return expected

    def alter_same_metadata(self,path):
        previous=path.stat();raw=path.read_bytes();self.assertTrue(raw)
        path.write_bytes(bytes([raw[0]^1])+raw[1:])
        os.utime(path,ns=(previous.st_atime_ns,previous.st_mtime_ns))
        self.assertEqual(path.stat().st_size,previous.st_size)
        self.assertEqual(path.stat().st_mtime_ns,previous.st_mtime_ns)

    def test_exact_legacy_encoding_all_extensions_and_lexical_relative_paths(self):
        # Include zero-sized, non-ASCII and deliberately unsorted source names.
        for name,raw in [('runtime/00.cpp',b''),('cmake/\u00e9.cmake',b'\xff\r\n'),
                         ('pcerecomp/AA.py',b'a'),('runtime/include/aa.h',b'bb')]:
            (self.sdk/name).write_bytes(raw)
        expected=self.assert_fingerprint()
        self.assertEqual(expected['source_files'],11)
        self.assert_fingerprint(self.sdk/'.')

    def test_every_fresh_call_hashes_same_size_same_mtime_changes_additions_and_removals(self):
        original=self.assert_fingerprint()
        self.alter_same_metadata(self.sdk/'pcerecomp/z.py')
        changed=self.assert_fingerprint();self.assertNotEqual(changed,original)
        added=self.sdk/'runtime/untracked.cpp';added.write_bytes(b'// never tracked\n')
        expanded=self.assert_fingerprint();self.assertEqual(expanded['source_files'],changed['source_files']+1)
        self.assertNotEqual(expanded['source_sha256'],changed['source_sha256'])
        added.unlink();self.assertEqual(self.assert_fingerprint(),changed)

    def test_docs_tests_caches_and_nonmatching_case_sensitive_suffixes_are_excluded(self):
        before=self.assert_fingerprint()
        for name in ('README.md','tests/authored.py','pcerecomp/__pycache__/ignored.py',
                     'runtime/sub/__pycache__/ignored.cpp','runtime/upper.CPP',
                     'pcerecomp/upper.PY','runtime/shader.glsl','cmake/raw.inc'):
            path=self.sdk/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'ignored\n')
        (self.sdk/'runtime/directory.cpp').mkdir()
        self.assertEqual(self.assert_fingerprint(),before)

    def test_absolute_cache_ancestor_preserves_legacy_root_exception(self):
        cached=authored_sdk(self.root/'__pycache__'/'sdk')
        expected=self.assert_fingerprint(cached)
        self.assertEqual(expected['source_files'],1)

    def test_missing_source_directory_and_root_file_still_refuse(self):
        for missing in ('pcerecomp','runtime','cmake'):
            with self.subTest(directory=missing):
                directory=self.sdk/missing;renamed=self.sdk/(missing+'-retained')
                directory.rename(renamed)
                try:
                    with self.assertRaisesRegex(ValueError,'Missing tool source directory'):
                        project.source_identity(self.sdk)
                finally:renamed.rename(directory)
        (self.sdk/'CMakeLists.txt').unlink()
        with self.assertRaises(OSError):project.source_identity(self.sdk)

    def test_real_git_root_revision_dirty_and_untracked_sources_remain_hashed(self):
        revision=self.repository(self.sdk)
        baseline=self.assert_fingerprint(revision=revision)
        self.alter_same_metadata(self.sdk/'runtime/z.cpp')
        (self.sdk/'runtime/new-untracked.hpp').write_bytes(b'// authored untracked\n')
        changed=self.assert_fingerprint(revision=revision)
        self.assertNotEqual(baseline['source_sha256'],changed['source_sha256'])

    def test_real_enclosing_git_repo_does_not_supply_nested_sdk_revision(self):
        self.repository(self.root)
        self.assert_fingerprint()

    def test_real_nonrepo_unborn_and_detached_worktree_revisions(self):
        self.assert_fingerprint()
        self.git(self.sdk,'init','-q')
        self.assert_fingerprint()  # rev-parse may print the root before HEAD fails.
        revision=self.repository(self.sdk)
        worktree=self.root/'detached'
        self.git(self.sdk,'worktree','add','-q','--detach',str(worktree),revision)
        try:self.assert_fingerprint(worktree,revision)
        finally:self.git(self.sdk,'worktree','remove','--force',str(worktree))

    def write_export(self,**changes):
        value=dict(format='pce-exported-sdk-1',schema=1,revision='a'*40,**legacy_fingerprint(self.sdk))
        value.update(changes)
        (self.sdk/'pce-sdk.json').write_text(json.dumps(value),encoding='utf-8')

    def test_export_pin_remains_content_bound_without_git_or_with_unborn_head(self):
        self.write_export();self.assert_fingerprint(revision='a'*40)
        self.git(self.sdk,'init','-q');self.assert_fingerprint(revision='a'*40)
        with patch.object(project.subprocess,'run',side_effect=FileNotFoundError('authored missing Git')):
            self.assert_fingerprint(revision='a'*40)
        self.alter_same_metadata(self.sdk/'runtime/z.cpp')
        with self.assertRaisesRegex(ValueError,'Exported SDK source fingerprint/pin mismatch'):
            project.source_identity(self.sdk)

    def test_export_metadata_tampering_refuses_but_real_git_root_keeps_precedence(self):
        for changes in ({'source_files':True},{'source_files':999},{'revision':'invalid'},
                        {'schema':True},{'source_sha256':'0'*64},{'extra':'unbound'}):
            with self.subTest(changes=changes):
                self.write_export(**changes)
                with self.assertRaisesRegex(ValueError,'Exported SDK source fingerprint/pin mismatch'):
                    project.source_identity(self.sdk)
        revision=self.repository(self.sdk)
        self.assert_fingerprint(revision=revision)

    def test_symlink_file_directory_and_root_alias_match_legacy_traversal(self):
        outside=self.root/'outside';outside.mkdir()
        (outside/'file.py').write_bytes(b'# authored external file\n')
        (outside/'nested.cpp').write_bytes(b'// authored external directory member\n')
        try:
            (self.sdk/'pcerecomp/file-alias.py').symlink_to(outside/'file.py')
            (self.sdk/'runtime/directory-alias').symlink_to(outside,target_is_directory=True)
            root_alias=self.root/'sdk-alias';root_alias.symlink_to(self.sdk,target_is_directory=True)
        except OSError as error:
            self.skipTest('OS did not permit authored symbolic links: '+str(error))
        first=self.assert_fingerprint();self.assertEqual(first['source_files'],8)
        self.assert_fingerprint(root_alias)
        self.alter_same_metadata(outside/'file.py')
        self.assertNotEqual(self.assert_fingerprint()['source_sha256'],first['source_sha256'])
        (self.sdk/'pcerecomp/dangling.py').symlink_to(outside/'absent.py')
        self.assert_fingerprint()


if __name__=='__main__':unittest.main()
