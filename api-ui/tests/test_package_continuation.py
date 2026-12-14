from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceModifiedError
from control_fixture import enroll
from job_control import control_state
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
        enroll(self,self.blobs,self.state)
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

    def request_poll(self,owner="test"):
        return continuation.continue_remaining(self.blobs,self.job.credential,dict(id=owner),
                                               dict(job=self.key,statusOnly=True))

    def stopped_poll(self):
        self.control.metadata.update(phase="indeterminate",error="ChildImportUncertain",
            pipelinestages="uncertain,prepared",parsercontinuation="active",parserretry="done",
            parserrestore="done",sealedpackage="older",unconfirmed="1")
        self.data=parent.initial(self.job,self.progress,self.progress["pipeline"][0])
        self.data.update(step="uncertain",attempts=4,submittedAt=50,polls=4,error="StageError")
        self.local=self.data["local"]
        self.work=self.local["package"]
        self.work["import"]=dict(self.local["outcomes"]["0"]["import"],phase="submitted",
                                  job=self.data["key"],importid=str(uuid4()),cursor="8")
        self.persist()
        self.sibling("prepared")

    def stopped_readback(self):
        self.stopped_poll()
        self.control.metadata["statusseal"]="prior/status"
        self.data.update(terminalObservedAt=60,attempts=1,error="HTTP404",verifyadmitted=2,
                         serviceClock=dict(JobEnd="2026-12-13T11:31:00"))
        self.work.update(deferred={"0":"IncompleteRevision"},ids=["1","2","3"])
        self.work["import"].update(phase="imported",sync="current")
        self.local["outcomes"]["1"]["import"].update(phase="verified",stagedid="one",
                                                       assurance="metadata",destinationetag="etag")
        self.persist()

    def test_owner_closes_only_unconfirmed_members_before_eligible_peers_can_publish(self):
        from contextlib import contextmanager
        import pipeline_steps
        self.stopped_readback()
        original=self.record.data
        before=store.read(self.record)
        with self.assertRaises(PermissionError):
            self.request("other")
        self.assertEqual(self.request(),dict(job=self.key,unconfirmed=2))
        with self.assertRaises(TrialError):
            self.request()
        self.assertEqual(self.record.data,original)
        self.job.state=control_state(self.control.metadata).copy()
        self.assertEqual(self.job.state["statusseal"],"prior/status")
        self.assertEqual(self.job.state["unconfirmed"],"3")
        self.assertEqual(self.job.state["parsercontinuation"],"")
        @contextmanager
        def lock(blob):
            yield Mock(),lambda data:blob.upload_blob(store.encoded(data),overwrite=True)
        with patch.object(store,"locked",lock):
            changed=store.read(self.record)
            changed["polls"]+=1
            with self.assertRaises(TrialError):
                continuation.resume_staging(self.job,self.record,changed)
            data=continuation.resume_staging(self.job,self.record,store.read(self.record))
        self.assertEqual(self.job.saved("sync/unconfirmed/"+self.job.state["readbackseal"]+".json"),before)
        self.assertEqual(data["step"],"readback")
        self.assertEqual(data["local"]["package"]["import"],self.work["import"])
        records=data["local"]["outcomes"]
        self.assertNotIn("outcome",records["0"])
        self.assertEqual(records["1"]["import"]["phase"],"verified")
        self.assertEqual([records[k]["reason"] for k in ("2","3")],["StagingUnconfirmed"]*2)
        data["step"]="verify"
        def publish(job,progress):
            for key,entry in progress["outcomes"].items():
                if key=="1":
                    entry.update(outcome="created",written=3)
                else:
                    self.assertEqual(entry["outcome"],"failed")
            return 0
        with patch("library_package.Package.submit") as submit,patch("library_package.Package.verify") as poll,\
                patch("trial_import.Trial.read_back") as readback,patch("job_worker.cleanup"),\
                patch("staging_index.publication_index"),patch.object(pipeline_steps,"publish",side_effect=publish):
            self.assertEqual(pipeline_steps.advance(self.job,data,Mock()),("done",0))
            submit.assert_not_called()
            poll.assert_not_called()
            readback.assert_not_called()

    def test_terminal_404_cannot_release_an_unacknowledged_or_changed_assignment(self):
        self.stopped_readback()
        result=self.local["outcomes"]["1"]
        for obj,change in ((self.data,dict(terminalObservedAt=None)),(self.data,dict(verifyadmitted=0)),
                (self.data,dict(error="HTTP403")),(self.data,dict(attempts=2)),
                (self.data["serviceClock"],dict(ambiguous=True)),(self.data["serviceClock"],dict(JobEnd="")),
                (self.work["import"],dict(importid="")),(self.work["import"],dict(phase="submitted")),
                (self.work["import"],dict(trustImport=False)),(self.work["import"],dict(partial=True)),
                (result,dict(publishing=True)),(result,dict(moveobserved=True)),
                (result,dict(previous={"id":"old"})),(result["import"],dict(stagedid="")),
                (result["import"],dict(assurance="other")),(result["import"],dict(destinationetag="")),
                (self.local["outcomes"]["2"],dict(outcome="created"))):
            with self.subTest(change=change),patch.dict(obj,change),self.assertRaises(TrialError):
                self.persist()
                self.request()

    def test_owner_resumes_only_the_same_status_cursor_and_preserves_prior_seal(self):
        from contextlib import contextmanager
        import pipeline_steps
        self.stopped_poll()
        before=self.record.data
        service=self.work["import"].copy()
        with self.assertRaises(PermissionError):
            self.request_poll("other")
        with self.assertRaises(TrialError):
            self.request()
        self.assertEqual(self.request_poll(),dict(job=self.key,statusOnly=True))
        with self.assertRaises(TrialError):
            self.request_poll()
        self.assertEqual(self.record.data,before)
        self.job.state=control_state(self.control.metadata).copy()
        self.assertEqual(self.job.state["sealedpackage"],"older")
        self.assertEqual(self.job.state["unconfirmed"],"1")
        self.assertEqual(self.job.state["parsercontinuation"],"")
        self.assertEqual(self.job.state["phase"],"preparing")
        @contextmanager
        def lock(blob):
            yield Mock(),lambda data:blob.upload_blob(store.encoded(data),overwrite=True)
        with patch.object(store,"locked",lock),patch("library_package.Package.submit") as submit, \
                patch("library_package.Package.verify") as verify:
            data=continuation.resume_poll(self.job,self.record,store.read(self.record))
            self.assertEqual(data["step"],"status")
            self.assertEqual(data["local"]["package"]["import"],service)
            self.assertEqual(data["statusReview"]["attempts"],4)
            self.assertEqual(store.read(self.record),data)
            with patch.object(pipeline_steps,"diagnose_wait",return_value="pending"):
                self.assertEqual(pipeline_steps.advance(self.job,data,Mock()),("status",60))
            verify.assert_called_once()
            submit.assert_not_called()
            data["step"]="uncertain"
            self.assertEqual(continuation.resume_poll(self.job,self.record,data)["step"],"uncertain")

    def test_status_review_rejects_any_missing_acknowledgement_or_published_member(self):
        self.stopped_poll()
        for obj,change in ((self.data,dict(terminalObservedAt=60)),(self.data,dict(polls=0)),
                (self.work["import"],dict(importid="")),(self.work["import"],dict(phase="dispatching")),
                (self.work["import"],dict(desttenant="other")),(self.work["import"],dict(trustImport=False)),
                (self.local["outcomes"]["0"],dict(written=0)),(self.local["outcomes"]["1"],dict(publishing=True)),
                (self.data,dict(statusReview={"attempts":4})),(self.control.metadata,dict(parserrestore="pending"))):
            with self.subTest(change=change),patch.dict(obj,change),self.assertRaises(TrialError):
                self.persist()
                self.request_poll()
        self.persist()
        self.request_poll()
        self.job.state=control_state(self.control.metadata).copy()
        self.data["local"]["package"]["import"]["cursor"]="9"
        with self.assertRaises(TrialError):
            continuation.resume_poll(self.job,self.record,self.data)

    def test_coordinator_schedules_only_status_for_the_approved_acknowledgement(self):
        from contextlib import contextmanager
        self.stopped_poll()
        self.request_poll()
        self.job.state=control_state(self.control.metadata).copy()
        @contextmanager
        def lock(blob):
            yield Mock(),lambda data:blob.upload_blob(store.encoded(data),overwrite=True)
        with patch.object(store,"locked",lock),patch.object(store,"send") as send, \
                patch.object(store,"download_depth",return_value=0),patch("revision_diagnostics.inspect_closed"):
            parent.reconcile(self.job,self.job.progress(),Mock())
        stages=[call.args[3] for call in send.call_args_list if len(call.args)>3 and call.args[2]==self.data["key"]]
        self.assertEqual(stages,["status"])
        self.assertEqual(store.read(self.record)["step"],"status")

    def test_http500_status_never_requeues_or_publishes_and_still_charges_a_slot(self):
        from pipeline_worker import retry
        from pipeline_buffer import capacity
        from copy_pressure import Pressure
        self.stopped_poll()
        self.data.update(step="status",attempts=0)
        retry(self.job,self.data,TrialError("HTTP500"),Pressure())
        self.assertEqual(self.data["step"],"uncertain")
        self.assertEqual(self.data["pollFault"],"HTTP500")
        self.persist()
        original=self.record.data
        self.job.state["phase"]="preparing"
        self.job.transfer_limits["upload"]=2
        with patch.object(store,"send") as send,patch.object(store,"download_depth",return_value=0), \
                patch("revision_diagnostics.inspect_closed"),patch.object(parent.buffer,"release"):
            parent.reconcile(self.job,self.job.progress(),Mock())
        saved=self.job.progress()
        self.assertEqual(self.record.data,original)
        self.assertEqual(set(saved["sync"]["withheldImports"]),{self.work["import"]["importid"]})
        self.assertEqual(set(saved["outcomes"]),set(self.work["ids"]))
        for result in saved["outcomes"].values():
            self.assertEqual((result["outcome"],result["reason"]),("failed","ImportStatusUnavailable"))
            self.assertNotIn("written",result)
        self.assertNotIn(self.data["key"],[g["child"] for g in saved["pipeline"]])
        self.assertFalse(any(self.data["key"] in call.args for call in send.call_args_list))
        self.assertEqual(capacity(self.job,saved["sync"],[]),1)
        self.job.transfer_limits["upload"]=1
        self.assertEqual(capacity(self.job,saved["sync"],[]),0)

    def test_only_documented_status_codes_are_kept(self):
        from io import BytesIO
        from trial_import import status_error_category
        for data,category in [
                (b'{"error":{"code":"-2147213145, Hidden message","message":"private"}}',"JobNotFound"),
                (b'{"odata.error":{"code":-2147213146}}',"JobStatusExpired"),
                (b'{"error":{"code":"private"}}',"Internal"),(b'private',"Internal")]:
            self.assertEqual(status_error_category(BytesIO(data)),category)

    def test_stopped_review_only_resumes_remaining_members_on_the_known_failure(self):
        self.stopped_poll()
        self.request_poll()
        original=self.control.metadata["statusseal"]
        self.control.metadata.update(phase="indeterminate",error="ChildImportUncertain",
                                     ended=self.state["ended"],parsercontinuation="active")
        self.data["statusReview"]=dict(seal=original.split("/")[1])
        self.data["pollFault"]="HTTP500"
        for obj,change in ((self.data,dict(pollFault="HTTP503")),(self.data["statusReview"],dict(seal="other")),
                           (self.local["outcomes"]["0"],dict(publishing=True))):
            with patch.dict(obj,change),self.assertRaises(TrialError):
                self.persist()
                self.request()
        self.persist()
        with self.assertRaises(TrialError):
            self.request_poll()
        self.request()
        self.assertEqual(self.control.metadata["statusseal"],original)
        self.assertEqual(self.control.metadata["unconfirmed"],"1")
        self.assertEqual(self.control.metadata["sealedpackage"],"older")
        self.assertTrue(self.control.metadata["withheldseal"].startswith(self.data["key"]+"/"))
        self.job.state=control_state(self.control.metadata)
        self.data["attempts"]+=1
        with self.assertRaises(TrialError):
            continuation.withhold_failed_status(self.job,self.progress,[self.data])

    def test_status_500_cannot_release_an_ambiguous_dispatch_or_lost_publication(self):
        self.stopped_poll()
        self.data["pollFault"]="HTTP500"
        for obj,change in ((self.work["import"],dict(phase="dispatching")),(self.data,dict(terminalObservedAt=1)),
                (self.local["outcomes"]["0"],dict(previous={"id":"old"})),(self.data,dict(pollFault="HTTP429")),
                (self.local["outcomes"]["0"],dict(publishing=True)),(self.work["import"],dict(trustImport=False))):
            with patch.dict(obj,change):
                continuation.withhold_failed_status(self.job,self.progress,[self.data])
                self.assertEqual(self.data["step"],"uncertain")
                self.assertFalse(self.progress["sync"].get("withheldImports"))
        with self.assertRaises(TrialError):
            continuation.withhold_failed_status(self.job,self.progress,[self.data,self.data])

    def unknown_index(self):
        self.control.metadata.update(phase="indeterminate",error="ChildImportUncertain",
            pipelinestages="uncertain,prepared",parsercontinuation="active",parserrestore="done",
            statusseal="prior/status",readbackseal="prior/readback",sealedpackage="older",unconfirmed="4")
        self.rows[:]=[dict(self.rows[0],path="notebook.onetoc2")]
        group=self.progress["pipeline"][0]
        group["ids"]=["0"]
        self.progress["sync"]["withheldImports"]={str(uuid4()):dict(key="prior",count=5,seal="saved")}
        self.data=parent.initial(self.job,self.progress,group)
        self.data.update(step="uncertain",attempts=4,verifyadmitted=1,admitted=2,uploadStartedAt=5,error="StageError")
        self.local=self.data["local"]
        self.work=self.local["package"]
        self.work["import"]=dict(self.local["outcomes"]["0"]["import"],phase="dispatching",job=self.data["key"])
        self.persist()
        self.sibling("prepared")

    def test_owner_withholds_unknown_index_once_and_keeps_both_reservations(self):
        from pipeline_buffer import capacity
        self.unknown_index()
        original=self.record.data
        with self.assertRaises(PermissionError):
            self.request("other")
        with self.assertRaises(TrialError):
            self.request_poll()
        self.assertEqual(self.request(),dict(job=self.key,unconfirmed=1))
        with self.assertRaises(TrialError):
            self.request()
        self.job.state=control_state(self.control.metadata).copy()
        self.assertEqual([self.job.state[k] for k in ("statusseal","readbackseal","sealedpackage","unconfirmed")],
                         ["prior/status","prior/readback","older","4"])
        self.assertEqual(self.job.state["parsercontinuation"],"")
        report=Mock()
        with patch.object(store,"send") as send,patch.object(store,"download_depth",return_value=0), \
                patch("revision_diagnostics.inspect_closed"),patch.object(parent.buffer,"release"), \
                patch("library_package.Package.submit") as submit,patch("library_package.Package.verify") as verify:
            self.assertTrue(parent.reconcile(self.job,self.job.progress(),report))
            submit.assert_not_called()
            verify.assert_not_called()
        saved=self.job.progress()
        self.assertEqual(self.record.data,original)
        self.assertEqual(set(saved["sync"]["withheldDispatches"]),{self.data["key"]})
        self.assertEqual(saved["sync"]["withheldImports"],self.progress["sync"]["withheldImports"])
        self.assertEqual(set(saved["outcomes"]),{"0"})
        result=saved["outcomes"]["0"]
        self.assertEqual((result["outcome"],result["reason"]),("failed","DispatchUnconfirmed"))
        self.assertNotIn("written",result)
        self.assertNotIn("importid",result["import"])
        self.assertEqual((report.call_args.kwargs["withheldfiles"],report.call_args.kwargs["withheldslots"]),("6","2"))
        self.assertNotIn(self.data["key"],[g["child"] for g in saved["pipeline"]])
        self.assertFalse(any(self.data["key"] in call.args for call in send.call_args_list))
        self.assertEqual(capacity(self.job,saved["sync"],[]),2)
        self.job.transfer_limits["upload"]=2
        self.assertEqual(capacity(self.job,saved["sync"],[]),0)

    def test_unknown_index_rejects_modified_unbound_or_acknowledged_evidence(self):
        self.unknown_index()
        for obj,change in ((self.data,dict(submittedAt=10)),(self.data,dict(serviceClock={})),
                (self.data,dict(polls=1)),(self.data,dict(attempts=3)),(self.work,dict(historyStaging=True)),
                (self.work["import"],dict(importid=str(uuid4()))),(self.work["import"],dict(desttenant="other")),
                (self.work["import"],dict(phase="submitted")),(self.work["import"],dict(trustImport=False)),
                (self.local["outcomes"]["0"],dict(written=0)),(self.local["outcomes"]["0"],dict(publishing=True)),
                (self.control.metadata,dict(parserrestore="pending")),(self.control.metadata,dict(dispatchseal="old"))):
            with self.subTest(change=change),patch.dict(obj,change),self.assertRaises(TrialError):
                self.persist()
                self.request()
        with patch.dict(self.rows[0],path="section.one"),self.assertRaises(TrialError):
            continuation.check_index(self.job,self.data)
        self.persist()
        self.request()
        self.job.state=control_state(self.control.metadata).copy()
        self.data["due"]+=1
        with self.assertRaises(TrialError):
            continuation.withhold_index(self.job,self.job.progress(),self.data)
        self.assertNotIn("withheldDispatches",self.job.progress()["sync"])

    def test_locked_sibling_must_have_a_distinct_completed_import_and_exact_proof(self):
        self.unknown_index()
        peer=self.sibling("readback")
        self.control.metadata["pipelinestages"]+=",readback"
        local=peer["local"]
        row=local["batch"]["documents"][0]
        row["path"]="section.one"
        self.job.checkpoint(self.progress)
        service=local["package"]["import"]
        service.update(phase="verified",cleaned="yes",importid=str(uuid4()))
        outcome=local["outcomes"][row["id"]]
        outcome["publishing"]=True
        outcome["import"].update(phase="verified",stagedid="item",destinationetag="etag",assurance="metadata")
        proof=dict(item="item",etag="etag",ctag="content",size=3,guid="guid",folder="folder",parent="parent")
        peer.update(submittedAt=1,polls=1,terminalObservedAt=10,serviceClock=dict(JobEnd="complete"),
                    sectionLock=dict(count=2,proof=proof),sectionRefusal="resourceLocked")
        blob=store.record(self.blobs,self.key,peer["key"])
        for obj,change in ((proof,dict(etag="changed")),(peer,dict(serviceClock={})),
                (peer,dict(sectionRefusal="malwareDetected")),(peer["sectionLock"],dict(count=3)),
                (service,dict(importid=next(iter(self.progress["sync"]["withheldImports"])))),
                (outcome,dict(outcome="failed"))):
            with self.subTest(change=change),patch.dict(obj,change),self.assertRaises(TrialError):
                blob.upload_blob(store.encoded(peer),overwrite=True)
                self.request()
        blob.upload_blob(store.encoded(peer),overwrite=True)
        self.assertEqual(self.request(),dict(job=self.key,unconfirmed=1))
        self.assertEqual(store.read(blob),peer)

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
            self.assertEqual(control_state(self.control.metadata)["phase"],"preparing",self.control.metadata.get("error"))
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
        self.assertEqual(control_state(self.control.metadata)["phase"],"preparing")
        self.assertEqual(self.control.metadata["ended"],"")
        self.job.state=control_state(self.control.metadata).copy()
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
        self.job.state=control_state(self.control.metadata).copy()
        self.data["polls"]=42
        self.persist()
        with self.assertRaisesRegex(TrialError,"IncompletePackage"):
            parent.reconcile(self.job,self.job.progress(),Mock())
