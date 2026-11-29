"""Authored stored-source TCP identity pages; no code reads or retail captures."""
import copy
import unittest

from scripts.dev_client import DevClient, DevError, ProtocolError
from tests.test_dev_client import Server, live_capture, live_page, ok


def identity_page(request, *, rows=2, extended=False):
    summary=live_capture(rows=rows)
    if extended:
        summary.update(runtime_abi=29,capacity=1048576,capture_schema=2,capture_format='pce-code-capture-2')
    page=live_page(summary,request)
    page.update(schema=2,identity_encoding='stored-instruction-bytes-v1')
    for row in page['sources']:
        # Same PC/all MPR/span, distinct retained historical operand bytes.
        row['data']=[0xa9,row['source_id']&255]
    return page


class CaptureIdentityTests(unittest.TestCase):
    def test_stored_byte_variants_have_distinct_complete_identities(self):
        with Server(lambda r:ok(r,capture=identity_page(r))) as server,DevClient(server.port) as client:
            page=client.capture_identities(0,2,2)
            self.assertEqual(page['identity_encoding'],'stored-instruction-bytes-v1')
            first,second=page['sources']
            self.assertEqual(first['pc'],second['pc'])
            self.assertEqual(first['mpr'],second['mpr'])
            self.assertEqual(first['physical'],second['physical'])
            self.assertEqual(first['data'],[0xa9,0])
            self.assertEqual(second['data'],[0xa9,1])
            self.assertEqual(server.requests,[dict(id=1,cmd='capture_identities',offset=0,limit=2,retired=2)])

    def test_invalid_schema_marker_and_unexpected_page_fields_close_connection(self):
        request=dict(offset=0,limit=1,retired=2)
        valid=identity_page(request)
        invalid=[]
        for key,value in [('schema',1),('schema',True),('identity_encoding','live-memory'),
                          ('identity_encoding',None),('unbound_live_bytes',[])]:
            invalid.append(valid|{key:value})
        missing=copy.deepcopy(valid);del missing['identity_encoding'];invalid.append(missing)
        for page in invalid:
            with self.subTest(page=page),Server(lambda r:ok(r,capture=page)) as server,DevClient(server.port) as client:
                with self.assertRaises(ProtocolError):client.capture_identities(**request)
                with self.assertRaisesRegex(DevError,'closed'):client.call('ping')

    def test_stored_data_types_bounds_extent_and_fields_fail_closed(self):
        request=dict(offset=0,limit=1,retired=2)
        for data in (None,'a900',[],[169],[169,0,0],[True,0],[-1,0],[256,0],[169,1.0],{'0':169}):
            page=identity_page(request);page['sources'][0]['data']=data
            with self.subTest(data=data),Server(lambda r:ok(r,capture=page)) as server,DevClient(server.port) as client:
                with self.assertRaises(ProtocolError):client.capture_identities(**request)
        for key in ('data','physical','mpr'):
            page=identity_page(request);del page['sources'][0][key]
            with self.subTest(missing=key),Server(lambda r:ok(r,capture=page)) as server,DevClient(server.port) as client:
                with self.assertRaises(ProtocolError):client.capture_identities(**request)
        page=identity_page(request);page['sources'][0]['live_data']=[169,0]
        with Server(lambda r:ok(r,capture=page)) as server,DevClient(server.port) as client:
            with self.assertRaises(ProtocolError):client.capture_identities(**request)

    def test_physical_translation_and_source_index_remain_required(self):
        request=dict(offset=0,limit=1,retired=2)
        for key,value in [('physical',[8191,0]),('source_id',1),('mpr',[0]*8),('pc',65534)]:
            page=identity_page(request);page['sources'][0][key]=value
            with self.subTest(key=key),Server(lambda r:ok(r,capture=page)) as server,DevClient(server.port) as client:
                with self.assertRaises(ProtocolError):client.capture_identities(**request)

    def test_legacy_source_pages_stay_code_free_and_schema_one(self):
        with Server(lambda r:ok(r,capture=live_page(live_capture(),r))) as server,DevClient(server.port) as client:
            page=client.capture_sources(0,1,2)
            self.assertEqual(page['schema'],1)
            self.assertNotIn('data',page['sources'][0])
            self.assertNotIn('identity_encoding',page)
        with Server(lambda r:ok(r,capture=identity_page(r))) as server,DevClient(server.port) as client:
            with self.assertRaises(ProtocolError):client.capture_sources(0,1,2)

    def test_server_rejection_keeps_connection_available(self):
        def respond(request):
            if request['cmd']=='capture_identities':
                return dict(id=request['id'],ok=False,error='stale capture token')
            return ok(request,pong=True)
        with Server(respond) as server,DevClient(server.port) as client:
            with self.assertRaisesRegex(DevError,'stale'):client.capture_identities(0,1,2)
            self.assertTrue(client.call('ping')['pong'])
            self.assertEqual([r['cmd'] for r in server.requests],['capture_identities','ping'])

    def test_bad_profile_and_argument_bounds_refused_before_send(self):
        with Server(lambda r:ok(r)) as server,DevClient(server.port) as client:
            for args in [(True,1,0),(0,True,0),(0,1,True),(-1,1,0),(65537,1,0),
                         (0,0,0),(0,257,0),(0,1,-1),(0,1,1<<53)]:
                with self.subTest(args=args),self.assertRaises(ValueError):client.capture_identities(*args)
            for profile in ('unknown',None,True,[],{}):
                with self.subTest(profile=profile),self.assertRaises(ValueError):
                    client.capture_identities(0,1,0,capture_profile=profile)
            with self.assertRaises(ValueError):client.capture_identities(1048577,1,0,capture_profile='extended')
            self.assertEqual(server.requests,[])

    def test_extended_profile_pages_above_legacy_limit_and_empty_terminal_page(self):
        count=70000
        with Server(lambda r:ok(r,capture=identity_page(r,rows=count,extended=True))) as server,DevClient(server.port) as client:
            page=client.capture_identities(69999,2,count,capture_profile='extended')
            self.assertEqual(page['sources'][0]['source_id'],69999)
            self.assertTrue(page['done']);self.assertEqual(page['next_offset'],count)
            empty=client.capture_identities(count,1,count,capture_profile='extended')
            self.assertEqual(empty['sources'],[]);self.assertTrue(empty['done'])

    def test_epoch_staleness_and_disabled_capture_are_not_identity_pages(self):
        request=dict(offset=0,limit=1,retired=2)
        invalid=[]
        page=identity_page(request);page['retired_instructions']=3;invalid.append(page)
        page=identity_page(request);page['offset']=1;invalid.append(page)
        page=identity_page(request);page['next_offset']=2;invalid.append(page)
        invalid.append(dict(schema=2,runtime_abi=29,enabled=False))
        for page in invalid:
            with self.subTest(page=page),Server(lambda r:ok(r,capture=page)) as server,DevClient(server.port) as client:
                with self.assertRaises(ProtocolError):client.capture_identities(**request)


if __name__=='__main__':
    unittest.main()
