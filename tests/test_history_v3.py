"""Authored v3 provenance bounds, exact originals and legacy byte goldens.

These graphs describe captured source identities, never execution qualification.
"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcerecomp import history, observations
from pcerecomp.abi import ABI
from tests.test_history import capture, row, MPR


class HistoryV3Tests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        self.serial=0

    def write(self,value,*,pretty=False):
        self.serial+=1;path=self.root/('original-'+str(self.serial)+'.json')
        raw=(json.dumps(value,sort_keys=True,indent=2 if pretty else None,
            separators=None if pretty else (',',':'))+'\n').encode('utf-8')
        path.write_bytes(raw);return path

    def make(self,paths,**options):
        self.serial+=1
        return history.compose_history(paths,self.root/('history-'+str(self.serial)),
            history_version=3,**options)

    def index_write(self,admitted,index):
        admitted.index_path.write_bytes(observations._canonical(index)+b'\n')

    def catalogue_rows(self,admitted):
        result=[]
        for reference in admitted.index['catalogue']:
            path=admitted.index_path.parent/'catalogue'/(reference['sha256']+'.jsonl')
            result.extend(json.loads(line) for line in path.read_bytes().splitlines())
        return result

    def test_legacy_v1_v2_exact_bytes_match_prechange_authored_goldens(self):
        values=[capture([row(native=2,interpreted=0)],abi=18),
            capture([row(native=0,interpreted=7)],abi=26),
            capture([row(0x4100,(0xA2,7),native=3,interpreted=1)],abi=26)]
        paths=[self.write(value) for value in values]
        expected={1:'3a0547f8e3effb644fc3724ca8c29e350cf1f19afd225e495776109c07e5889a',
                  2:'ef5bc53ab5921dfcd4ff5606472ecb71af9dc9ae29824d6faa224c4065175b5f'}
        for version in (1,2):
            admitted=history.compose_history(paths[1:],self.root/('legacy-'+str(version)),
                baseline_inputs=paths[:1],capacity=17,history_version=version)
            self.assertEqual(admitted.index_sha256,expected[version])
            self.assertEqual(admitted.index['catalogue_sha256'],
                'd9966227083ace737eff48f41f8ea8931018d58604bb14a5db9fe193273d70f8')
            self.assertEqual(admitted.index['catalogue'][0]['size_bytes'],543)

    def test_257_exact_originals_mixed_abis_origins_and_full_source_identity(self):
        paths=[];expected={};origins={}
        policy=dict(schema=1,reference_enabled=True,selected=True,configured_tier='native',
            effective_policy='interpreter',effective_native_span=0)
        for index in range(257):
            mapping=list(MPR)
            if index%4==3:mapping[7]=1  # Full MPR differs although mapped code bytes do not.
            item=row(0x4001 if index%4==2 else 0x4000,
                (0xA9,43 if index%4==1 else 42),mpr=mapping,native=index,interpreted=1)
            abi=(18,26,ABI)[index%3]
            if abi==ABI:item.update(native_hits=0,interpreted_hits=index+1)
            origin=dict(sha256=f'{index:064x}',ticks=index+10,frame=index,
                native_steps=index+2,interpreter_steps=index+3)
            value=capture([item],abi=abi,origin=origin,policy=policy if abi==ABI else None)
            path=self.write(value,pretty=index%2==0);paths.append(path)
            digest=hashlib.sha256(path.read_bytes()).hexdigest();origins[digest]=(abi,origin)
            key=(item['pc'],tuple(item['mpr']),tuple(item['data']))
            entry=expected.setdefault(key,[0,0,[]])
            entry[0]+=item['native_hits'];entry[1]+=item['interpreted_hits'];entry[2].append(digest)
        admitted=self.make(paths)
        self.assertEqual((admitted.index['schema'],admitted.index['format']),
            (3,'pce-observation-history-3'))
        self.assertEqual(len(admitted.index['inputs']),257)
        self.assertEqual(admitted.index['historical_totals'],
            dict(native_hits=22016,interpreted_hits=11137,retired_instructions=33153))
        self.assertEqual(admitted.index['selection_counts'],
            dict(original_contributions=257,selected_contributions=257,omitted_contributions=0))
        actual={}
        for item in self.catalogue_rows(admitted):
            key=(item['pc'],tuple(item['mpr']),tuple(item['data']))
            actual[key]=[item['native_hits'],item['interpreted_hits'],
                [part['input_sha256'] for part in item['contributions']]]
        self.assertEqual(actual,{key:[n,i,sorted(parts)] for key,(n,i,parts) in expected.items()})
        for path in paths:
            raw=path.read_bytes();digest=hashlib.sha256(raw).hexdigest()
            self.assertEqual((admitted.index_path.parent/'captures'/(digest+'.json')).read_bytes(),raw)
        for detail in admitted.input_metadata:
            abi,origin=origins[detail['sha256']]
            self.assertEqual((detail['runtime_abi'],detail['checkpoint_origin']),(abi,origin))
            self.assertEqual('execution_policy' in detail,abi==ABI)
        self.assertNotIn('runtime_abi',admitted.index);self.assertNotIn('checkpoint_origin',admitted.index)
        self.assertIs(admitted.index['execution_evidence'],False)
        reloaded=history.load_history(admitted.index_path)
        self.assertEqual(reloaded.index_sha256,admitted.index_sha256)
        self.assertEqual(reloaded.instructions,admitted.instructions);reloaded.revalidate()

    def test_all_4096_originals_one_identity_large_line_and_4096_stages(self):
        paths=[self.write(capture([row(interpreted=index+1)])) for index in range(4096)]
        admitted=self.make(paths)
        entries=self.catalogue_rows(admitted);self.assertEqual(len(entries),1)
        self.assertEqual(len(entries[0]['contributions']),4096)
        self.assertGreater(admitted.index['catalogue'][0]['size_bytes'],64*1024)
        self.assertEqual(admitted.index['historical_totals']['interpreted_hits'],8390656)
        self.assertEqual(admitted.index['selection_counts']['selected_contributions'],4096)
        history.load_history(admitted.index_path).revalidate()
        extra=self.write(capture([row(interpreted=4097)]));destination=self.root/'overflow'
        with self.assertRaises(ValueError):
            history.compose_history([*paths,extra],destination,history_version=3)
        self.assertFalse(destination.exists())
        # Independent literal staged graph: stage zero is one input; all later
        # same-key originals are retained but contribute no selected work.
        index=admitted.index;digests=[entry['sha256'] for entry in index['inputs']]
        first=next(part for part in entries[0]['contributions'] if part['input_sha256']==digests[0])
        selected=dict(entries[0],native_hits=first['native_hits'],interpreted_hits=first['interpreted_hits'],
            contributions=[first])
        raw=observations._canonical(selected)+b'\n';digest=hashlib.sha256(raw).hexdigest()
        old=admitted.index_path.parent/'catalogue'/(index['catalogue'][0]['sha256']+'.jsonl')
        old.unlink();(old.parent/(digest+'.jsonl')).write_bytes(raw)
        index.update(selection_stages=[[item] for item in digests],
            selected_historical_totals=dict(native_hits=0,interpreted_hits=first['interpreted_hits'],
                retired_instructions=first['interpreted_hits']),
            selection_counts=dict(original_contributions=4096,selected_contributions=1,omitted_contributions=4095),
            catalogue=[dict(sha256=digest,size_bytes=len(raw),identity_count=1)],catalogue_sha256=digest)
        self.index_write(admitted,index)
        staged=history.load_history(admitted.index_path)
        self.assertEqual(len(staged.index['selection_stages']),4096)
        self.assertEqual(staged.index['historical_totals']['interpreted_hits'],8390656)
        self.assertEqual(self.catalogue_rows(staged)[0]['contributions'],[first])
        index['selection_stages'].append([digests[0]]);self.index_write(staged,index)
        with self.assertRaises(ValueError):history.load_history(staged.index_path)

    def test_legacy_histories_and_inline_profiles_keep_256_path_bounds(self):
        paths=[self.write(capture([row(interpreted=index+1)])) for index in range(257)]
        for version in (None,1,2):
            output=self.root/('legacy-overflow-'+str(version))
            with self.subTest(version=version),self.assertRaises(ValueError):
                history.compose_history(paths,output,history_version=version)
            self.assertFalse(output.exists())
        with self.assertRaises(ValueError):observations.compose_observation_profile(paths)
        with self.assertRaises(ValueError):observations.compose_additive_observation_profile(paths,baseline_inputs=paths[:1])

    def test_v3_limits_are_explicit_strict_and_do_not_expand_v2_raw_union_or_contributions(self):
        two,three=history.history_limits(2),history.history_limits(3)
        self.assertEqual(history.MAX_INPUTS_V3,4096)
        self.assertEqual(history.MAX_INDEX_BYTES_V3,8*1024*1024)
        self.assertEqual(history.MAX_LINE_BYTES_V3,1024*1024)
        for key in ('union_limit','contribution_limit','max_capture_bytes','max_total_bytes'):
            self.assertEqual(three[key],two[key])
        self.assertEqual((three['union_limit'],three['contribution_limit'],three['max_capture_bytes'],
            three['max_total_bytes']),(1048576,4194304,512*1024*1024,128*1024*1024*1024))
        source=self.write(capture())
        for value in (True,False,0,4,'3',3.0):
            output=self.root/('bad-version-'+repr(value))
            with self.subTest(version=value),self.assertRaises(ValueError):
                history.compose_history([source],output,history_version=value)
            self.assertFalse(output.exists())
        for capacity in (True,0,1048577):
            with self.subTest(capacity=capacity),self.assertRaises(ValueError):self.make([source],capacity=capacity)

    def test_additive_stage_winners_overlap_and_zero_novelty_are_not_fabricated(self):
        base=self.write(capture([row(interpreted=2)]))
        prior=self.make([base],capacity=17)
        overlap=self.write(capture([row(interpreted=100)]))
        x=self.write(capture([row(0x4100,(0xA2,7),native=7,interpreted=0)]))
        y=self.write(capture([row(0x4100,(0xA2,7),native=0,interpreted=9)]))
        added=self.make([y,overlap,x],baseline_history=prior.index_path)
        winner=min((x,y),key=lambda path:hashlib.sha256(path.read_bytes()).hexdigest())
        selected_n,selected_i=(7,2) if winner==x else (0,11)
        self.assertEqual(added.index['historical_totals'],dict(native_hits=7,interpreted_hits=111,retired_instructions=118))
        self.assertEqual(added.index['selected_historical_totals'],
            dict(native_hits=selected_n,interpreted_hits=selected_i,retired_instructions=selected_n+selected_i))
        self.assertEqual(added.index['selection_counts'],dict(original_contributions=4,selected_contributions=2,omitted_contributions=2))
        zero=self.write(capture([row(interpreted=123)]))
        final=self.make([zero],baseline_history=added.index_path)
        self.assertEqual(len(final.index['selection_stages']),3)
        self.assertEqual(len(final.index['inputs']),5)
        self.assertEqual(final.instructions,added.instructions)
        self.assertEqual(final.index['selected_historical_totals'],added.index['selected_historical_totals'])
        self.assertEqual(final.index['historical_totals']['retired_instructions'],241)
        self.assertEqual(self.make([],baseline_history=final.index_path).index_sha256,final.index_sha256)

    def test_legacy_promotion_capacity_inheritance_and_v3_downgrade_refusal(self):
        source=self.write(capture())
        for version in (1,2):
            prior=history.compose_history([source],self.root/('promote-'+str(version)),history_version=version,capacity=17)
            promoted=self.make([],baseline_history=prior.index_path)
            self.assertEqual(promoted.index['capacity'],17)
            self.assertEqual(promoted.index['inputs'],prior.index['inputs'])
            self.assertEqual(promoted.index['selection_stages'],prior.index['selection_stages'])
            copied=history.compose_history([],self.root/('inherited-'+str(version)),baseline_history=promoted.index_path)
            self.assertEqual(copied.index_sha256,promoted.index_sha256)
            for downgrade in (1,2):
                output=self.root/f'downgrade-{version}-{downgrade}'
                with self.assertRaisesRegex(ValueError,'downgrade'):
                    history.compose_history([],output,baseline_history=promoted.index_path,history_version=downgrade)
                self.assertFalse(output.exists())

    def test_index_metadata_stage_and_rehashed_catalogue_tampering_refuse(self):
        source=self.write(capture())
        mutations=[lambda index:index.update(schema=True),lambda index:index.update(format='pce-observation-history-2'),
            lambda index:index.update(execution_evidence=True),lambda index:index.update(capacity=True),
            lambda index:index.update(selection_stages=[]),lambda index:index.update(selection_stages=[['0'*64]]),
            lambda index:index['selection_stages'].append(index['selection_stages'][0]),
            lambda index:index['historical_totals'].update(native_hits=99),
            lambda index:index['selection_counts'].update(original_contributions=99),
            lambda index:index['inputs'][0].update(extra='guessed ABI')]
        for number,mutate in enumerate(mutations):
            admitted=self.make([source]);index=admitted.index;mutate(index);self.index_write(admitted,index)
            with self.subTest(change=number),self.assertRaises(ValueError):history.load_history(admitted.index_path)
        admitted=self.make([source]);index=admitted.index;rows=self.catalogue_rows(admitted)
        rows[0]['contributions'][0]['interpreted_hits']=999
        raw=observations._canonical(rows[0])+b'\n';digest=hashlib.sha256(raw).hexdigest()
        old=admitted.index_path.parent/'catalogue'/(index['catalogue'][0]['sha256']+'.jsonl')
        old.unlink();(old.parent/(digest+'.jsonl')).write_bytes(raw)
        index['catalogue']=[dict(sha256=digest,size_bytes=len(raw),identity_count=1)]
        index['catalogue_sha256']=digest;self.index_write(admitted,index)
        with self.assertRaises(ValueError):history.load_history(admitted.index_path)

    def test_closed_graph_and_same_size_mtime_bytes_remain_fresh(self):
        source=self.write(capture())
        for mutation in ('bytes','missing','extra'):
            admitted=self.make([source]);rawpath=next(value['path'] for name,value in admitted.artifact_bindings.items()
                if name.startswith('captures/'))
            if mutation=='bytes':
                info=rawpath.stat();raw=rawpath.read_bytes();changed=raw.replace(b'42',b'43')
                self.assertNotEqual(raw,changed);self.assertEqual(len(raw),len(changed))
                rawpath.write_bytes(changed);os.utime(rawpath,ns=(info.st_atime_ns,info.st_mtime_ns))
            elif mutation=='missing':rawpath.unlink()
            else:(rawpath.parent/'unlisted.json').write_bytes(b'{}')
            with self.subTest(change=mutation),self.assertRaises(ValueError):admitted.revalidate()
            with self.assertRaises(ValueError):history.load_history(admitted.index_path)

    def test_cli_v3_capacity_and_feedback_version_forwarding_preserve_defaults(self):
        from pcerecomp import cli, feedback
        source=self.write(capture());output=self.root/'cli-v3'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['compose-history',str(source),'--history-version','3',
                '--capacity','17','--out',str(output)]),0)
        admitted=history.load_history(output)
        self.assertEqual((admitted.index['schema'],admitted.index['capacity']),(3,17))
        for version in (None,3):
            arguments=['prepare-feedback',str(self.root/'recipe.json'),str(source),
                '--out',str(self.root/'feedback')]
            if version is not None:arguments.extend(['--history-version',str(version),'--capacity','17'])
            with self.subTest(version=version),contextlib.redirect_stdout(io.StringIO()),patch.object(
                feedback,'prepare_feedback',return_value=dict(passed=True,history_sha256='a'*64)) as prepare:
                self.assertEqual(cli.main(arguments),0)
                self.assertEqual(prepare.call_args.kwargs,dict(history_version=2 if version is None else version,
                    capacity=1048576 if version is None else 17))
        self.assertEqual(feedback.prepare_feedback.__kwdefaults__,dict(history_version=2,capacity=1048576))


if __name__=='__main__':unittest.main()
