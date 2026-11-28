"""Authored PNG envelopes and independently constructed deepeel payloads."""
import base64
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from pcerecomp import coverage_atlas as atlas,coverage_png as png
from tests.test_history import capture,row


def chunk(kind,raw):
    return struct.pack('>I',len(raw))+kind+raw+struct.pack('>I',zlib.crc32(kind+raw)&0xffffffff)


def text(key,raw):return chunk(b'zTXt',key.encode()+b'\0\0'+zlib.compress(raw))


def envelope(*metadata):
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+
            b''.join(metadata)+chunk(b'IDAT',zlib.compress(b'\0\x01\x02\x03'))+chunk(b'IEND',b''))


def independent_metadata(path):
    """Independent small-fixture zTXt reader; does not call the bridge parser."""
    raw=path.read_bytes();offset=8;result={}
    while offset<len(raw):
        length,kind=struct.unpack_from('>I4s',raw,offset);body=raw[offset+8:offset+8+length]
        if kind==b'zTXt':
            key,payload=body.split(b'\0',1)
            if payload[0]!=0:raise AssertionError('unexpected compression')
            result[key.decode()]=zlib.decompress(payload[1:])
        offset+=length+12
    return result


def independent_classes(raw):
    """Decode authored export using a separate straightforward LEB128 loop."""
    result=[];offset=0
    while offset<len(raw):
        cls=raw[offset];offset+=1;length=0;shift=0
        while True:
            byte=raw[offset];offset+=1;length+=(byte&127)*(1<<shift)
            if byte<128:break
            shift+=7
        result.extend([cls]*length)
    return result


class CoveragePNGTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'authored.bin'
        self.source.write_bytes(b'abcde')
        # Two natural-code bytes, one forced-code byte, two inferred-data
        # bytes, then explicit unknown transport padding to 16 KiB.
        self.cv=bytes([1,2,2,1,9,2,0,0xFB,0x7F])

    def file(self,raw,name='map.png'):
        path=self.root/name;path.write_bytes(raw);return path

    def test_legacy_classes_exact_frame_padding_and_unknown_metadata(self):
        path=self.file(envelope(text('dpCv',self.cv),text('publisher_extra',b'{"future":true}')))
        value=png.import_deepeel(path,self.source)
        self.assertEqual([(r['start'],r['length'],r['nature']) for r in value['ranges']],
                         [(0,2,['code-natural']),(2,1,['code-forced']),(3,2,['inferred-data'])])
        self.assertTrue(all(r['evidence']==['external-unverified'] for r in value['ranges']))
        self.assertTrue(all(r['counts']=={} for r in value['ranges']))
        self.assertEqual(value['identities'],[])
        self.assertEqual(value['inputs'][0]['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
        extra=value['extensions']['deepeel']
        self.assertEqual(extra['frame_bytes'],16384);self.assertEqual(extra['padding_bytes'],16379)
        row=next(item for item in extra['payloads'] if item['keyword']=='publisher_extra')
        self.assertEqual(base64.b64decode(row['raw_base64']),b'{"future":true}')
        self.assertTrue(extra['reported_platform_is_not_mapper'])
        self.assertFalse(value['execution_evidence'])
        self.assertEqual(value['producer']['revision'],None)

    def test_evidence_channels_and_first_seen_are_reported_not_capture_hits(self):
        # bit5 played counts; bit7 sources. Header platform deliberately999:
        # it is preserved, never interpreted as HuC6280 bank geometry.
        counts=[3,4,0,8,8]+[0]*16379
        flags=[1,3,1<<31,1<<3,1<<3]+[0]*16379
        ch=b'DPCH'+struct.pack('<IIQII',1,999,16384,16384,(1<<5)|(1<<7))
        ch+=struct.pack('<16384I',*counts)+struct.pack('<16384I',*flags)
        first=b'DPFI'+struct.pack('<IIQ',1,1,7)+struct.pack('<IIQI',2,1<<31,123,4)
        value=png.import_png(self.file(envelope(text('dpCv',self.cv),text('dpCh',ch),text('dpFi',first))),self.source)
        self.assertEqual(value['extensions']['deepeel']['channels']['reported_platform'],999)
        self.assertEqual(value['extensions']['deepeel']['first_seen'],dict(version=1,entries=1,dropped=7))
        self.assertIn('deepeel-source-bit-31',value['ranges'][2]['evidence'])
        self.assertEqual(value['ranges'][0]['counts'],{'deepeel-play-exec-hits':3})
        self.assertNotIn('native_hits',value['ranges'][0]['counts'])
        self.assertEqual(value['identities'],[])

    def test_own_envelope_canonical_roundtrip_and_actual_rgb_scanlines(self):
        value=atlas.export_atlas(self.source)
        path=self.root/'ours.png';png.export_png(value,path)
        self.assertEqual(png.import_png(path,self.source),value)
        self.assertEqual(png.import_png(path),value)
        with self.assertRaises(FileExistsError):png.export_png(value,path)
        with self.assertRaises(ValueError):png.import_deepeel(path,self.source)
        raw=path.read_bytes();offset=8;image=b''
        while offset<len(raw):
            length=struct.unpack_from('>I',raw,offset)[0];kind=raw[offset+4:offset+8]
            if kind==b'IDAT':image+=raw[offset+8:offset+8+length]
            offset+=12+length
        scan=zlib.decompress(image)
        self.assertEqual(len(scan),(1+256*3)*128)
        self.assertTrue(all(scan[row*(1+256*3)]==0 for row in range(128)))

    def test_crc_duplicate_metadata_rle_and_compression_failures(self):
        good=envelope(text('dpCv',self.cv))
        corrupted=bytearray(good);corrupted[29]^=1
        cases=[bytes(corrupted),good[:-2],good+b'junk',
            envelope(text('dpCv',self.cv),text('dpCv',self.cv)),
            envelope(text('dpCv',bytes([1,0]))),
            envelope(text('dpCv',bytes([99,0x80,0x80,1]))),
            envelope(text('dpCv',bytes([1,0x80]))),
            envelope(text('dpCv',bytes([1,0x81,0x80,1]))),
            envelope(text('dpCv',self.cv[:-1])),
            envelope(chunk(b'zTXt',b'dpCv\0\0'+zlib.compress(self.cv)+b'trailing'))]
        for index,raw in enumerate(cases):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):png.import_png(self.file(raw,str(index)+'.png'),self.source)

    def test_dpch_and_dpfi_bounds_fail_closed(self):
        invalid=[('dpCh',b'DPCH'+struct.pack('<IIQII',1,1,16384,16384,1<<7)),
            ('dpCh',b'DPCH'+struct.pack('<IIQII',1,1,16385,16384,0)),
            ('dpCh',b'DPCH'+struct.pack('<IIQII',1,1,16384,8192,0)),
            ('dpCh',b'DPCH'+struct.pack('<IIQII',1,1,16384,16384,256)),
            ('dpFi',b'DPFI'+struct.pack('<IIQ',1,2,0)),
            ('dpFi',b'DPFI'+struct.pack('<IIQ',1,1,0)+struct.pack('<IIQI',16384,1,0,0))]
        for index,(key,raw) in enumerate(invalid):
            with self.subTest(index=index):
                with self.assertRaises(ValueError):png.import_png(self.file(envelope(text('dpCv',self.cv),text(key,raw)),str(index)+'.png'),self.source)

    def test_bounded_decompression_and_explicit_source_required(self):
        with patch.object(png,'MAX_METADATA_BYTES',1024):
            with self.assertRaisesRegex(ValueError,'bound'):
                png.import_png(self.file(envelope(text('dpCv',b'x'*2048))),self.source)
        with self.assertRaisesRegex(ValueError,'explicit source'):
            png.import_png(self.file(envelope(text('dpCv',self.cv)),'other.png'))
        other=self.root/'larger.bin';other.write_bytes(b'x'*16385)
        with self.assertRaisesRegex(ValueError,'fill source frame'):
            png.import_png(self.file(envelope(text('dpCv',self.cv)),'short.png'),other)

    def test_lossy_compatibility_has_no_fabricated_executed_code_or_counts(self):
        import json
        self.source.write_bytes(bytes.fromhex('A9 2A 00 00 00'))
        original=self.root/'capture.json';original.write_text(json.dumps(capture([row(native=7)],abi=29)))
        value=atlas.export_atlas(self.source,capture_path=original,physical_base=0x100000)
        out=self.root/'compat.png';png.export_png(value,out,deepeel_compat=True)
        metadata=independent_metadata(out);classes=independent_classes(metadata['dpCv'])
        self.assertEqual(classes[:5],[10,10,0,0,0])
        self.assertEqual(len(classes),16384)
        self.assertNotIn('dpCh',metadata)
        self.assertNotIn('deepeel_cov',metadata)
        report=json.loads(metadata['pce_coverage_compat'])
        self.assertTrue(report['lossy']);self.assertFalse(report['preserved_original_channels'])
        self.assertIn(b'inferred-code',metadata['deepeel_map'])
        self.assertEqual(png.import_png(out,self.source),value)
        # Unmapped identities must not be "helpfully" turned into ROM code.
        unmapped=atlas.export_atlas(self.source,capture_path=original)
        out2=self.root/'unmapped.png';png.export_png(unmapped,out2,deepeel_compat=True)
        self.assertEqual(set(independent_classes(independent_metadata(out2)['dpCv'])),{0})

    def test_unchanged_import_preserves_original_legacy_channels_exactly(self):
        import json
        ch=b'DPCH'+struct.pack('<IIQII',1,999,16384,16384,0)
        first=b'DPFI'+struct.pack('<IIQ',1,0,11)
        initial=self.file(envelope(text('dpCv',self.cv),text('dpCh',ch),text('dpFi',first),text('publisher_future',b'original')))
        value=png.import_png(initial,self.source)
        out=self.root/'preserved.png';png.export_png(value,out,deepeel_compat=True)
        metadata=independent_metadata(out)
        for key,expected in {'dpCv':self.cv,'dpCh':ch,'dpFi':first,'publisher_future':b'original'}.items():self.assertEqual(metadata[key],expected)
        self.assertEqual(independent_classes(metadata['dpCv'])[:5],[1,1,2,9,9])
        self.assertTrue(json.loads(metadata['pce_coverage_compat'])['preserved_original_channels'])
        self.assertEqual(png.import_png(out,self.source),value)
        # A changed atlas loses the unchanged-import privilege.
        value['ranges'][0]['nature']=['data-read']
        modified=self.root/'modified.png';png.export_png(value,modified,deepeel_compat=True)
        changed=independent_metadata(modified)
        self.assertNotIn('dpCh',changed)
        self.assertEqual(independent_classes(changed['dpCv'])[:2],[9,9])
        self.assertTrue(json.loads(changed['pce_coverage_compat'])['lossy'])

    def test_ambiguous_or_tampered_compatibility_representation_rejected(self):
        import json
        value=atlas.export_atlas(self.source)
        ambiguous=envelope(text(png.KEY,atlas.canonical_bytes(value)),text('dpCv',self.cv))
        with self.assertRaisesRegex(ValueError,'Ambiguous'):png.import_png(self.file(ambiguous),self.source)
        out=self.root/'bound.png';png.export_png(value,out,deepeel_compat=True)
        metadata=independent_metadata(out)
        report=json.loads(metadata[png.COMPAT_KEY]);report['atlas_sha256']='0'*64
        metadata[png.COMPAT_KEY]=atlas.canonical_bytes(report)
        bad=envelope(*(text(key,raw) for key,raw in metadata.items()))
        with self.assertRaisesRegex(ValueError,'binding'):png.import_png(self.file(bad,'tampered.png'),self.source)

    def test_omitted_original_channel_is_lossy_even_when_classification_is_exact(self):
        import json
        ch=b'DPCH'+struct.pack('<IIQII',1,999,16384,16384,1<<7)
        ch+=struct.pack('<16384I',*([1]+[0]*16383))
        initial=self.file(envelope(text('dpCv',self.cv),text('dpCh',ch)))
        # Exercise the real retention decision with a small bound; no parser
        # or payload decision is mocked. The dpCh bytes remain hash-bound.
        with patch.object(png,'MAX_RETAINED_PAYLOAD_BYTES',64):
            value=png.import_png(initial,self.source)
        channel=next(row for row in value['extensions']['deepeel']['payloads'] if row['keyword']=='dpCh')
        self.assertNotIn('raw_base64',channel)
        self.assertEqual(channel['sha256'],hashlib.sha256(ch).hexdigest())
        out=self.root/'partially-preserved.png';png.export_png(value,out,deepeel_compat=True)
        metadata=independent_metadata(out);report=json.loads(metadata[png.COMPAT_KEY])
        self.assertEqual(metadata['dpCv'],self.cv)
        self.assertEqual(independent_classes(metadata['dpCv'])[:5],[1,1,2,9,9])
        self.assertNotIn('dpCh',metadata)
        self.assertTrue(report['preserved_original_classification'])
        self.assertFalse(report['preserved_original_channels'])
        self.assertTrue(report['lossy'])
        self.assertEqual(report['omitted_original_keywords'],['dpCh'])
        self.assertEqual(png.import_png(out,self.source),value)
        report['lossy']=False
        metadata[png.COMPAT_KEY]=atlas.canonical_bytes(report)
        forged=envelope(*(text(key,raw) for key,raw in metadata.items()))
        with self.assertRaisesRegex(ValueError,'binding'):
            png.import_png(self.file(forged,'false-lossless.png'),self.source)

    def test_large_source_visual_is_fixed_and_legacy_compatibility_bounded(self):
        value=atlas.export_atlas(self.source)
        value['source']['size_bytes']=8*1024*1024*1024
        out=self.root/'large-source.png';png.export_png(value,out)
        self.assertLess(out.stat().st_size,100000)
        self.assertEqual(png.import_png(out),value)
        with self.assertRaisesRegex(ValueError,'64 MiB'):png.export_png(value,self.root/'too-large.png',deepeel_compat=True)
        self.assertFalse((self.root/'too-large.png').exists())


if __name__=='__main__':unittest.main()
