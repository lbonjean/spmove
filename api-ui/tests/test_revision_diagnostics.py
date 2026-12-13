from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib.error import HTTPError

from revision_diagnostics import observe,inspect_deferred,inspect_closed,refresh_candidates


class SizeChecks(TestCase):
    @patch("revision_diagnostics.validate_drive")
    def test_closed_download_link_check_is_bound_and_reads_only_one_metadata_page(self,validate):
        from uuid import uuid4,uuid5
        from copy import deepcopy
        from source_inventory import GRAPH
        uid=uuid4()
        job=Mock(job=str(uid),state=dict(sync="current",sourcesite="site",sourcedrive="b!drive"))
        row=dict(self.row,workid="2/file",versions=[dict(bytes=200000)])
        child=str(uuid5(uid,row["workid"]))
        state=dict(job=child,parent=job.job,package="group",phase="preparing",
                   sourceitem="file",sourcedrive="b!drive",sourcesite="site")
        result=dict(outcome="failed",reason="ValueError",child=child,**{"import":state})
        progress=dict(batch=dict(documents=[row]),sync={},outcomes={"file":result})
        original=deepcopy(result)
        job.blobs.get_blob_client.return_value.exists.return_value=False
        job.source.return_value=self.reader
        url=GRAPH+"/drives/b%21drive/items/file/versions"
        self.reader.metadata.side_effect=HTTPError("private",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            inspect_closed(job,progress)
        self.assertEqual(progress["sync"],{})
        self.reader.metadata.side_effect=None
        for link,expected in [(url.replace("%21","!")+"?cursor=private","literal-drive"),
                              ("https://example.invalid/?cursor=private","invalid-link"),
                              (url+"?cursor=private","exact")]:
            self.reader.metadata.reset_mock()
            self.reader.metadata.return_value={"value":[{"id":"1.0"}],"@odata.nextLink":link}
            progress["sync"]={}
            inspect_closed(job,progress)
            inspect_closed(job,progress)
            self.reader.metadata.assert_called_once_with(url)
            self.assertEqual(progress["sync"],dict(versionLinkChecks={"group":expected}))
        self.assertEqual(result,original)
        self.reader.open.assert_not_called()
        self.reader.metadata.reset_mock()
        progress["sync"]={}
        state["sourcedrive"]="different"
        inspect_closed(job,progress)
        self.reader.metadata.assert_not_called()
        self.assertEqual(progress["sync"],dict(versionLinkChecks={"group":"unbound"}))

    @patch("revision_diagnostics.validate_drive")
    def test_closed_size_diagnosis_is_once_only_and_metadata_only(self,validate):
        job=Mock(state=dict(sync="current",sourcesite="site",sourcedrive="drive"))
        job.source.return_value=self.reader
        self.row.update(deltaparent="dir")
        current=dict(self.item,name="a.xlsx",parentReference=dict(id="dir",driveId="drive"))
        self.reader.collection.return_value=[dict(id="2.0",size=5)]
        for item,expected in [(dict(current,eTag="new",size=5),"changed-size"),
                              (current,"item-version-size"),(dict(current,name="b.xlsx"),"location-changed"),
                              (dict(current,remoteItem={}),"unconfirmed")]:
            self.reader.metadata.return_value=item
            result=dict(outcome="failed",reason="IncompleteRevision")
            p=dict(batch=dict(documents=[self.row]),outcomes={"file":result},sync={})
            inspect_closed(job,p)
            inspect_closed(job,p)
            self.assertEqual(p["sync"].get("sizechecks",{}),{"xlsx":"changed"} if expected=="changed-size" else {})
            self.assertEqual(result,dict(outcome="failed",reason="IncompleteRevision",sourceAudit=expected))
        self.reader.open.assert_not_called()
        self.assertEqual(job.checkpoint.call_count,4)
        del result["sourceAudit"]
        self.reader.metadata.side_effect=HTTPError("url",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            inspect_closed(job,p)
        self.assertNotIn("sourceAudit",result)

    def test_only_affected_pending_rows_are_refreshed_at_the_exact_path(self):
        job=Mock(state=dict(sync="current",sourcedrive="drive"))
        row=dict(self.row,serial=False,workid="2/file",deltaparent="dir")
        p=dict(sync=dict(mode="current",page=2),outcomes={})
        read=job.source.return_value.metadata
        refresh_candidates(job,p,[row])
        p["sync"]["sizechecks"]={"xlsx":"changed"}
        for change in (dict(outcomes={"file":{"outcome":"failed"}}),dict(pipeline=[dict(ids=["file"])])):
            refresh_candidates(job,dict(p,**change),[row])
        for change in (dict(serial=True),dict(workid="2/file/individual"),dict(path="new.pdf"),dict(omission=True)):
            refresh_candidates(job,p,[dict(row,**change)])
        read.assert_not_called()
        item=dict(self.item,name="a.xlsx",eTag="fresh",size=5,parentReference=dict(id="dir",driveId="drive"))
        for change in (dict(id="other"),dict(name="b.xlsx"),dict(remoteItem={}),dict(size=-1),
                       dict(parentReference=dict(id="other",driveId="drive")),dict(eTag="original")):
            read.return_value=dict(item,**change)
            candidate=dict(row)
            refresh_candidates(job,p,[candidate])
            self.assertEqual(candidate["etag"],"original")
            self.assertEqual(candidate["sizeObservation"],"inconsistent" if "eTag" in change else "unconfirmed")
        read.return_value=dict(item,eTag="original",size=3)
        candidate=dict(row)
        refresh_candidates(job,p,[candidate])
        self.assertEqual(candidate["sizeObservation"],"same")
        read.reset_mock()
        read.return_value=item
        refresh_candidates(job,p,[row])
        refresh_candidates(job,p,[row])
        read.assert_called_once()
        self.assertIn("/drives/drive/root:/folder/a.xlsx?",read.call_args.args[0])
        self.assertEqual((row["etag"],row["priorETag"],row["versions"]),("fresh","original",[{"bytes":5}]))
        self.assertEqual(row["sizeObservation"],"refreshed")
        self.assertEqual(p["outcomes"],{})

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

    def test_only_changed_same_path_deferred_files_reenter_planning_once(self):
        from sync_recovery import refresh_deferred
        job=Mock(state=dict(sync="current",sourcedrive="drive"))
        read=job.source.return_value.metadata
        p=dict(batch=dict(documents=[self.row]),sync=dict(mode="current"),outcomes={"file":{}},refillblocked=True)
        item=dict(id="file",name="a.xlsx",file={},size=7,eTag="new",parentReference=dict(id="dir",driveId="drive"))
        for change in (dict(eTag="original"),dict(id="other"),dict(name="other.xlsx"),dict(remoteItem={}),
                       dict(parentReference=dict(id="dir",driveId="foreign")),dict(size=-1)):
            with patch.dict(self.row):
                read.return_value=dict(item,**change)
                refresh_deferred(job,p)
                self.assertEqual(self.row["etag"],"original")
                self.assertEqual(p["outcomes"],{"file":{}})
        read.reset_mock()
        for outcome in ({"publishing":True},{"previous":{"id":"target"}},{"import":{"phase":"submitted"}}):
            with patch.dict(p["outcomes"],file=outcome):
                refresh_deferred(job,p)
        with patch.dict(p,pipeline=[dict(ids=["file"])]):
            refresh_deferred(job,p)
        read.assert_not_called()
        read.return_value=item
        refresh_deferred(job,p)
        self.assertIn("/drives/drive/root:/folder/a.xlsx?",read.call_args.args[0])
        self.assertNotIn("refillblocked",p)
        self.assertEqual(self.row["etag"],"new")
        self.assertEqual(self.row["versions"],[{"bytes":7}])
        self.assertEqual(p["outcomes"],{})
        self.assertNotIn("serial",self.row)
        self.row.update(serial=True,workid=self.row["workid"]+"/individual")
        p["outcomes"]["file"]={}
        refresh_deferred(job,p)
        read.assert_called_once()
