"""Authored offline atlas round-trips, inert metadata and bounded viewer output."""
import base64
import copy
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import tempfile
import unittest

from pcerecomp.coverage_atlas import canonical_bytes, validate_atlas
from pcerecomp import coverage_viewer


class Document(HTMLParser):
    def __init__(self,text):
        super().__init__(convert_charrefs=True)
        self.elements=[];self.scripts=[];self.styles=[];self.current=None
        self.feed(text)

    def handle_starttag(self,tag,attributes):
        attributes=dict(attributes);self.elements.append((tag,attributes))
        if tag in ('script','style'):
            self.current=[tag,attributes,'']

    def handle_data(self,data):
        if self.current is not None:self.current[2]+=data

    def handle_endtag(self,tag):
        if self.current is not None and self.current[0]==tag:
            (self.scripts if tag=='script' else self.styles).append(self.current)
            self.current=None


def authored_atlas():
    digest='b'*64
    return dict(format='pce-coverage-atlas-1',schema=1,execution_evidence=False,advisory=True,
        source=dict(sha256='a'*64,size_bytes=32768,coordinate='raw-file-byte-offset',normalization='none'),
        producer=dict(name='Authored compiler fixture',revision=None,source_sha256=None),
        inputs=[dict(kind='capture',sha256=digest,size_bytes=123,
            metadata=dict(runtime_abi=29,checkpoint_origin=dict(sha256='c'*64,frame=0)))],
        ranges=[dict(start=0,length=32,nature=['code-observed'],evidence=['capture-historical'],
            counts=dict(historical_native_hits=18446744073709551615)),
            dict(start=512,length=64,nature=['data-static','table'],evidence=['reported'],counts={}),
            dict(start=8192,length=128,nature=['probable-code'],evidence=['inferred'],counts={})],
        identities=[dict(pc=0x4000,mpr=[255,248,128,129,130,131,132,0],data=[169,42],
            physical=[0x100000,0x100001],source_offsets=[0,1],native_hits=18446744073709551615,
            interpreted_hits=0,evidence=['capture-historical'],input_sha256s=[digest],
            contributions=[dict(input_sha256=digest,native_hits=18446744073709551615,interpreted_hits=0)])],
        extensions={})


class CoverageViewerTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)

    def write(self,atlas=None,name='atlas.html'):
        value=authored_atlas() if atlas is None else atlas
        path=self.root/name;receipt=coverage_viewer.write_viewer(value,path)
        return value,path,receipt,Document(path.read_text(encoding='utf-8'))

    def test_embedded_download_bytes_are_exact_canonical_atlas_and_receipt_hashes(self):
        value,path,receipt,document=self.write()
        data=next(script[2] for script in document.scripts if script[1].get('id')=='atlas-data')
        original=canonical_bytes(validate_atlas(value))
        self.assertEqual(base64.b64decode(data,validate=True),original)
        self.assertTrue(original.endswith(b'\n'))
        self.assertEqual(json.loads(original),value)
        self.assertEqual(receipt['atlas_sha256'],hashlib.sha256(original).hexdigest())
        self.assertEqual(receipt['html_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(receipt['size_bytes'],path.stat().st_size)
        self.assertIs(receipt['advisory'],True);self.assertIs(receipt['execution_evidence'],False)
        script=next(script[2] for script in document.scripts if 'id' not in script[1])
        self.assertIn('new Blob([canonical]',script)
        self.assertNotIn('new Blob([JSON.stringify',script)

    def test_untrusted_html_script_and_unicode_metadata_remain_inert_and_lossless(self):
        value=authored_atlas();attack='</script><script>alert("authored")</script><img src=x onerror=alert(1)>\u2028\u2029&'
        value['producer']['name']=attack[:128]
        value['inputs'][0]['metadata']['untrusted']=attack
        value['extensions']['untrusted']=attack
        _,path,_,document=self.write(value)
        self.assertEqual(len(document.scripts),2)
        self.assertNotIn(attack,path.read_text(encoding='utf-8'))
        data=next(script[2] for script in document.scripts if script[1].get('id')=='atlas-data')
        self.assertEqual(json.loads(base64.b64decode(data)),value)
        self.assertNotIn('innerHTML',coverage_viewer._SCRIPT)
        self.assertNotIn('document.write',coverage_viewer._SCRIPT)
        self.assertNotIn('eval(',coverage_viewer._SCRIPT)

    def test_hash_csp_permits_only_embedded_code_and_denies_network(self):
        _,_,_,document=self.write()
        policy=next(attributes['content'] for tag,attributes in document.elements
            if tag=='meta' and attributes.get('http-equiv')=='Content-Security-Policy')
        self.assertIn("default-src 'none'",policy);self.assertIn("connect-src 'none'",policy)
        self.assertNotIn("'unsafe-inline'",policy);self.assertNotIn("'unsafe-eval'",policy)
        for _,attributes,script in document.scripts:
            if attributes.get('id')=='atlas-data':continue
            expected=base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            self.assertIn("script-src 'sha256-"+expected+"'",policy)
        for _,_,style in document.styles:
            expected=base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
            self.assertIn("style-src 'sha256-"+expected+"'",policy)
        for tag,attributes in document.elements:
            self.assertNotIn(tag,('iframe','canvas','object','embed','img'))
            self.assertFalse(set(attributes)&{'src','style'})
        for forbidden in ('fetch(','XMLHttpRequest','WebSocket','WebGL','OffscreenCanvas'):
            self.assertNotIn(forbidden,coverage_viewer._SCRIPT)

    def test_large_sparse_source_stays_small_and_unmapped_context_is_retained(self):
        value=authored_atlas();value['source']['size_bytes']=8*1024*1024*1024
        value['identities'][0]['source_offsets']=None
        _,path,_,document=self.write(value)
        self.assertLess(path.stat().st_size,50000)
        data=next(script[2] for script in document.scripts if script[1].get('id')=='atlas-data')
        self.assertIsNone(json.loads(base64.b64decode(data))['identities'][0]['source_offsets'])
        self.assertIn('i<256',coverage_viewer._SCRIPT)
        self.assertIn('const pageSize=25',coverage_viewer._SCRIPT)
        self.assertIn('file offsets',coverage_viewer._SCRIPT)
        self.assertIn('presentationJSON',coverage_viewer._SCRIPT)
        self.assertIn('JSON.stringify(token)',coverage_viewer._SCRIPT)

    def test_existing_output_invalid_atlas_and_missing_parent_never_overwrite(self):
        value,path,_,_=self.write();original=path.read_bytes()
        with self.assertRaises(FileExistsError):coverage_viewer.write_viewer(value,path)
        self.assertEqual(path.read_bytes(),original)
        for name,changed in [('qualified',dict(value,execution_evidence=True)),
                             ('bad-schema',dict(value,schema=True))]:
            destination=self.root/(name+'.html')
            with self.subTest(name=name),self.assertRaises(ValueError):coverage_viewer.write_viewer(changed,destination)
            self.assertFalse(destination.exists())
        missing=self.root/'absent'/'atlas.html'
        with self.assertRaises(OSError):coverage_viewer.write_viewer(value,missing)
        self.assertFalse(missing.parent.exists())

    def test_summary_counts_explicit_unknown_plus_implicit_gaps_as_unknown(self):
        value=authored_atlas();value['source']['size_bytes']=100
        value['ranges']=[dict(start=0,length=25,nature=['unknown'],evidence=['reported'],counts={}),
            dict(start=25,length=50,nature=['code-static'],evidence=['reported'],counts={})]
        _,path,_,document=self.write(value)
        text=path.read_text(encoding='utf-8')
        self.assertIn('<b id="classified">50</b> classified bytes',text)
        self.assertIn('<b id="unknown-count">50</b> bytes without known classification',text)
        embedded=next(script[2] for script in document.scripts if script[1].get('id')=='atlas-data')
        self.assertEqual(json.loads(base64.b64decode(embedded))['ranges'],value['ranges'])
        self.assertIn('r.nature.length===1&&r.nature[0]==="unknown"?0:r.length',coverage_viewer._SCRIPT)
        self.assertIn('$("unknown-count").textContent=fmt(size-classified)',coverage_viewer._SCRIPT)

    def test_controls_have_unique_ids_labels_and_keyboard_navigation_contract(self):
        _,_,_,document=self.write()
        ids=[attributes['id'] for _,attributes in document.elements if 'id' in attributes]
        self.assertEqual(len(ids),len(set(ids)))
        labels={attributes['for'] for tag,attributes in document.elements if tag=='label'}
        for tag,attributes in document.elements:
            if tag in ('input','select'):self.assertIn(attributes['id'],labels)
        for key in ('ArrowRight','ArrowLeft','ArrowDown','ArrowUp','Home','End'):
            self.assertIn(key,coverage_viewer._SCRIPT)
        for control in ('unknown-only','identity-search','nature','evidence','zoom','download'):
            self.assertIn(control,ids)
        self.assertIn('role="status"',coverage_viewer._BODY)
        self.assertIn('Advisory, not native coverage',coverage_viewer._BODY)

    def test_composition_preserves_original_layers_counts_and_partial_projection(self):
        from pcerecomp.coverage_composition import compose_atlases
        original=authored_atlas();other=copy.deepcopy(original)
        other['producer']['name']='Independent authored data reporter'
        other['ranges']=[dict(start=0,length=32,nature=['data-static'],evidence=['reported'],
            counts=dict(reported_reads=7))]
        other['identities'][0]['source_offsets']=None
        before=[canonical_bytes(value) for value in (original,other)]
        combined=compose_atlases([original,other])
        self.assertIsNone(combined['identities'][0]['source_offsets'])
        self.assertEqual(combined['ranges'][0]['nature'],['code-observed','data-static'])
        self.assertEqual(combined['ranges'][0]['counts'],{})
        _,_,_,document=self.write(combined)
        encoded=next(script[2] for script in document.scripts if script[1].get('id')=='atlas-data')
        restored=json.loads(base64.b64decode(encoded))
        self.assertEqual(sorted(canonical_bytes(layer['document']) for layer in restored['extensions']['composition']['layers']),
            sorted(before))
        self.assertEqual(canonical_bytes(restored),canonical_bytes(combined))
        controls={attributes.get('id') for _,attributes in document.elements}
        self.assertIn('layer',controls)
        self.assertIn('Whole source',coverage_viewer._BODY)
        self.assertEqual(before,[canonical_bytes(value) for value in (original,other)])

    def test_hit_free_static_witnesses_survive_viewer_and_composed_layer_download(self):
        from pcerecomp.coverage_atlas import export_atlas
        from pcerecomp.coverage_static import export_static_atlas
        from pcerecomp.coverage_composition import compose_atlases
        from tests import test_declarations
        fixture=test_declarations.DeclarationTests();fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        alternate=[0]*7+[248]
        declaration=fixture.write(fixture.document([test_declarations.root(),
            test_declarations.root(mpr=alternate)]))
        static=export_static_atlas(fixture.image,declarations_path=declaration)
        self.assertEqual(static['identities'],[])
        witnesses=static['extensions']['static']['identities']
        self.assertEqual(len(witnesses),2)
        self.assertNotEqual(witnesses[0]['mpr'],witnesses[1]['mpr'])
        for witness in witnesses:
            self.assertNotIn('native_hits',witness);self.assertNotIn('interpreted_hits',witness)
        combined=compose_atlases([static,export_atlas(fixture.image)])
        _,_,_,document=self.write(combined)
        encoded=next(script[2] for script in document.scripts if script[1].get('id')=='atlas-data')
        restored=json.loads(base64.b64decode(encoded))
        self.assertEqual(restored['identities'],[])
        restored_static=next(layer['document'] for layer in restored['extensions']['composition']['layers']
            if 'static' in layer['document']['extensions'])
        self.assertEqual(restored_static['extensions']['static']['identities'],witnesses)
        self.assertIn('Static source witnesses',coverage_viewer._BODY)
        self.assertIn('no execution hits',coverage_viewer._BODY)


if __name__=='__main__':unittest.main()
