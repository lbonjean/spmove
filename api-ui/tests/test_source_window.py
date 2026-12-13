from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import unquote
from uuid import uuid4

from source_window import probe


class SourceWindowTests(TestCase):
    def setUp(self):
        site,web,listing=(str(uuid4()) for _ in range(3))
        origin="tenant.sharepoint.com,"+site+","+web
        self.job=Mock(state=dict(sync="current",sourcesite=origin,sourcedrive="src"))
        self.job.transfer_limits=dict(trustImport=True)
        self.progress=dict(sync=dict(mode="current"),outcomes={})
        self.rows=[dict(id=str(n),etag="tag",deltaparent="p",path="mail/"+str(n)+".eml",
                        versions=[dict(bytes=3)]) for n in range(110)]
        work=dict(ids=[row["id"] for row in self.rows])
        work["import"]=dict(phase="submitted",importid=str(uuid4()),trustImport=True)
        self.data=dict(step="status",local=dict(package=work,batch=dict(documents=self.rows)))
        self.reader=self.job.source.return_value
        self.reader._validated_drive=(origin,"src")
        self.reader.pressure=None
        self.values=[dict(id=str(250+i),driveItem=dict(id=str(i),name=str(i)+".eml",size=3,eTag="tag",
                     file={},parentReference=dict(id="p",driveId="src"))) for i in range(32)]
        self.info=dict(siteId=site,webId=web,listId=listing,listItemId="250")
        self.anchor=dict(self.values[0]["driveItem"],sharepointIds=self.info)
        self.page=dict(value=self.values)

    def test_only_bounded_numeric_observations_escape_and_no_authority_changes(self):
        original=deepcopy(self.data)
        self.values[10]["driveItem"]["size"]=4
        self.values[11]["driveItem"]["eTag"]="other"
        self.values[12]["driveItem"]["parentReference"]["driveId"]="other"
        self.values[13]["driveItem"]["remoteItem"]={}
        self.values[14]["driveItem"]["name"]="foreign"
        self.reader.metadata.side_effect=[self.anchor,self.page]
        with patch("source_window.monotonic",side_effect=[1,1.125]):
            for _ in range(3):
                probe(self.job,self.progress,[self.data])
        self.assertEqual(self.progress,dict(sync=dict(mode="current",sourceWindows=[
            dict(result="complete",returned=32,matched=27,first24=19,elapsedMs=125)]),outcomes={}))
        original["local"]["batch"]["documents"]=self.rows
        self.assertEqual(original,self.data)
        self.assertEqual(self.reader.metadata.call_count,2)
        url=unquote(self.reader.metadata.call_args.args[0])
        self.assertIn("/lists/"+self.info["listId"]+"/items?",url)
        self.assertIn("fields/ID ge 187 and fields/ID le 314",url)
        self.assertIn("$top=128",url)
        self.job.checkpoint.assert_called_once()
        self.reader.open.assert_not_called()

    def test_one_alternative_after_bad_filter_and_no_bypass_of_throttling(self):
        error=HTTPError("private",400,"unsupported",{},None)
        self.reader.metadata.side_effect=[self.anchor,error,self.anchor,error]
        for _ in range(3):
            probe(self.job,self.progress,[self.data])
        self.assertEqual(self.reader.metadata.call_count,4)
        self.assertIn("id ge '187' and id le '314'",unquote(self.reader.metadata.call_args.args[0]))
        self.assertEqual(self.progress["sync"].pop("sourceWindows"),[dict(result="HTTP400")]*2)
        self.reader.metadata.side_effect=HTTPError("private",429,"wait",{"Retry-After":"60"},None)
        with self.assertRaises(HTTPError):
            probe(self.job,self.progress,[self.data])
        self.assertNotIn("sourceWindows",self.progress["sync"])

    def test_rejects_cross_site_continuation_missing_and_foreign_items(self):
        for anchor,page,reason in (
                (dict(self.anchor,sharepointIds=dict(self.info,webId=str(uuid4()))),None,"binding"),
                (self.anchor,dict(self.page,**{"@odata.nextLink":"private"}),"page"),
                (self.anchor,dict(value=[dict(self.values[0],id="999")]),"range"),
                (self.anchor,dict(value=self.values[1:]),"projection"),
                (self.anchor,dict(value=[dict(self.values[0],id="251")]),"identity")):
            self.reader.metadata.side_effect=[anchor,page]
            probe(self.job,self.progress,[self.data])
            self.assertEqual(self.progress["sync"].pop("sourceWindows"),[dict(result=reason)])

    def test_ineligible_work_never_issues_probe(self):
        for stage in ("verify","uncertain","prepared","download"):
            probe(self.job,self.progress,[dict(self.data,step=stage)])
        with patch.dict(self.job.state,sync="history"):
            probe(self.job,self.progress,[self.data])
        with patch.dict(self.data["local"]["package"],deferred={"a":"IncompleteRevision"}):
            probe(self.job,self.progress,[self.data])
        self.job.download_paused=True
        probe(self.job,self.progress,[self.data])
        self.job.source.assert_not_called()
