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

    def sibling(self,stage):
        key=str(len(self.rows))
        self.rows.append(dict(self.rows[0],id=key,path=key+".txt",workid="0/"+key))
        self.assertTrue(parent.refill(self.job,self.progress))
        data=parent.initial(self.job,self.progress,self.progress["pipeline"][-1])
        data["step"]=stage
        local=data["local"]
        service=dict(local["outcomes"][key]["import"],job=data["key"])
        if stage=="status":
            service.update(phase="submitted",importid=str(uuid4()))
        local["package"]["import"]=service
        store.record(self.blobs,self.key,data["key"]).upload_blob(store.encoded(data))
        return data

    def test_swa_owner_resumes_timer_with_one_acknowledged_and_three_prepared_siblings(self):
        import base64
        import json
        from contextlib import contextmanager
        import operator_api
        import job_worker
        import transfer_limits
        transfer_limits.save(self.blobs,self.key,self.job.transfer_limits)
        submitted=self.sibling("status")
        waiting=[self.sibling("prepared") for _ in range(3)]
        original=self.record.data
        origin="https://operator.test"
        account=dict(tenant="b",id="test",upn="owner@example.test")
        policy=dict(origin=origin,operators={"owner":account})
        self.blobs.create_container("spmove-ui",dict(policy=json.dumps(policy)))
        principal=dict(identityProvider="aad",userId="owner",userDetails=account["upn"],userRoles=["authenticated"])
        request=Mock(method="POST",route_params={"action":"continue"},headers={
            "Origin":"https://other.invalid","X-MS-CLIENT-PRINCIPAL":base64.b64encode(json.dumps(principal).encode()).decode()})
        request.get_json.return_value=dict(job=self.key)
        @contextmanager
        def clients():
            yield self.blobs,self.job.credential
        with patch.dict("os.environ",AzureWebJobsStorage__accountName="test",DESTINATION_TENANT_ID="b"),patch(
                "operator_api.clients",clients),patch("job_worker.clients",clients),patch.object(
                store,"send") as send,patch.object(store,"download_depth",return_value=0),patch.object(
                LibraryJob,"process_document") as publish,patch("revision_diagnostics.inspect_closed"):
            self.assertEqual(operator_api.operator_route(request).status_code,403)
            request.headers["Origin"]=origin
            response=operator_api.operator_route(request)
            self.assertEqual(response.status_code,202)
            self.assertEqual(json.loads(response.get_body()),dict(job=self.key,unconfirmed=1))
            self.assertEqual(operator_api.operator_route(request).status_code,409)
            job_worker.run_job(self.key)
            self.assertEqual(self.control.metadata["phase"],"preparing",self.control.metadata.get("error"))
            self.assertEqual(self.control.metadata["failed"],"3")
            self.assertEqual(self.control.metadata["importwaiting"],"3")
            send.assert_called_once_with(self.job.credential,self.key,submitted["key"],"status")
            publish.assert_not_called()
        self.assertEqual(self.record.data,original)
        for data in [submitted,*waiting]:
            self.assertEqual(store.read(store.record(self.blobs,self.key,data["key"])),data)
        self.assertEqual(self.job.progress()["outcomes"]["1"]["reason"],"UnconfirmedPublication")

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

    def test_sibling_must_not_return_an_acknowledged_import_to_preparation(self):
        data=self.sibling("status")
        service=data["local"]["package"]["import"]
        record=store.record(self.blobs,self.key,data["key"])
        for stage,change in (("prepared",dict(phase="preparing")),("import",dict(phase="preparing")),
                             ("status",dict(importid=self.work["import"]["importid"])),
                             ("status",dict(importid="invalid")),("status",dict(parent=str(uuid4()))),
                             ("status",dict(destdrive="other")),("verify",dict(phase="submitted")),
                             ("import",dict(phase="dispatching",importid=None))):
            with self.subTest(stage=stage,fields=list(change)),patch.dict(service,change):
                data["step"]=stage
                record.upload_blob(store.encoded(data),overwrite=True)
                with self.assertRaises(TrialError):
                    self.request()
                self.assertEqual(self.control.metadata["phase"],"failed")
        # A saved acknowledgement belongs on the polling path even if the
        # original upload delivery ended before updating its queue stage.
        data["step"]="import"
        record.upload_blob(store.encoded(data),overwrite=True)
        self.assertEqual(self.request()["unconfirmed"],1)
        with patch("library_package.Package.submit") as submit:
            from pipeline_steps import advance
            self.assertEqual(advance(self.job,data,Mock()),("status",15))
            submit.assert_not_called()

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
