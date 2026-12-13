from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib.error import HTTPError

from revision_diagnostics import observe,inspect_deferred


class SizeChecks(TestCase):
    def setUp(self):
        self.row=dict(id="file",path="folder/a.xlsx",etag="original",versions=[dict(bytes=3)],
                      serial=True,workid="2/file/individual")
        self.reader=Mock()
        self.item=dict(id="file",eTag="original",file={},size=3)
        self.reader.metadata.return_value=self.item

    def read(self,version,first,second):
        self.reader.collection.return_value=[dict(id="1.0",size=version)]
        def body(data):
            value=BytesIO(data)
            value.status=200
            value.headers={"Content-Length":str(len(data))}
            return value
        self.reader.open.side_effect=[body(first),body(second)]
        return observe(self.reader,"drive",self.row)

    def test_two_independent_reads_and_sizes(self):
        self.assertEqual(self.read(3,b"aaa",b"aaa"),"all-match")
        self.assertEqual(self.read(2,b"aaa",b"aaa"),"item-only")
        self.assertEqual(self.read(2,b"aa",b"aa"),"version-only")
        self.assertEqual(self.read(3,b"aa",b"aa"),"neither-shorter")
        self.assertEqual(self.read(3,b"aaa",b"aba"),"unstable")
        self.reader.metadata.side_effect=[self.item,dict(self.item,eTag="edited")]
        self.assertEqual(self.read(2,b"aa",b"aa"),"changed")

    @patch("revision_diagnostics.validate_drive")
    @patch("revision_diagnostics.observe",return_value="item-only")
    def test_once_only_for_deferred_no_mutations_or_hidden_quota_errors(self,probe,validate):
        job=Mock(state=dict(sync="current",sourcesite="site",sourcedrive="drive"))
        p=dict(batch=dict(documents=[self.row]),sync={},outcomes={})
        with patch.dict(self.row,serial=False):
            inspect_deferred(job,p)
        probe.assert_not_called()
        probe.side_effect=HTTPError("url",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            inspect_deferred(job,p)
        probe.side_effect=None
        inspect_deferred(job,p)
        inspect_deferred(job,p)
        self.assertEqual(p["sync"],dict(sizechecks={"xlsx":"item-only"}))
        self.assertEqual(p["outcomes"],{})
        job.checkpoint.assert_called_once()
