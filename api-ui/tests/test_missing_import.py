from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID,uuid4,uuid5

import missing_import
import pipeline_parent as parent
import pipeline_store as store
import pipeline_worker as worker
from test_library_copy import Blobs
from document_import import DocumentImport,ImportFailure


class MissingImportTests(TestCase):
    def setUp(self):
        uid=str(uuid4())
        site="https://target.sharepoint.com/sites/test"
        state=dict(job=uid,site=site,sync="current",versionmode="current",sourcesite="src",destsite="dst",
                   sourcedrive="a",destdrive="b",submitter="test")
        self.job=Mock(job=uid,state=state,site=site,blobs=Blobs(),pipeline_enabled=True)
        self.job.optional_item.return_value=None
        self.job.source.return_value.metadata.return_value=dict(id="file",eTag="tag",file={})
        self.job.request.side_effect=ImportFailure("HTTP404")
        self.row=dict(id="file",workid="5/file",etag="tag",path="folder/a.jpg",versions=[dict(bytes=3)])
        child=str(uuid5(UUID(uid),self.row["workid"]))
        package=str(uuid4())
        self.failed=dict(outcome="failed",reason="ImportErrors",child=child)
        self.failed["import"]=dict(state,parent=uid,job=child,sourceitem="file",sourceetag="tag",
                                   package=package,phase="failed")
        self.intent=dict(name="a.jpg",target={"fileId":str(uuid5(UUID(child),"a.jpg"))},driveId="b",siteId="dst",folderId="temp")
        self.inventory=dict(itemId="file",driveId="a",siteId="src",revisions=[dict(bytes=3)])
        self.progress=dict(sync=dict(mode="current"),batch=dict(documents=[self.row]),folders={"folder":{"id":"dest"}},
                           outcomes={"file":self.failed,"peer":dict(outcome="created")})
        self.summary=dict(state,parent=uid,job=package,phase="failed",importid=str(uuid4()),operation="migration-service",
                          error="ImportErrors",errors="1",files="1")
        work={"import":self.summary,"child":package,"ids":["file","peer"]}
        self.record=dict(parent=uid,key=package,step="done",local=dict(package=work,outcomes={"file":self.failed}))
        self.blob=store.record(self.job.blobs,uid,package)

    def schedule(self):
        self.blob.upload_blob(store.encoded(self.record),overwrite=True)
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]):
            return missing_import.schedule(self.job,self.progress)

    def test_one_missing_member_gets_a_new_durable_singleton_only_once(self):
        self.assertTrue(self.schedule())
        self.job.checkpoint.assert_called_once()
        self.assertEqual(self.job.request.call_count,2)
        self.assertEqual(self.job.optional_item.call_count,2)
        group,=self.progress["pipeline"]
        self.assertNotEqual(group["child"],self.record["key"])
        data=parent.initial(self.job,self.progress,group)
        self.assertTrue(worker.bound(self.job,data,group["child"]))
        self.assertEqual(data["local"]["outcomes"]["file"]["retrying"],"failed")
        self.assertEqual(self.row["omission"],self.failed["child"])
        self.assertFalse(self.schedule())
        self.progress["pipeline"]=[]
        self.progress["outcomes"]["file"]=self.failed
        self.assertFalse(self.schedule())

    def test_present_or_inconclusive_never_requeues(self):
        self.job.optional_item.return_value={"id":"existing"}
        self.assertFalse(self.schedule())
        self.setUp()
        for response in ([{}],[ImportFailure("HTTP404"),{}],[ImportFailure("HTTP403")]):
            self.setUp()
            self.job.request.side_effect=response
            self.assertFalse(self.schedule())
        self.setUp()
        self.job.request.side_effect=ImportFailure("HTTP429")
        with self.assertRaises(ImportFailure):
            self.schedule()
        self.job.request.side_effect=ImportFailure("HTTP404")
        self.job.optional_item.side_effect=[None,{"id":"racing"}]
        self.assertFalse(self.schedule())
        self.assertNotIn("pipeline",self.progress)

    def test_unconfirmed_or_changed_or_already_published_never_requeues(self):
        for change in (dict(phase="submitted"),dict(importid=None),dict(errors="2"),dict(files="2"),
                       dict(error="FatalError"),dict(phase="verified"),dict(site="foreign")):
            with patch.dict(self.summary,change):
                self.assertFalse(self.schedule())
        for change in (dict(previous={"id":"old"}),dict(publishing=True),dict(outcome="created")):
            with patch.dict(self.failed,change):
                self.assertFalse(self.schedule())
        with patch.dict(self.progress["outcomes"]["peer"],outcome="failed"):
            self.assertFalse(self.schedule())
        self.job.source.return_value.metadata.return_value["eTag"]="changed"
        self.assertFalse(self.schedule())
        self.job.request.assert_not_called()
        self.assertNotIn("pipeline",self.progress)
