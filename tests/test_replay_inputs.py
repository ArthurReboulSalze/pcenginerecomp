"""Authored button recordings; no retail movie, ROM or emulator state fixtures."""
import base64
import copy
from dataclasses import FrozenInstanceError
import hashlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from pcerecomp import replay_inputs as replay


def expanded(rows):
    return [tuple(row['masks']) for row in rows for _ in range(row['frames'])]


class ReplayInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/'authored.bin'; self.source.write_bytes(bytes(range(256)))
        self.recording = replay.make_recording(self.source, [
            dict(frames=2, masks=[1, 2]), dict(frames=3, masks=[8, 16]),
            dict(frames=1, masks=[8, 16]), dict(frames=1, masks=[0, 4])])

    def bk2(self, *, header=None, log=None, extra=None, compression=zipfile.ZIP_DEFLATED):
        fields = dict(MovieVersion='BizHawk v2.0.0', Platform='PCE',
                      SHA1=hashlib.sha1(self.source.read_bytes()).hexdigest(), Core='PCEHawk')
        fields.update(header or {})
        log = log or ('[Input]\nLogKey:#Power|Reset|#P1 Up|P1 Down|P1 Left|P1 Right|'
                      'P1 Select|P1 Run|P1 B2|P1 B1|\n|..|U...s..1|\n|..|...R.R2.|\n[/Input]\n')
        members = {'Header.txt': ''.join(k+' '+v+'\n' for k,v in fields.items()).encode(),
                   'Input Log.txt': log.encode(), 'SyncSettings.json': b'{"authored":true}',
                   'BizState 1.0': b'1.0'}
        members.update(extra or {})
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', compression=compression) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        path = self.root/'authored.bk2'; path.write_bytes(stream.getvalue())
        return path

    def test_exact_source_hashes_and_canonical_rle(self):
        self.assertEqual(self.recording['source'], dict(
            sha256=hashlib.sha256(bytes(range(256))).hexdigest(),
            sha1=hashlib.sha1(bytes(range(256))).hexdigest(),
            md5=hashlib.md5(bytes(range(256))).hexdigest(), size_bytes=256, normalization='none'))
        self.assertEqual(self.recording['runs'][1], dict(frames=4, masks=[8,16]))
        self.assertEqual(self.recording['frame_count'], 7)
        self.assertEqual(replay.masks_at(self.recording, 0), (1,2))
        self.assertEqual(replay.masks_at(self.recording, 2), (8,16))
        self.assertEqual(replay.masks_at(self.recording, 6), (0,4))
        self.assertEqual(replay.slice_runs(self.recording,1,6), [dict(frames=1,masks=[1,2]),
            dict(frames=4,masks=[8,16]),dict(frames=1,masks=[0,4])])

    def test_export_load_exclusive_and_raw_source_binding(self):
        path = self.root/'recording.json'
        replay.write_recording(self.recording,path)
        self.assertEqual(replay.load_recording(path,self.source),self.recording)
        with self.assertRaises(FileExistsError): replay.write_recording(self.recording,path)
        path.write_text(json.dumps(self.recording,indent=2),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'canonical'): replay.load_recording(path)
        self.source.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'binding'): replay.validate_recording(self.recording,self.source)

    def test_duplicate_json_fields_and_nonfinite_refused(self):
        path=self.root/'bad.json'
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}'):
            path.write_bytes(raw)
            with self.assertRaises(ValueError): replay.load_recording(path)

    def test_strict_extents_types_masks_and_bounds(self):
        for key,value in [('frame_count',8),('ports',3),('schema',True),('runs',[]),
                          ('runs',[dict(frames=0,masks=[0])]),
                          ('runs',[dict(frames=1,masks=[True])]),
                          ('runs',[dict(frames=1,masks=[4096])]),
                          ('runs',[dict(frames=1,masks=[0]*6)]),
                          ('runs',[dict(frames=1,masks=[0]),dict(frames=1,masks=[0])])]:
            value_dict=copy.deepcopy(self.recording);value_dict[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                replay.validate_recording(value_dict)
        with self.assertRaises(ValueError): replay.make_recording(self.source,[dict(frames=10_000_001,masks=[0])])
        with self.assertRaises(ValueError): replay.make_recording(self.source,[dict(frames=1,masks=[0])],origin=[])
        for start,frames in [(-1,1),(7,1),(0,0),(6,2)]:
            with self.assertRaises(ValueError): replay.slice_runs(self.recording,start,frames)

    def test_timeline_detaches_and_freezes_input(self):
        timeline=replay.InputTimeline(self.recording)
        self.recording['runs'][0]['masks'][0]=4095
        self.assertEqual(timeline.masks_at(0),(1,2))
        with self.assertRaises(FrozenInstanceError): timeline.ports=5
        with self.assertRaises(TypeError): timeline.runs[0][1][0]=99
        with patch.object(replay,'validate_recording',side_effect=AssertionError('revalidation')):
            self.assertEqual(timeline.slice_runs(0,2),[dict(frames=2,masks=[1,2])])
            self.assertTrue(timeline.generate_runs(cohort='random',seed=1,start_frame=0,frames=8))

    def test_portable_random_golden_and_no_menu_all_ports(self):
        value=replay.make_recording(self.source,[dict(frames=1,masks=[0]*5)])
        digest=hashlib.sha256(b'pce-replay-sha256-counter-input-v1\0'+(123).to_bytes(8,'little')+
                              b'random\0'+(0).to_bytes(8,'little')).digest()
        expected=[int.from_bytes(digest[p*2:p*2+2],'little')&0xfff for p in range(5)]
        rows=replay.generate_runs(value,cohort='random',seed=123,start_frame=0,frames=30)
        self.assertEqual(rows,[dict(frames=30,masks=expected)])
        rows=replay.generate_runs(value,cohort='random_no_menu',seed=123,start_frame=0,frames=301,hold_frames=3)
        self.assertTrue(all(not mask&12 for row in rows for mask in row['masks']))

    def test_generation_chunk_independent_for_every_cohort(self):
        for cohort in replay.COHORTS:
            expected=expanded(replay.generate_runs(self.recording,cohort=cohort,seed=999,start_frame=7,frames=61,hold_frames=9))
            pieces=[]
            for start,frames in [(7,3),(10,17),(27,2),(29,39)]:
                pieces+=expanded(replay.generate_runs(self.recording,cohort=cohort,seed=999,start_frame=start,frames=frames,hold_frames=9))
            self.assertEqual(pieces,expected)

    def test_recorded_segment_selection_and_wrap(self):
        prefix=b'pce-replay-sha256-counter-input-v1\0'+(42).to_bytes(8,'little')+b'recorded_segments\0'
        start=int.from_bytes(hashlib.sha256(prefix+(0).to_bytes(8,'little')).digest()[:8],'little')%7
        original=expanded(self.recording['runs'])
        rows=replay.generate_runs(self.recording,cohort='recorded_segments',seed=42,start_frame=0,frames=21,hold_frames=21)
        self.assertEqual(expanded(rows),[original[(start+i)%7] for i in range(21)])

    def test_generator_rejects_invalid_controls(self):
        arguments=dict(cohort='random',seed=1,start_frame=0,frames=2,hold_frames=1)
        for key,value in [('cohort','unknown'),('seed',True),('seed',-1),('seed',1<<64),
                          ('start_frame',10_000_000),('frames',0),('hold_frames',0)]:
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                replay.generate_runs(self.recording,**(arguments|{key:value}))

    def test_bk2_exact_original_header_and_positional_masks(self):
        movie=self.bk2(); raw=movie.read_bytes();value=replay.import_bk2(movie,self.source)
        self.assertEqual(value['runs'],[dict(frames=1,masks=[21]),dict(frames=1,masks=[42])])
        self.assertEqual(base64.b64decode(value['origin']['original']['base64']),raw)
        self.assertEqual(value['origin']['rom_binding']['algorithm'],'sha1')
        self.assertEqual(value['origin']['sync_settings'],{'authored':True})
        replay.write_recording(value,self.root/'movie.json')
        self.assertEqual(replay.load_recording(self.root/'movie.json',self.source),value)

    def test_bk2_legacy_md5_is_explicit_never_mislabeled_sha1(self):
        md5=hashlib.md5(self.source.read_bytes()).hexdigest().upper()
        value=replay.import_bk2(self.bk2(header={'SHA1':md5,'MovieVersion':'BizHawk v2.0 Tasproj v1.0'}),self.source)
        self.assertEqual(value['origin']['header']['SHA1'],md5)
        self.assertEqual(value['origin']['rom_binding'],dict(header_field='SHA1',algorithm='md5',digest=md5.lower(),normalization='none'))
        for digest in ('00000000','0'*32,'f'*40):
            with self.assertRaises(ValueError): replay.import_bk2(self.bk2(header={'SHA1':digest}),self.source)
        self.source.write_bytes(b'\0'*512+bytes(range(256)))
        with self.assertRaises(ValueError): replay.validate_recording(value,self.source)

    def test_bk2_semantic_tampering_cannot_change_retained_movie(self):
        value=replay.import_bk2(self.bk2(),self.source)
        for mutate in (lambda x:x['runs'][0]['masks'].__setitem__(0,0),
                       lambda x:x['origin']['header'].__setitem__('Core','invented'),
                       lambda x:x['origin']['original'].__setitem__('sha256','0'*64),
                       lambda x:x['origin']['rom_binding'].__setitem__('algorithm','md5')):
            changed=copy.deepcopy(value);mutate(changed)
            with self.assertRaises(ValueError):replay.validate_recording(changed)

    def test_bk2_states_firmware_and_unsupported_header_profiles_refused(self):
        for header in ({'StartsFromSavestate':'True'},{'StartsFromSaveRam':'1'},
                       {'FirmwareSHA1':'f'*40},{'Platform':'GB'},{'MovieVersion':'unknown'},
                       {'SHA256':'0'*64},{'SavestateBinaryBase64Blob':'AA=='}):
            with self.subTest(header=header),self.assertRaises(ValueError):
                replay.import_bk2(self.bk2(header=header),self.source)
        for name in ('Core.bin','MovieSaveRam.bin','../Header.txt','subdir/unknown','Branches/Header0.json'):
            with self.subTest(name=name),self.assertRaises(ValueError):
                replay.import_bk2(self.bk2(extra={name:b'authored'}),self.source)

    def test_bk2_mode_reset_duplicate_or_ambiguous_controller_refused(self):
        base=self.bk2();original=zipfile.ZipFile(base).read('Input Log.txt').decode()
        logs=[original.replace('|..|','|P.|',1),original.replace('P1 B1|','P1 III|'),
              original.replace('P1 B1|','P1 B2|'),original.replace('P1 B1|','P2 B1|'),
              original.replace('P1 B1|','P1 Mode: Set 6-button|'),
              original.replace('[/Input]','Frame 1\n[/Input]'),
              original.replace('U...s..1','U...s..'),original.replace('LogKey:#','LogKey:')]
        for log in logs:
            with self.subTest(log=log),self.assertRaises(ValueError):replay.import_bk2(self.bk2(log=log),self.source)

    def test_bk2_empty_global_group_and_order_from_logkey(self):
        log=('[Input]\nLogKey:##P1 B1|P1 B2|P1 Select|P1 Run|P1 Up|P1 Right|P1 Down|P1 Left|'
             '#P2 B1|P2 B2|P2 Select|P2 Run|P2 Up|P2 Right|P2 Down|P2 Left|\n'
             '||1......L|.2....D.|\n[/Input]\n')
        value=replay.import_bk2(self.bk2(log=log),self.source)
        self.assertEqual(value['runs'],[dict(frames=1,masks=[129,66])])

    def test_bk2_duplicate_link_unsupported_compression_and_size_refused(self):
        movie=self.bk2()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',UserWarning)
            with zipfile.ZipFile(movie,'a') as z:z.writestr('Header.txt',b'duplicate')
        with self.assertRaises(ValueError):replay.import_bk2(movie,self.source)
        movie=self.bk2()
        info=zipfile.ZipInfo('Comments.txt');info.create_system=3;info.external_attr=(stat.S_IFLNK|0o777)<<16
        with zipfile.ZipFile(movie,'a') as z:z.writestr(info,b'target')
        with self.assertRaises(ValueError):replay.import_bk2(movie,self.source)
        with self.assertRaises(ValueError):replay.import_bk2(self.bk2(compression=zipfile.ZIP_BZIP2),self.source)
        with patch.object(replay,'MAX_BK2_BYTES',8):
            with self.assertRaises(ValueError):replay.import_bk2(self.bk2(),self.source)
        with patch.object(replay,'MAX_RECORDING_BYTES',32):
            with self.assertRaises(ValueError):replay.canonical_bytes(self.recording)

    def test_tick_export_exact_offsets_padding_and_final_release(self):
        value=replay.make_recording(self.source,[dict(frames=2,masks=[1,2]),dict(frames=1,masks=[8,16])])
        path=self.root/'movie.pcei';report=replay.write_tick_script(value,path,frame_ticks=100,start_ticks=7)
        lines=[s for s in path.read_text().splitlines() if not s.startswith('#')]
        self.assertEqual(lines,['PCE_INPUT 2','7 1 2 0 0 0','207 8 16 0 0 0','307 0 0 0 0 0'])
        self.assertEqual(report['events'],3);self.assertEqual(report['end_ticks'],307)
        self.assertEqual(report['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
        with self.assertRaises(FileExistsError):replay.write_tick_script(value,path,frame_ticks=100)

    def test_long_tick_export_and_caps_fail_before_output(self):
        value=replay.make_recording(self.source,[dict(frames=1,masks=[i%2]) for i in range(1713)])
        path=self.root/'long.pcei';report=replay.write_tick_script(value,path,frame_ticks=358995)
        self.assertEqual(report['events'],1713);self.assertGreater(report['size_bytes'],16384)
        for options in ({'frame_ticks':True},{'frame_ticks':0},{'frame_ticks':1<<64},
                        {'frame_ticks':1,'start_ticks':(1<<64)-1}):
            bad=self.root/'bad.pcei'
            with self.assertRaises(ValueError):replay.write_tick_script(value,bad,**options)
            self.assertFalse(bad.exists())
        with patch.object(replay,'MAX_TICK_EVENTS',2):
            with self.assertRaises(ValueError):replay.write_tick_script(value,self.root/'capacity.pcei',frame_ticks=1)
        with patch.object(replay,'MAX_TICK_SCRIPT_BYTES',32):
            with self.assertRaises(ValueError):replay.write_tick_script(value,self.root/'bytes.pcei',frame_ticks=1)
        self.assertFalse((self.root/'capacity.pcei').exists());self.assertFalse((self.root/'bytes.pcei').exists())

    def test_tick_export_cli_retains_recording_binding_without_buttons_in_stdout(self):
        recording=self.root/'input.json';replay.write_recording(self.recording,recording)
        path=self.root/'cli.pcei'
        with patch('sys.stdout',new_callable=io.StringIO) as stdout:
            self.assertEqual(replay.main(['export-ticks',str(recording),'--source',str(self.source),
                '--output',str(path),'--frame-ticks','100']),0)
        result=json.loads(stdout.getvalue());self.assertEqual(result['format'],'PCE_INPUT 2')
        self.assertTrue(result['source_verified']);self.assertNotIn('runs',result)
        self.assertEqual(result['recording_sha256'],hashlib.sha256(recording.read_bytes()).hexdigest())

    def test_cli_import_validate_and_exclusive_error_without_raw_stdout(self):
        movie=self.bk2();output=self.root/'cli-recording.json'
        arguments=['import-bk2',str(movie),'--source',str(self.source),'--output',str(output)]
        with patch('sys.stdout',new_callable=io.StringIO) as stdout:
            self.assertEqual(replay.main(arguments),0)
        summary=json.loads(stdout.getvalue())
        self.assertTrue(summary['ok']);self.assertTrue(summary['source_verified'])
        self.assertEqual(summary['frame_count'],2);self.assertEqual(summary['ports'],1)
        self.assertNotIn('data',summary);self.assertNotIn('runs',summary);self.assertNotIn('original',summary)
        original=output.read_bytes()
        with patch('sys.stderr',new_callable=io.StringIO) as stderr:
            self.assertEqual(replay.main(arguments),2)
        self.assertFalse(json.loads(stderr.getvalue())['ok']);self.assertEqual(output.read_bytes(),original)
        with patch('sys.stdout',new_callable=io.StringIO) as stdout:
            self.assertEqual(replay.main(['validate',str(output),'--source',str(self.source)]),0)
        self.assertTrue(json.loads(stdout.getvalue())['source_verified'])
        with patch('sys.stdout',new_callable=io.StringIO) as stdout:
            self.assertEqual(replay.main(['validate',str(output)]),0)
        self.assertFalse(json.loads(stdout.getvalue())['source_verified'])
        self.source.write_bytes(b'changed')
        with patch('sys.stderr',new_callable=io.StringIO) as stderr:
            self.assertEqual(replay.main(['validate',str(output),'--source',str(self.source)]),2)
        self.assertFalse(json.loads(stderr.getvalue())['ok'])


if __name__=='__main__':
    unittest.main()
