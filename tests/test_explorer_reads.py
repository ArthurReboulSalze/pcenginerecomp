"""Authored file-size allocation and fail-closed growth checks."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import dev_explore as ex


class ExplorerReadTests(unittest.TestCase):
    def test_small_file_requests_its_size_plus_one_not_maximum(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'tiny.json';path.write_bytes(b'{}\n')
            original=Path.open;requested=[]
            class Reader:
                def __enter__(self):return self
                def __exit__(self,*args):self.stream.close()
                def read(self,size):requested.append(size);return self.stream.read(size)
            def opened(candidate,*args,**kwargs):
                result=Reader();result.stream=original(candidate,*args,**kwargs);return result
            with patch.object(Path,'open',opened):self.assertEqual(ex._read(path),b'{}\n')
            self.assertEqual(requested,[4])

    def test_growth_during_read_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'tiny.json';path.write_bytes(b'{}\n')
            original=Path.open
            class Reader:
                def __enter__(self):return self
                def __exit__(self,*args):self.stream.close()
                def read(self,size):
                    with original(path,'ab') as out:out.write(b'x')
                    return self.stream.read(size)
            def opened(candidate,*args,**kwargs):
                result=Reader();result.stream=original(candidate,*args,**kwargs);return result
            with patch.object(Path,'open',opened):
                with self.assertRaisesRegex(ex.ExploreError,'changed during read'):ex._read(path)


if __name__=='__main__':unittest.main()
