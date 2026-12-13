from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceModifiedError
from library_job import LibraryJob,claim_destination,release_destination
import library_sync as sync
import package_continuation as continuation
import pipeline_parent as parent
import pipeline_store as store
from test_library_copy import Blobs
from trial_import import TrialError


class ContinuationTests(TestCase):
    def setUp(self):
        self.blobs=Blobs()
        self.key=str(uuid4())
        self.state=dict(job=self.key,site="https://target.sharepoint.com/sites/test",sync="current",versionmode="current",
                        sourcetenant="a",desttenant="b",sourcedrive="src",destdrive="dst",sourcesite="srcsite",
                        destsite="dstsite",submitter="test",phase="failed",kind="library",error="IncompletePackage",
                        stage="sync",ended="2026-12-13T11:35:50+00:00",failed="3")
        self.job=LibraryJob(self.state,self.blobs,Mock())
        self.job.pipeline_enabled=True
        self.job.guard=Mock()
        self.job.optional_item=Mock(return_value=None)
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        self.rows=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",versions=[dict(bytes=3)])
                   for n in range(4)]
        self.progress=dict(inline=True,sync=sync.start(self.job),outcomes={},folders={"":{"id":"root"}},warnings={},
                           batch=dict(documents=self.rows,folders=[],removed=[]))
        self.blobs.create_container("spmove-job-"+self.key,metadata=self.state)
        self.control=self.blobs.get_container_client("spmove-job-"+self.key)
        claim_destination(self.blobs,self.state)
        self.assertTrue(parent.plan(self.job,self.progress,self.rows))
        self.data=parent.initial(self.job,self.progress,self.progress["pipeline"][0])
        self.data["step"]="done"
        self.local=self.data["local"]
        self.work=self.local["package"]
        self.work.update(deferred={"0":"IncompleteRevision"},ids=["1","2","3"])
        self.work["import"]=dict(self.local["outcomes"]["1"]["import"],phase="verified",
                                 job=self.data["key"],importid=str(uuid4()),cleaned="yes")
        for key in self.work["ids"]:
            result=self.local["outcomes"][key]
            result["import"].update(phase="verified",cleaned="yes")
            result["publishing"]=True
        self.local["outcomes"]["2"].update(outcome="created",written=3)
        self.local["outcomes"]["3"].update(outcome="failed",reason="HTTP403")
        self.record=store.record(self.blobs,self.key,self.data["key"])
        self.persist()

    def persist(self):
        self.record.upload_blob(store.encoded(self.data),overwrite=True)

    def request(self,owner="test"):
        return continuation.continue_remaining(self.blobs,self.job.credential,dict(id=owner),dict(job=self.key))

    def test_owner_continues_once_without_touching_original_or_replaying_any_file(self):
        original=self.record.data
        with patch.object(self.control,"set_container_metadata",wraps=self.control.set_container_metadata) as save:
            self.assertEqual(self.request(),dict(job=self.key,unconfirmed=1))
            self.assertEqual(save.call_args.kwargs,dict(lease=self.control,etag="etag",match_condition=MatchConditions.IfNotModified))
            with self.assertRaises(TrialError):
                self.request()
            save.assert_called_once()
        self.assertEqual(self.control.metadata["phase"],"preparing")
        self.assertEqual(self.control.metadata["ended"],"")
        self.job.state=self.control.metadata.copy()
        summary=Mock()
        with patch.object(store,"send") as send,patch.object(LibraryJob,"process_document") as publish:
            self.assertFalse(parent.reconcile(self.job,self.job.progress(),summary))
            publish.assert_not_called()
            send.assert_not_called()
        self.assertEqual(self.record.data,original)
        results=self.job.progress()["outcomes"]
        self.assertEqual(results["0"]["reason"],"IncompleteRevision")
        self.assertEqual(results["1"]["reason"],"UnconfirmedPublication")
        self.assertEqual(results["3"]["reason"],"HTTP403")
        self.assertEqual(summary.call_args.kwargs["created"],"1")
        self.assertEqual(summary.call_args.kwargs["failed"],"3")
        self.assertEqual(summary.call_args.kwargs["writtenbytes"],"3")

    def test_only_submitting_operator_with_current_reservation(self):
        with self.assertRaises(PermissionError):
            self.request("other")
        for change in (dict(phase="completed"),dict(phase="preparing"),dict(error="HTTP403"),
                       dict(cleaned="yes"),dict(sync="history"),dict(sealedpackage="old")):
            with patch.dict(self.control.metadata,change),self.assertRaises(TrialError):
                self.request()
        release_destination(self.blobs,self.state)
        claim_destination(self.blobs,dict(self.state,job=str(uuid4())))
        with self.assertRaises(PermissionError):
            self.request()

    def test_reject_ambiguous_mismatched_and_altered_evidence(self):
        service=self.work["import"]
        result=self.local["outcomes"]["1"]
        for obj,change in ((self.data,dict(step="uncertain")),(service,dict(phase="dispatching")),
                           (service,dict(importid="")),(service,dict(partial=True)),(service,dict(trustImport=False)),
                           (result,dict(written=3)),(result,dict(previous={"id":"old"})),
                           (result["import"],dict(sourceetag="other")),(self.work,dict(deferred={})),
                           (self.local["batch"]["documents"][0],dict(path="different"))):
            with patch.dict(obj,change),self.assertRaises(TrialError):
                self.persist()
                self.request()
        self.persist()
        with patch.object(self.control,"set_container_metadata",side_effect=ResourceModifiedError()),self.assertRaises(ResourceModifiedError):
            self.request()
        self.assertEqual(self.control.metadata["phase"],"failed")
        self.request()
        self.job.state=self.control.metadata.copy()
        self.data["polls"]=42
        self.persist()
        with self.assertRaisesRegex(TrialError,"IncompletePackage"):
            parent.reconcile(self.job,self.job.progress(),Mock())
