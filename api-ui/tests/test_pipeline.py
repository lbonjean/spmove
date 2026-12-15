import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, Mock
from uuid import uuid4

import pipeline_parent as parent
import pipeline_steps as steps
import pipeline_store as store
import pipeline_worker as worker
from copy_pressure import Pressure
from control_fixture import enroll
from library_job import LibraryJob,claim_destination
from library_package import Package
from library_sync import start
from test_library_copy import Blobs
from trial_import import Trial, TrialError
from selection_fixtures import direct_job


class SelectionPipelineTests(TestCase):
    def setUp(self):
        from library_sync import resolve_page
        self.job=job=direct_job([("projects",True),("archive",False)])
        job.pipeline_enabled=True
        self.graph=job.source()
        self.first,self.second=self.graph.projects_pages()
        self.progress=progress=job.progress()
        progress.update(sync=start(job),inline=True,outcomes={},folders={"":{"id":"root"},"Projects":{"id":"dest"}})
        resolve_page(job,progress["sync"],progress)
        self.rows=progress["batch"]["documents"]

    def group(self):
        self.assertTrue(parent.plan(self.job,self.progress,self.rows))
        return parent.initial(self.job,self.progress,self.progress["pipeline"][0])

    def test_delivery_matches_the_active_parent_even_after_an_interrupted_save(self):
        from selection_scope import control_record
        job=self.job
        job.state.update(phase="preparing")
        data=self.group()
        key=data["key"]
        private=store.record(job.blobs,job.job,key)
        private.upload_blob(store.encoded(data))
        policy={"policy":json.dumps({"selection":"paused"})}
        job.blobs.create_container("spmove-ui",metadata=policy)
        enroll(self,job.blobs,job.state)
        job.blobs.create_container("spmove-job-"+job.job,metadata=control_record(job.state))
        claim_destination(job.blobs,job.state)
        message=(job.job+"/"+key).encode()
        @contextmanager
        def clients(*,stage):
            yield job.blobs,job.credential
        @contextmanager
        def lock(blob):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send") as send, \
                patch.object(steps,"advance",return_value=("package",0)) as advance:
            worker.consume("download",message)
            advance.assert_not_called()
            policy["policy"]=json.dumps({"selection":"direct"})
            job.blobs.get_container_client("spmove-ui").metadata=policy
            for _ in range(2):
                worker.consume("download",message)
            advance.assert_called_once()
            self.assertNotIn("Projects",str(send.call_args_list))
            self.assertNotIn("scope",str(send.call_args_list))
            fresh=job.progress()
            fresh["pipeline"].clear()
            job.checkpoint(fresh)
            with self.assertRaisesRegex(TrialError,"InvalidSelection"):
                worker.consume("package",message)
            advance.assert_called_once()

    def test_foreign_members_or_changed_assignment_never_reach_a_stage_or_merge(self):
        from copy import deepcopy
        data=self.group()
        self.assertTrue(worker.bound(self.job,data,data["key"]))
        for field,value in (("scopeformat","2"),("scopedigest","0"*64),("sourceclient","other"),("file","Omit.pdf")):
            changed=deepcopy(data)
            changed["local"]["outcomes"]["doc"]["import"][field]=value
            self.assertFalse(worker.bound(self.job,changed,data["key"]))
        row=data["local"]["batch"]["documents"][0]
        with patch.dict(row,path="Projects/Archive/Omit.pdf"),patch.object(steps,"download") as download:
            self.assertFalse(worker.bound(self.job,data,data["key"]))
            with self.assertRaises(TrialError):
                steps.advance(self.job,data,Mock())
            download.assert_not_called()
        changed=deepcopy(data)
        changed["local"]["batch"]["documents"][0]["versions"][0]["bytes"]=3000
        store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(changed))
        with self.assertRaisesRegex(TrialError,"InvalidSelection"),patch.object(store,"send") as send:
            parent.reconcile(self.job,self.progress,Mock())
        send.assert_not_called()

    def test_drift_blocks_download_import_and_publication_even_if_file_etag_is_the_same(self):
        data=self.group()
        child=Trial(data["local"]["outcomes"]["doc"]["import"],self.job.blobs,self.job.credential)
        self.graph.items["doc"]["parentReference"]["id"]="archive"
        with patch.object(steps,"download") as download,patch.object(Package,"submit") as submit, \
                patch.object(child,"saved") as intent:
            for stage in ("download","import"):
                data["step"]=stage
                with self.assertRaisesRegex(TrialError,"SelectionReviewRequired"):
                    steps.advance(self.job,data,Mock())
            with self.assertRaisesRegex(TrialError,"SelectionReviewRequired"):
                self.job.publish(self.rows[0],self.progress,child,None)
            download.assert_not_called()
            submit.assert_not_called()
            intent.assert_not_called()

    def test_first_group_starts_before_enumeration_ends(self):
        self.assertTrue(parent.plan(self.job,self.progress,self.rows))
        self.assertNotIn(self.second,self.graph.reads)
        data=parent.initial(self.job,self.progress,self.progress["pipeline"][0])
        self.assertEqual(data["step"],"download")
        self.assertEqual(data["local"]["package"]["ids"],["doc"])
        self.assertEqual(set(data["local"]["outcomes"]),{"doc"})
        transferred,imported=[],[]
        def download(package):
            transferred.extend(child.state["sourceitem"] for child in package.members)
        def submit(package,save):
            imported.extend(child.state["sourceitem"] for child in package.members)
            save("submitted",importid=str(uuid4()))
        with patch.object(steps,"download",download),patch.object(steps,"prepare"),patch.object(Package,"submit",submit):
            data["step"],_=steps.advance(self.job,data,Mock())
            self.assertEqual(steps.advance(self.job,data,Mock()),("prepared",0))
            data["step"]="import"
            self.assertEqual(steps.advance(self.job,data,Mock())[0],"status")
        self.assertEqual(transferred,["doc"])
        self.assertEqual(imported,["doc"])
        self.assertNotIn(self.second,self.graph.reads)

    def test_refill_and_lookahead_share_selected_cursor_only(self):
        job,progress=self.job,self.progress
        progress["pipeline"]=[]
        self.assertTrue(parent.refill(job,progress,look_ahead=True))
        saved=job.progress()
        self.assertEqual(saved["pipeline"],[])
        self.assertEqual(saved["batch"]["ahead"],1)
        self.assertEqual(self.graph.reads.count(self.second),1)
        self.assertTrue(parent.refill(job,saved,look_ahead=True))
        data=parent.initial(job,saved,saved["pipeline"][0])
        self.assertEqual(data["local"]["package"]["ids"],["doc","late"])
        self.assertEqual(set(data["local"]["outcomes"]),{"doc","late"})
        self.assertFalse(any("/delta" in url for url in self.graph.reads))
        self.assertEqual(self.graph.versioned,[])


class PipelineTests(TestCase):
    def setUp(self):
        self.blobs=Blobs()
        self.uid=str(uuid4())
        state=dict(job=self.uid,site="https://target.sharepoint.com/sites/test",sync="current",versionmode="current",
                   sourcetenant="a",desttenant="b",sourcedrive="src",destdrive="dst",sourcesite="srcsite",
                   destsite="dstsite",submitter="test",phase="preparing",kind="library")
        self.job=LibraryJob(state,self.blobs,Mock())
        self.job.pipeline_enabled=True
        self.job.guard=Mock()
        self.job.optional_item=Mock(return_value=None)
        self.job.request=Mock(return_value={})  # Exercise individual fallback on incomplete listings.
        self.rows=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",versions=[dict(bytes=8_300_000)])
                   for n in range(60)]
        self.progress=dict(sync=start(self.job),outcomes={},folders={"":{"id":"root"}},warnings={},
                           batch=dict(documents=self.rows,folders=[],removed=[]))
        self.blobs.create_container("spmove-job-"+self.uid,metadata=state)
        enroll(self,self.blobs,state)
        claim_destination(self.blobs,state)
        self.save=Mock()

    def group(self):
        self.assertTrue(parent.plan(self.job,self.progress,self.rows))
        return parent.initial(self.job,self.progress,self.progress["pipeline"][0])

    def test_parallel_intents_preserve_order_and_block_a_changed_record(self):
        from trial_import import save_intents
        from threading import Barrier
        data=self.group()
        local=data["local"]
        members=[Trial(o["import"],self.blobs,self.job.credential) for o in local["outcomes"].values()]
        documents=[(dict(itemNumber=i+1,name=child.state["file"]),) for i,child in enumerate(members)]
        barrier=Barrier(4,timeout=5)
        for child in members[:4]:
            child.guard=barrier.wait
        save_intents(members,documents,"drive","folder","site",parallel=True)
        for child,doc in zip(members,documents):
            self.assertEqual(child.saved("intent.json"),dict(driveId="drive",folderId="folder",siteId="site",
                                                             name=doc[0]["name"],target=doc[0]))
        for child in members:
            child.guard=None
        save_intents(members,documents,"drive","folder","site",parallel=False)
        documents[7][0]["itemNumber"]=9000
        with self.assertRaisesRegex(TrialError,"JobEvidenceChanged"):
            save_intents(members,documents,"drive","folder","site",parallel=True)
        self.assertEqual(members[7].saved("intent.json")["target"]["itemNumber"],8)
        with self.assertRaisesRegex(TrialError,"InvalidPackageMembers"):
            save_intents([members[1],*members[1:]],documents,"drive","folder","site",parallel=True)

    def test_new_package_inherits_identity_and_mapping_without_coordinator_reports(self):
        private=dict(sourceclient=str(uuid4()),destclient=str(uuid4()),upn="demo@example.invalid",
                     authormapjob=str(uuid4()),parallel="6")
        reports=dict(diagnostics="not member evidence",ratewindow="x"*1344,created="700",timing="download=100",
                     limited="",error="old",packagephase="submitted",cleaned="yes",sampledstopped="yes")
        self.job.state.update(**private,**reports)
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        data=self.group()
        self.assertTrue(worker.bound(self.job,data,data["key"]))
        for result in data["local"]["outcomes"].values():
            state=result["import"]
            self.assertEqual({k:state[k] for k in private},private)
            self.assertFalse(set(state).intersection(reports))
            self.assertTrue(state["trustImport"])
        self.assertEqual({k:self.job.state[k] for k in reports},reports)

    def test_isolated_members_and_recover_missing_notification_before_merging(self):
        self.group()
        plans=self.progress["pipeline"]
        self.assertEqual(len(plans),2)
        stats=self.job.progress()["sync"]["planning"]
        self.assertEqual(set(stats),{"attempts","elapsed"})
        self.assertEqual(stats["attempts"],2)
        self.assertGreater(stats["elapsed"],0)
        self.assertTrue(set(plans[0]["ids"]).isdisjoint(plans[1]["ids"]))
        self.assertIn("pipeline",self.job.progress())
        with patch.object(store,"send") as send:
            for _ in range(2):
                self.assertTrue(parent.reconcile(self.job,self.progress,self.save))
            self.assertEqual(send.call_count,2)
            for notice in self.progress["notified"].values():
                notice["at"]-=61
            parent.reconcile(self.job,self.progress,self.save)
            self.assertEqual(send.call_count,4)
        for group in plans:
            blob=store.record(self.blobs,self.uid,group["child"])
            data=store.read(blob)
            self.assertTrue(worker.bound(self.job,data,data["key"]))
            data["step"]="done"
            for outcome in data["local"]["outcomes"].values():
                outcome.update(outcome="created",written=3)
            blob.upload_blob(store.encoded(data),overwrite=True)
        self.assertFalse(parent.reconcile(self.job,self.progress,self.save))
        self.assertEqual(self.save.call_args.kwargs["created"],"60")
        self.assertEqual(len(self.job.progress()["outcomes"]),60)
        self.assertNotIn("pipeline",self.job.progress())

    @patch.object(store,"send")
    def test_leased_stage_does_not_need_another_notification_and_recovers_on_release(self,send):
        data=self.group()
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        lease=SimpleNamespace(status="locked")
        response=blob.download_blob()
        response.properties.lease=lease
        with patch.object(blob,"download_blob",return_value=response) as download:
            self.assertTrue(parent.reconcile(self.job,self.progress,self.save))
            self.assertEqual(download.call_count,1)
            self.assertEqual(send.call_count,1)
            self.assertNotIn(key,self.progress["notified"])
            self.progress["notified"][key]=dict(stage="download",at=0)
            parent.reconcile(self.job,self.progress,self.save)
            self.assertEqual(send.call_count,1)
            lease.status="unlocked"
            parent.reconcile(self.job,self.progress,self.save)
            self.assertEqual(send.call_count,2)
            send.assert_called_with(self.job.credential,self.uid,key,"download")
            self.assertEqual(download.call_count,3)
        data["step"]="done"
        for outcome in data["local"]["outcomes"].values():
            outcome.update(outcome="created",written=3)
        blob.upload_blob(store.encoded(data),overwrite=True)
        parent.reconcile(self.job,self.progress,self.save)
        self.assertNotIn(key,self.job.progress()["notified"])
        self.assertEqual(set(self.progress["notified"]),{g["child"] for g in self.progress["pipeline"]})

    @patch.object(store,"send")
    def test_previous_lease_observation_cannot_hide_a_newly_admitted_stage(self,send):
        data=self.group()
        key=data["key"]
        data.update(step="prepared")
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        response=blob.download_blob()
        response.properties.lease=SimpleNamespace(status="locked")
        @contextmanager
        def lock(target):
            yield (self.job.guard,lambda current:target.upload_blob(store.encoded(current),overwrite=True))
        with patch.object(blob,"download_blob",return_value=response),patch.object(store,"locked",lock):
            parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(store.read(blob)["step"],"import")
        send.assert_any_call(self.job.credential,self.uid,key,"import")

    @patch.object(store,"send")
    def test_reload_waits_for_new_delivery_but_timer_recovers_a_lost_message(self,send):
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        self.group()
        with patch.object(store,"time",return_value=1000) as clock:
            self.assertTrue(parent.reconcile(self.job,self.progress,self.save))
            self.assertEqual(send.call_count,2)
            send.reset_mock()
            # No extra parent checkpoint just to persist the notification.
            for moment in (1001,1005,1011.99):
                clock.return_value=moment
                self.assertTrue(parent.reconcile(self.job,self.job.progress(),self.save))
                send.assert_not_called()
            clock.return_value=1012
            self.assertTrue(parent.reconcile(self.job,self.job.progress(),self.save))
            self.assertEqual(send.call_count,2)
            self.assertEqual({call.args[3] for call in send.call_args_list},{"download"})

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    @patch.object(store,"send")
    def test_fresh_admission_sends_once_and_changed_stage_does_not_inherit_grace(self,send):
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        data=self.group()
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        store.expect_delivery(data)
        data.update(step="prepared")
        blob.upload_blob(store.encoded(data))
        self.assertTrue(parent.reconcile(self.job,self.progress,self.save))
        self.assertEqual(sum(call.args[2:]==(key,"import") for call in send.call_args_list),1)
        send.reset_mock()
        self.assertTrue(parent.reconcile(self.job,self.job.progress(),self.save))
        send.assert_not_called()
        saved=store.read(blob)
        self.assertTrue(store.delivery_pending(saved))
        saved.update(step="status")
        self.assertFalse(store.delivery_pending(saved))

    def test_worker_owned_notice_starts_grace_only_when_due(self):
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        data=self.group()
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        with patch("job_worker.clients",clients),patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock()), \
                patch.object(store,"send") as send,patch.object(steps,"advance",return_value=("package",0)):
            worker.consume("download",(self.uid+"/"+key).encode())
            self.assertEqual(send.call_args_list[0].args[2:4],(key,"package"))
            record=store.read(blob)
            self.assertTrue(store.delivery_pending(record))
            send.reset_mock()
            parent.reconcile(self.job,self.job.progress(),self.save)
            self.assertEqual([call.args[3] for call in send.call_args_list],["download"])
        record.update(step="status",due=2000)
        with patch.object(store,"time",return_value=1940) as clock:
            store.expect_delivery(record)
            self.assertFalse(store.delivery_pending(record))
            clock.return_value=2000
            self.assertTrue(store.delivery_pending(record))
            self.assertFalse(store.delivery_pending(dict(record,due=1999)))
            clock.return_value=2012
            self.assertFalse(store.delivery_pending(record))

    def test_delivery_hint_is_advisory_for_trusted_current_assignments_only(self):
        data=self.group()
        member=next(iter(data["local"]["outcomes"].values()))["import"]
        for mode,trust in (("current",False),("changes",True),("history",True)):
            member.update(sync=mode,trustImport=trust)
            data.update(delivery=["download",0,store.time()])
            store.expect_delivery(data)
            self.assertNotIn("delivery",data)
        for damaged in (None,False,[],{},["download",0,"1"],["download",0,store.time()+30]):
            self.assertFalse(store.delivery_pending(dict(data,delivery=damaged)))
        data.update(step="done",delivery=["download",0,store.time()])
        store.expect_delivery(data)
        self.assertNotIn("delivery",data)

    def test_never_handoff_pending_or_existing_target(self):
        self.progress["package"]={}
        self.assertFalse(parent.plan(self.job,self.progress,self.rows))
        del self.progress["package"]
        self.job.optional_item.return_value={"id":"existing"}
        self.assertFalse(parent.plan(self.job,self.progress,self.rows))
        self.assertEqual(self.progress["outcomes"],{})

    def test_start_download_before_unrelated_folder_fields_without_retrying(self):
        self.progress["batch"]["folders"]=[dict(path="unrelated")]
        self.assertTrue(parent.seed_download(self.job,self.progress))
        self.assertEqual(len(self.job.progress()["pipeline"]),1)
        self.assertFalse(parent.seed_download(self.job,self.progress))
        self.assertNotIn("processed",self.progress["batch"])

    def test_preparation_failure_is_retained_and_never_redispatched(self):
        data=self.group()
        self.progress["pipeline"]=self.progress["pipeline"][:1]
        worker.retry(self.job,data,TrialError("HTTP403"),Pressure())
        self.assertEqual(data["step"],"fallback")
        store.record(self.blobs,self.uid,data["key"]).upload_blob(store.encoded(data))
        self.assertFalse(parent.reconcile(self.job,self.progress,self.save))
        self.assertEqual(self.save.call_args.kwargs["packageissue"],["download","HTTP403",len(data["local"]["package"]["ids"])])
        for key in data["local"]["package"]["ids"]:
            result=self.progress["outcomes"][key]
            self.assertEqual((result["outcome"],result["reason"]),("failed","HTTP403"))
        self.assertNotIn("pipeline",self.job.progress())

    def test_foreign_member_fails_binding(self):
        data=self.group()
        data["local"]["outcomes"]["0"]["import"]["destdrive"]="foreign"
        self.assertFalse(worker.bound(self.job,data,data["key"]))

    def test_lost_ack_does_not_repeat_post(self):
        data=self.group()
        data.update(step="import")
        def submit(save):
            save("dispatching")
            raise TimeoutError
        with patch.object(Package,"submit",side_effect=submit) as post:
            with self.assertRaises(TimeoutError):
                steps.advance(self.job,data,Mock())
            self.assertEqual(steps.advance(self.job,data,Mock()),("readback",60))
            post.assert_called_once()

    def test_one_poll_per_delivery_and_no_content_check_before_end(self):
        data=self.group()
        data.update(step="status")
        state=dict(data["local"]["outcomes"]["0"]["import"],phase="submitted",importid=str(uuid4()))
        data["local"]["package"]["import"]=state
        with patch.object(Package,"request",side_effect=[dict(Logs=[],NextToken=7),
                dict(Logs=[dict(Event="JobEnd",TotalErrors=0)])]) as poll,patch.object(Package,"read_back") as read:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            self.assertEqual(poll.call_count,1)
            self.assertEqual(steps.advance(self.job,data,Mock()),("readback",0))
            self.assertIn("nextToken=7",poll.call_args.args[1])
            read.assert_not_called()
        self.assertEqual(data["polls"],2)

    def test_delayed_queue_only_contains_ids(self):
        data=self.group()
        with patch.dict("os.environ",AzureWebJobsStorage__accountName="example"),patch.object(store,"QueueClient") as queue:
            store.send(self.job.credential,self.uid,data["key"],"status",15.2)
            queue.return_value.__enter__.return_value.send_message.assert_called_once_with(
                self.uid+"/"+data["key"],visibility_timeout=16)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_large_started_import_cannot_block_small_packages_after_quiet_restart(self,clock):
        import pipeline_buffer as buffer
        self.rows[0]["versions"]=[dict(bytes=11_698_959_872)]
        self.progress["pipeline"]=[]
        for _ in range(3):
            self.assertTrue(parent.refill(self.job,self.progress))
        groups=[parent.initial(self.job,self.progress,g) for g in self.progress["pipeline"]]
        for d in groups:
            d["step"]="prepared"
            work=d["local"]["package"]
            work["import"]=dict(d["local"]["outcomes"][work["ids"][0]]["import"],job=d["key"])
        active=groups[0]
        active.update(step="status",admitted=1,submittedAt=650,polls=4)
        state=active["local"]["package"]["import"]
        uid=str(uuid4())
        state.update(phase="submitted",importid=uid)
        start=dict(JobId=uid,Time="12/13/2026 10:11:30.123",Event="JobStart")
        with patch.object(Package,"request",return_value=dict(Logs=[start],NextToken=7)),patch.object(
                steps,"time",return_value=990),patch.object(steps,"diagnose_wait",return_value="JobStart"):
            self.assertEqual(steps.advance(self.job,active,Mock()),("status",60))
        def capacity(items=groups,**extra):
            cursor=dict(importwindow=dict(limit=1,success=0),largesuccess=1,probeafter=999)
            cursor.update(extra)
            return buffer.capacity(self.job,cursor,items)
        self.assertEqual(capacity(),2)
        self.assertEqual(capacity(groups[:2]),1)
        self.assertEqual(capacity(groups+[dict(step="readback")]),1)
        self.assertEqual(capacity(probeafter=1001),1)
        self.assertEqual(capacity(largesuccess=0),1)
        self.job.transfer_limits=dict(download=2,upload=1)
        self.assertEqual(capacity(),1)
        self.job.transfer_limits["upload"]=4
        self.job.download_paused=True
        self.assertEqual(capacity(),1)
        self.job.download_paused=False
        for obj,change in ((active,dict(lastPollAt=899)),(active,dict(submittedAt=890)),
                           (active,dict(limited="HTTP429")),(groups[1],dict(error="SharedBackoff")),
                           (active["serviceClock"],dict(ambiguous=True)),(active["serviceClock"],dict(JobStart=None)),
                           (state,dict(lastevent="JobQueued")),(state,dict(phase="dispatching")),
                           (groups[2]["local"]["batch"]["documents"][0]["versions"][0],dict(bytes=300_000_000))):
            with patch.dict(obj,change):
                self.assertEqual(capacity(),1,change)
        with patch.object(Package,"request",return_value=dict(Logs=[dict(start,Event="JobWarning"),start],NextToken=8)),patch.object(
                steps,"time",return_value=995):
            self.assertEqual(steps.advance(self.job,active,Mock()),("status",60))
        self.assertTrue(active["serviceClock"]["issue"])
        self.assertEqual(capacity(),1)

    def test_status_records_only_bounded_issue_categories_without_relaxing_admission(self):
        data=self.group()
        data.update(step="status")
        key=str(uuid4())
        state=dict(data["local"]["outcomes"]["0"]["import"],phase="submitted",importid=key)
        data["local"]["package"]["import"]=state
        issue=dict(JobId=key,Event="JobWarning",WarningCode=-12345,
                   Message="Unknown user private@example.com https://example.com/hidden?token=private")
        with patch.object(Package,"request",return_value=dict(Logs=[issue,issue],NextToken=7)) as poll:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            poll.assert_called_once()
        self.assertEqual(data["serviceClock"],dict(issue=True,earlyIssue=True,notices={"warning+-12345+user":2}))
        self.assertNotIn("detail",state)
        from import_diagnostics import notice
        clock={}
        notice(clock,key,[dict(issue,WarningCode=i) for i in range(50)],True)
        self.assertNotIn("earlyIssue",clock)
        self.assertEqual(len(clock["notices"]),5)
        self.assertEqual(clock["notices"]["other"],46)
        self.assertNotIn("private",json.dumps(clock))

    def test_service_clock_tracks_only_this_import_across_status_deliveries(self):
        data=self.group()
        data.update(step="status")
        uid=str(uuid4())
        state=dict(data["local"]["outcomes"]["0"]["import"],phase="submitted",importid=uid)
        data["local"]["package"]["import"]=state
        def event(name,stamp):
            return dict(JobId=uid,Time="12/13/2026 10:"+stamp,Event=name,Message="private")
        queued=event("JobQueued","10:50.123")
        start=event("JobStart","11:30.123")
        end=event("JobEnd","11:38.100")
        with patch.object(Package,"request",side_effect=[
                dict(Logs=[queued,dict(start,JobId=str(uuid4())),dict(start,Time="invalid")],NextToken=7),
                dict(Logs=[queued,json.dumps(start),end])]) as poll:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            self.assertEqual(data["serviceClock"],{"JobQueued":"2026-12-13T10:10:50.123"})
            self.assertEqual(steps.advance(self.job,data,Mock()),("readback",0))
            self.assertEqual(poll.call_count,2)
        self.assertEqual(data["serviceClock"],dict(JobQueued="2026-12-13T10:10:50.123",
            JobStart="2026-12-13T10:11:30.123",JobEnd="2026-12-13T10:11:38.100"))
        from import_clock import observe
        for extra in (dict(start,TotalRetryCount="1"),event("JobStart","11:31.123"),event("JobEnd","11:00.123")):
            clock={}
            observe(clock,uid,[start,extra])
            self.assertTrue(clock["ambiguous"])

    def test_progress_and_postponement_use_existing_polls_without_changing_stage_or_assignments(self):
        data=self.group()
        data.update(step="status")
        uid=str(uuid4())
        state=dict(data["local"]["outcomes"]["0"]["import"],phase="submitted",importid=uid)
        work=data["local"]["package"]
        work["import"]=state
        progress=dict(JobId=uid,Time="12/14/2026 10:11:12.513",Event="JobProgress",FilesCreated="1",Url="private")
        postponed=dict(progress,Time="12/14/2026 10:12:18.040",Event="JobPostponed")
        with patch.object(Package,"request",side_effect=[
                dict(Logs=[progress],NextToken=7),dict(Logs=[],NextToken=8),
                dict(Logs=[json.dumps(postponed)],NextToken=9)]) as poll:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            seen=dict(data["serviceReport"])
            self.assertEqual(seen["created"],1)
            self.assertNotIn("private",json.dumps(seen))
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            self.assertEqual(data["serviceReport"],seen)
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            self.assertEqual(state["lastevent"],"JobPostponed")
            self.assertEqual(state["phase"],"submitted")
            self.assertNotIn("created",data["serviceReport"])
            self.assertEqual(poll.call_count,3)
            self.assertEqual(state["cursor"],"9")
            for call in poll.call_args_list:
                self.assertEqual(call.args[0],"migration-progress")

    def test_nonoverlapping_allocation_and_shared_backoff(self):
        self.assertEqual(store.reserve(self.job,45,20),45)
        self.assertEqual(store.reserve(self.job,46,3),65)
        self.assertEqual(store.reserve(self.job,100,1),100)
        data=self.group()
        with patch("pipeline_store.time",return_value=100):
            worker.retry(self.job,data,TrialError("HTTP429","120"),Pressure())
            self.assertEqual(store.deadline(self.job),220)
            self.assertEqual(store.throttle(self.job,60),220)
        self.assertEqual(data["due"],220)

    def test_publication_order_assignment_and_legacy_trial_are_pinned_to_the_group(self):
        self.job.transfer_limits={"trustImport":True,"download":4,"upload":6}
        self.rows[:]=[dict(id=str(n),path=f"entry-{n}.png",workid=f"0/{n}",etag="tag",
                           versions=[dict(bytes=1024)]) for n in range(450)]
        cursor=self.progress["sync"]
        first=self.group()
        self.assertTrue(first["local"]["package"]["preferredOrder"])
        second=parent.initial(self.job,self.progress,self.progress["pipeline"][1])
        self.assertTrue(second["local"]["package"]["preferredOrder"])
        self.assertEqual(cursor["orderProbes"],{first["key"]:"waiting",second["key"]:"waiting"})
        self.assertTrue(worker.bound(self.job,first,first["key"]))
        cursor["orderTrial"]=first["key"]
        replay=parent.initial(self.job,self.progress,self.progress["pipeline"][0])
        self.assertTrue(replay["local"]["package"]["orderTrial"])
        self.assertNotIn("preferredOrder",replay["local"]["package"])

    def test_trial_gap_applies_to_the_larger_of_observed_and_reserved_numbers(self):
        self.assertEqual(store.reserve(self.job,45,20),45)
        self.assertEqual(store.reserve(self.job,46,249,folder_id=44,gap=16),81)
        self.assertEqual(store.reserve(self.job,400,64,gap=16),416)
        for start,count,gap in [(450,64,200),(450,63,16),(2**31-80,65,16)]:
            with self.assertRaisesRegex(ValueError,"Invalid trial list number range"):
                store.reserve(self.job,start,count,gap=gap)
        self.assertEqual(store.reserve(self.job,401,1),480)

    def test_spacing_trial_is_separate_bounded_and_never_opens_the_original_gate(self):
        self.job.transfer_limits={"trustImport":True,"download":4,"upload":6}
        cursor=self.progress["sync"]
        cursor["orderProbes"]={"one":"confirmed","two":"held","three":"confirmed"}
        proof=dict(checked=True,errors=1,absent=1,number="file",position=1,files=17,matched=17,members=18)
        def reserve():
            group=dict(ids=list(range(70)),child=str(uuid4()))
            parent.choose_order(self.job,self.progress,group)
            return group
        for change in (dict(number="folder"),dict(position=2),dict(files=16),dict(errors=2),
                       dict(checked=False),dict(absent=2),dict(members=17),dict(matched=None)):
            cursor["lastimporterror"]=dict(proof,**change)
            self.assertNotIn("highestFirst",reserve())
        cursor["lastimporterror"]=proof
        self.rows[:]=[dict(id=str(n),path=f"entry-{n}.png",workid=f"0/{n}",etag="tag",
                           versions=[dict(bytes=1024)]) for n in range(249)]
        first=self.group()
        self.assertTrue(first["local"]["package"]["spacedOrder"])
        self.assertTrue(first["local"]["package"]["preferredOrder"])
        probes=[self.progress["pipeline"][0],reserve(),reserve()]
        self.assertEqual(len(cursor["spacingProbes"]),3)
        self.assertNotIn("highestFirst",reserve())
        for group in probes:
            work=dict(group,renumbered=0,numberGap=16)
            work["import"]=dict(phase="verified",importid=str(uuid4()),trustImport=True)
            results={k:dict(outcome="created",contentverified="metadata") for k in group["ids"]}
            parent.observe_order(cursor,dict(local=dict(package=work,outcomes=results),key=group["child"],
                                              step="done",serviceClock=dict(JobEnd="ok")))
        self.assertEqual(set(cursor["spacingProbes"].values()),{"confirmed"})
        self.assertEqual(cursor["orderProbes"]["two"],"held")
        self.assertNotIn("highestFirst",reserve())

    def test_order_trial_excludes_singletons_strict_serial_and_history(self):
        group=dict(ids=list(range(128)),child=str(uuid4()))
        cursor=self.progress["sync"]
        self.job.transfer_limits=dict(trustImport=True,upload=3)
        parent.choose_order(self.job,self.progress,dict(group,ids=["one"]))
        parent.choose_order(self.job,self.progress,dict(group,upgrades=["history"]))
        self.job.transfer_limits=dict(trustImport=False,upload=3)
        parent.choose_order(self.job,self.progress,group)
        self.job.transfer_limits=dict(trustImport=True,upload=1)
        parent.choose_order(self.job,self.progress,group)
        self.job.transfer_limits=dict(trustImport=True,upload=3)
        self.job.state["sync"]="history"
        parent.choose_order(self.job,self.progress,group)
        self.assertNotIn("orderProbes",cursor)

    def test_only_three_confirmed_number_sets_enable_more_groups(self):
        cursor=self.progress["sync"]
        self.job.transfer_limits=dict(trustImport=True,upload=3)
        def reserve():
            group=dict(ids=list(range(64)),child=str(uuid4()))
            parent.choose_order(self.job,self.progress,group)
            return group
        probes=[reserve() for _ in range(3)]
        self.assertTrue(all(g["highestFirst"] for g in probes))
        self.assertNotIn("highestFirst",reserve())
        def closed(group,*,changed=0,outcome="created",notice="warning+none",**fields):
            work=dict(group,renumbered=changed)
            work["import"]=dict(phase="verified",importid=str(uuid4()),trustImport=True,**fields)
            rows={i:dict(outcome=outcome,contentverified="metadata") for i in group["ids"]}
            return dict(local=dict(package=work,outcomes=rows),step="done",key=group["child"],
                        serviceClock=dict(JobEnd="ok",issue=True,notices={notice:1}))
        for g in probes[:2]:
            parent.observe_order(cursor,closed(g))
        self.assertNotIn("highestFirst",reserve())
        from copy import deepcopy
        for args in (dict(changed=1),dict(changed=None),dict(partial=True),dict(outcome="conflicted"),dict(notice="error")):
            snapshot=deepcopy(cursor)
            parent.observe_order(cursor,closed(probes[2],**args))
            self.assertNotIn("highestFirst",reserve())
            cursor.clear()
            cursor.update(snapshot)
        parent.observe_order(cursor,closed(probes[2]))
        admitted=reserve()
        self.assertTrue(admitted["highestFirst"])
        parent.observe_order(cursor,closed(admitted,error="ImportErrors"))
        self.assertNotIn("highestFirst",reserve())
        self.assertEqual(len(cursor["orderProbes"]),3)

    def test_duplicate_delivery_cannot_advance_twice(self):
        data=self.group()
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        observed=[]
        @contextmanager
        def clients(*,stage):
            observed.append(stage)
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(blob):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send") as send,patch.object(
                steps,"advance",return_value=("package",0)) as advance:
            for _ in range(2):
                worker.consume("download",(self.uid+"/"+key).encode())
            advance.assert_called_once()
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args_list[0].args[3],"package")
            self.assertEqual(send.call_args.args,(self.job.credential,self.uid))
            self.assertEqual(store.read(blob)["step"],"package")
            data.update(step="import",due=0)
            blob.upload_blob(store.encoded(data),overwrite=True)
            send.reset_mock()
            advance.return_value=("status",0)
            worker.consume("import",(self.uid+"/"+key).encode())
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args_list[0].args[3],"status")
            self.assertEqual(send.call_args.args,(self.job.credential,self.uid))
            send.reset_mock()
            worker.consume("status",(self.uid+"/"+key).encode())
            self.assertEqual(send.call_count,1)
            self.assertEqual(send.call_args.args[3],"status")
            self.assertEqual(observed,["download","download","import","status"])

    def test_sibling_throttle_interrupts_an_active_stage(self):
        with patch("pipeline_worker.time",return_value=100):
            pressure=worker.SharedPressure(self.job)
        with patch("pipeline_worker.time",return_value=104),patch.object(store,"deadline",return_value=220):
            from urllib.error import HTTPError
            with self.assertRaises(HTTPError):
                pressure.check()
            self.assertGreaterEqual(pressure.delay,116)

    def test_first_poll_matches_only_the_acknowledged_subset_and_protects_overlap(self):
        state=dict(trustImport=True,versionmode="current")
        rows=[dict(id=str(n),versions=[dict(bytes=1024)]) for n in range(182)]
        work={"ids":[r["id"] for r in rows],"import":state}
        local=dict(package=work,batch=dict(documents=rows),outcomes={k:{} for k in work["ids"]})
        self.assertEqual(steps.first_status_delay(self.job,{},local),68)
        for change in (dict(overlapProbe=True),dict(polls=1),dict(attempts=1)):
            self.assertEqual(steps.first_status_delay(self.job,change,local),15)
        with patch.dict(state,trustImport=False):
            self.assertEqual(steps.first_status_delay(self.job,{},local),15)
        with patch.dict(self.job.state,sync="history"):
            self.assertEqual(steps.first_status_delay(self.job,{},local),15)
        work["deferred"]={str(n):"IncompleteRevision" for n in range(4,182)}
        work["ids"]=work["ids"][:4]
        rows[-1]["versions"][0]["bytes"]=150_000_000
        self.assertEqual(steps.first_status_delay(self.job,{},steps.selected(local)),15)
        rows[0]["versions"][0]["bytes"]=90_000_000
        self.assertEqual(steps.first_status_delay(self.job,{},steps.selected(local)),22)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_later_mail_poll_is_assigned_only_on_admission_and_checked_again_after_submission(self):
        self.job.transfer_limits=dict(download=2,upload=6,trustImport=True)
        key=str(uuid4())
        state=dict(phase="preparing",versionmode="current",trustImport=True,sync="current")
        rows=[dict(path="mail/"+str(n)+".eml",id=str(n),versions=[dict(bytes=1024)]) for n in range(249)]
        work={"ids":[r["id"] for r in rows],"import":state}
        local=dict(package=work,batch=dict(documents=rows),outcomes={k:{"import":state} for k in work["ids"]})
        data=dict(step="prepared",key=key,local=local,due=0,protectNumbers=True)
        self.progress["sync"]["mailDurations"]={str(i):[9900,81000] for i in range(8)}
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        with patch("pipeline_buffer.time",return_value=10000),patch("staging_allocation.Admission.open",return_value=True):
            parent.buffer.release(self.job,[data],1,progress=self.progress)
        self.assertEqual(data["step"],"import")
        self.assertTrue(store.read(blob)["laterMailPoll"])
        self.assertEqual(store.read(blob)["mailPollDelay"],82)
        local=data["local"]
        self.assertEqual(steps.first_status_delay(self.job,data,local),68)
        local["package"]["import"].update(phase="submitted",importid="ok")
        self.assertEqual(steps.first_status_delay(self.job,data,local),82)
        legacy=dict(data)
        del legacy["mailPollDelay"]
        self.assertEqual(steps.first_status_delay(self.job,legacy,local),95)
        self.assertEqual(steps.first_status_delay(self.job,dict(data,mailPollDelay=3),local),95)
        for change,delay in ((dict(overlapProbe=True),15),(dict(polls=1),15),(dict(attempts=1),15),
                             (dict(laterMailPoll=False),68),(dict(protectNumbers=False),68),(dict(limited="quota"),68)):
            self.assertEqual(steps.first_status_delay(self.job,dict(data,**change),local),delay)
        local["batch"]["documents"][0]["versions"][0]["bytes"]=70_000_000
        self.assertEqual(steps.first_status_delay(self.job,data,local),68)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_fast_mail_poll_is_bound_to_the_actual_acknowledged_group(self):
        self.job.transfer_limits=dict(download=2,upload=6,trustImport=True)
        state=dict(phase="preparing",versionmode="current",trustImport=True,sync="current")
        key=str(uuid4())
        rows=[dict(path=f"{n}.eml",id=str(n),versions=[dict(bytes=1024)]) for n in range(249)]
        work={"ids":[r["id"] for r in rows],"import":state}
        local=dict(package=work,batch=dict(documents=rows),outcomes={k:{"import":state} for k in work["ids"]})
        data=dict(step="prepared",key=key,local=local,due=0,protectNumbers=True)
        self.progress["sync"]["mailDurations"]={str(i):[9900,69000] for i in range(8)}
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        with patch("pipeline_buffer.time",return_value=10000),patch("staging_allocation.Admission.open",return_value=True):
            parent.buffer.release(self.job,[data],1,progress=self.progress)
        self.assertEqual(store.read(blob)["mailPollDelay"],74)
        local=data["local"]
        self.assertEqual(steps.first_status_delay(self.job,data,local),68)
        local["package"]["import"].update(phase="submitted",importid="ok")
        self.assertEqual(steps.first_status_delay(self.job,data,local),74)
        for change,delay in ((dict(overlapProbe=True),15),(dict(attempts=1),15),(dict(polls=1),15),
                             (dict(limited="quota"),68),(dict(error="unknown"),68),(dict(protectNumbers=False),68)):
            self.assertEqual(steps.first_status_delay(self.job,dict(data,**change),local),delay)
        for row in local["batch"]["documents"][:50]:
            row["path"]="regular.pdf"
        self.assertEqual(steps.first_status_delay(self.job,data,local),68)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_mixed_mail_admission_only_changes_first_status_time(self):
        from import_clock import mail_group
        self.job.transfer_limits=dict(download=2,upload=6,trustImport=True)
        state=dict(phase="preparing",versionmode="current",trustImport=True,sync="current")
        for count,delay in ((179,68),(180,82),(191,82),(192,82)):
            key=str(uuid4())
            rows=[dict(path=str(n)+(".eml" if n<count else ".pdf"),id=str(n),versions=[dict(bytes=200)])
                  for n in range(240)]
            work={"ids":[r["id"] for r in rows],"import":state}
            local=dict(package=work,batch=dict(documents=rows),outcomes={k:{"import":state} for k in work["ids"]})
            data=dict(step="prepared",key=key,local=local,due=0,protectNumbers=True)
            self.progress["sync"]["mailDurations"]={str(i):[9900,81000] for i in range(8)}
            blob=store.record(self.blobs,self.uid,key)
            blob.upload_blob(store.encoded(data))
            with patch("pipeline_buffer.time",return_value=10000),patch("staging_allocation.Admission.open",return_value=True):
                parent.buffer.release(self.job,[data],1,progress=self.progress)
            local=data["local"]
            self.assertEqual(mail_group(local),count>=192)
            local["package"]["import"].update(phase="submitted",importid="ok")
            self.assertEqual(steps.first_status_delay(self.job,data,local),delay)
            self.assertEqual(steps.first_status_delay(self.job,dict(data,overlapProbe=True),local),15)
            self.assertEqual(steps.first_status_delay(self.job,dict(data,mailPollDelay=95),local),95 if count>=192 else 68)
            local["batch"]["documents"][0]["path"]="other.txt"
            if count==180:
                self.assertEqual(steps.first_status_delay(self.job,data,local),68)

    def test_medium_delay_requires_a_clean_acknowledged_additional_import(self):
        state=dict(trustImport=True,sync="current",versionmode="current",phase="submitted",importid="ok")
        for n,delay in ((63,15),(64,50),(120,50),(121,51),(148,60),(173,68),(179,68),(180,68)):
            rows=[dict(id=str(i),path=f"m/{i}.eml",versions=[dict(bytes=1024)]) for i in range(n)]
            work={"ids":[row["id"] for row in rows],"import":state}
            local=dict(package=work,batch=dict(documents=rows))
            data=dict(protectNumbers=True,admitted=2)
            self.assertEqual(steps.first_status_delay(self.job,data,local),delay)
            if n!=148:
                continue
            for record,change in ((data,dict(admitted=1)),(data,dict(admitted=None)),(data,dict(reservedPeer="peer")),
                    (data,dict(protectNumbers=False)),(data,dict(overlapProbe=True)),(data,dict(polls=1)),
                    (data,dict(attempts=1)),(data,dict(limited="quota")),(data,dict(error="failure")),
                    (state,dict(phase="dispatching")),(state,dict(importid=None)),(state,dict(partial=True)),
                    (state,dict(trustImport=False)),(state,dict(sync="changes")),(state,dict(versionmode="history")),
                    (work,dict(deferred={"x":"failed"})),(rows[0],dict(versions=[dict(bytes=250_000_000)]))):
                with self.subTest(change=change),patch.dict(record,change):
                    self.assertEqual(steps.first_status_delay(self.job,data,local),15)
            for row in rows[:30]:
                row["path"]="regular-file.pdf"
            self.assertEqual(steps.first_status_delay(self.job,data,local),60)

    def test_other_medium_imports_wait_without_qualifying_for_mail_optimizations(self):
        from import_clock import mail_group
        from library_package import CURRENT_BYTES
        data=dict(protectNumbers=True,admitted=3)
        state=dict(trustImport=True,sync="current",versionmode="current",phase="submitted",importid="ok")
        for n,delay in ((63,22),(64,50),(151,61),(179,68),(180,68)):
            rows=[dict(id=str(i),path=f"m/{i}.png",versions=[dict(bytes=1024)]) for i in range(n)]
            large=CURRENT_BYTES-1024*(n-1)
            rows[0]["versions"][0]["bytes"]=large
            work={"ids":[row["id"] for row in rows],"import":state}
            local=dict(package=work,batch=dict(documents=rows))
            self.assertEqual(steps.first_status_delay(self.job,data,local),delay)
            self.assertFalse(mail_group(local,minimum=64,timing_only=True))
            if n==151:
                for change in (dict(id="different"),dict(versions=[]),dict(omission=True),
                               dict(versions=[dict(bytes=1),dict(bytes=2)]),
                               *(dict(versions=[dict(bytes=v)]) for v in (large+1,True,-1,None,"3"))):
                    with self.subTest(change=change),patch.dict(rows[0],change):
                        self.assertEqual(steps.first_status_delay(self.job,data,local),15)

    def test_large_import_waits_in_queue_without_changing_later_status_intervals(self):
        self.rows[:]=self.rows[:1]
        self.rows[0]["versions"][0]["bytes"]=230_000_000
        self.job.transfer_limits=dict(download=3,upload=6,trustImport=True)
        data=self.group()
        data["step"]="import"
        def submit(save):
            save("dispatching")
            save("submitted",importid=str(uuid4()))
        with patch.object(Package,"submit",side_effect=submit) as post,patch("time.sleep") as sleep:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",22))
            self.assertEqual(data["firstStatusDelay"],22)
            data["step"]="status"
            with patch.object(Package,"request",return_value=dict(Logs=[],NextToken="5")):
                self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            post.assert_called_once()
            sleep.assert_not_called()

    def test_large_singleton_first_poll_is_bounded_and_excludes_recovery(self):
        state=dict(trustImport=True,versionmode="current",phase="submitted",importid=str(uuid4()))
        work={"ids":["file"],"import":state}
        row=dict(id="file",versions=[dict(bytes=0)])
        local=dict(package=work,batch=dict(documents=[row]))
        for size,delay in [(499_999_999,22),(500_000_000,35),(500_000_001,36),
                           (999_999_999,60),(1_000_000_000,73),(1_536_000_000,106),
                           (2_720_000_000,180),(4_000_000_000,180)]:
            row["versions"][0]["bytes"]=size
            self.assertEqual(steps.first_status_delay(self.job,{},local),delay)
        for change in (dict(phase="dispatching"),dict(importid=None),dict(partial=True),dict(error="unknown")):
            with patch.dict(state,change):
                self.assertEqual(steps.first_status_delay(self.job,{},local),22)
        for change in (dict(overlapProbe=True),dict(polls=1),dict(attempts=1)):
            self.assertEqual(steps.first_status_delay(self.job,change,local),15)
        with patch.dict(state,trustImport=False):
            self.assertEqual(steps.first_status_delay(self.job,{},local),15)
        work["ids"].append("another")
        local["batch"]["documents"].append(dict(row,id="another"))
        self.assertEqual(steps.first_status_delay(self.job,{},local),22)

    def test_large_singleton_keeps_the_delay_on_reentry_and_never_redispatches(self):
        self.rows[:]=self.rows[:1]
        self.rows[0]["versions"][0]["bytes"]=1_200_000_000
        self.job.transfer_limits=dict(download=4,upload=9,trustImport=True)
        data=self.group()
        data["step"]="import"
        def submit(save):
            save("dispatching")
            save("submitted",importid=str(uuid4()))
        with patch.object(Package,"submit",side_effect=submit) as post,patch("time.sleep") as sleep:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",85))
            self.assertEqual(data["firstStatusDelay"],85)
            data["attempts"]=1
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",85))
            data["step"]="status"
            with patch.object(Package,"request",return_value=dict(Logs=[],NextToken="5")):
                self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            post.assert_called_once()
            sleep.assert_not_called()

    def test_durable_single_file_queue_and_no_sleep(self):
        self.rows[:]=self.rows[:1]
        data=self.group()
        self.assertEqual(len(data["local"]["outcomes"]),1)
        data["step"]="import"
        uid=str(uuid4())
        def submit(save):
            save("dispatching")
            save("submitted",importid=uid)
        with patch.object(Package,"submit",side_effect=submit) as post,patch("time.sleep") as sleep:
            with patch.object(steps,"time",return_value=125):
                self.assertEqual(steps.advance(self.job,data,Mock()),("status",15))
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",15))
            self.assertEqual(data["submittedAt"],125)
            self.assertEqual(data["uploadStartedAt"],125)
            self.assertEqual(data["local"]["package"]["import"]["importid"],uid)
            post.assert_called_once()
            sleep.assert_not_called()
        data["step"]="status"
        with patch.object(steps,"time",return_value=145),patch.object(Package,"request",
                return_value=dict(Logs=[dict(Event="JobEnd",TotalErrors=0)])):
            self.assertEqual(steps.advance(self.job,data,Mock()),("readback",0))
        self.assertEqual(data["terminalObservedAt"],145)

    def test_prepare_reads_saved_inventory_once_and_scopes_author_map_to_delivery(self):
        self.rows[:]=self.rows[:3]
        self.job.state.update(submitter=str(uuid4()),upn="test@example.invalid")
        self.job.settings=Mock(return_value={})
        data=self.group()
        data["step"]="package"
        local=data["local"]
        login="i:0#.f|membership|test@example.invalid"
        for key,result in local["outcomes"].items():
            trial=Trial(result["import"],self.blobs,self.job.credential)
            trial.report("inventory.json",dict(siteId="srcsite",driveId="src",itemId=key,
                         revisions=[dict(label="1.0",authorId="author")]))
        author_map=self.blobs.get_blob_client("jobs","author-map.json")
        inventory=self.blobs.get_blob_client("jobs",trial.job+"/inventory.json")
        with patch.dict("os.environ",SOURCE_TENANT_ID=str(uuid4())),patch.object(
                Trial,"request",side_effect=[dict(LoginName=login,Id=1),dict(UserId=dict(NameId="0"*16))]) as request,patch.object(
                author_map,"download_blob",wraps=author_map.download_blob) as read,patch.object(
                inventory,"download_blob",wraps=inventory.download_blob) as fetch,patch.object(inventory,"upload_blob") as write:
            self.assertEqual(steps.advance(self.job,data,Mock()),("prepared",0))
            read.assert_called_once()
            fetch.assert_called_once()
            write.assert_not_called()
            self.assertEqual(request.call_count,2)
            self.assertEqual(trial.saved("resolutions.json")["1.0"]["substitution"],"unmapped")
            self.assertIn("prepare",local["sync"]["timing"])
        inventory.upload_blob(b'{"siteId":"foreign","driveId":"src","itemId":"x"}',overwrite=True)
        with self.assertRaisesRegex(TrialError,"PackageIdentityMismatch"):
            trial.prepare_source(None,"api",{},Mock(),saved_maps={})

    def test_early_advisory_only_defers_new_downloads_once_per_window(self):
        pressure=worker.SharedPressure(self.job)
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"18"}
        with patch.object(worker,"time",return_value=100) as now,patch.object(store,"time",side_effect=now):
            pressure.observe(200,headers,"destination-info")
            self.assertEqual(store.download_pause(self.job),0)
            pressure.observe(200,headers,"source-info")
            now.return_value=130
            pressure.observe(200,headers,"source-content")
            self.assertEqual(store.download_pause(self.job),160)
            now.return_value=165
            pressure.observe(200,{},"source-info")
            self.assertEqual(store.download_pause(self.job),160)
            pressure.observe(200,headers,"source-info")
            self.assertEqual(store.download_pause(self.job),225)
            self.assertEqual(store.deadline(self.job),0)

    def test_publication_advisory_stops_at_checkpoint_and_leaves_import_polling_available(self):
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"18","RateLimit-Reset":"22"}
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        self.job.guard.pressure=pressure
        self.rows[:]=self.rows[:3]
        self.progress["outcomes"]={r["id"]:{} for r in self.rows}
        calls=[]
        def move(row,progress):
            calls.append(row["id"])
            if len(calls)==1:
                pressure.observe(200,headers,"destination-write")
            progress["outcomes"][row["id"]]["outcome"]="created"
        self.job.process_document=move
        self.job.checkpoint=Mock()
        with patch.object(worker,"time",return_value=100) as now,patch.object(store,"time",side_effect=now),patch.object(
                steps,"time",side_effect=now):
            self.assertEqual(steps.publish(self.job,self.progress),23)
            self.assertEqual(calls,["0"])
            self.job.checkpoint.assert_called_once()
            self.assertTrue(worker.publication_warning("verify",pressure))
            self.assertFalse(worker.publication_warning("status",pressure))
            self.assertEqual(store.deadline(self.job),0)
            self.assertEqual(store.download_pause(self.job),0)
            sibling=worker.SharedPressure(self.job)
            sibling.publishing=True
            now.return_value=103
            sibling.check()
            self.assertEqual(sibling.publish_until,123)
            sibling.observe(404,headers,"destination-info")
            self.assertEqual(store.deadline(self.job,"publication-pressure"),123)
            sibling.observe(200,headers,"source-info")
            self.assertEqual(store.download_pause(self.job),126)
            self.assertTrue(worker.publication_warning("verify",sibling))
            sibling.observe(503,{"Retry-After":"120"},"destination-write")
            self.assertFalse(worker.publication_warning("verify",sibling))
            now.return_value=124
            self.assertEqual(steps.publish(self.job,self.progress),0)
            self.assertEqual(calls,["0","1","2"])

    def test_queued_advisory_defers_only_verify_then_resumes_with_one_lane(self):
        data=self.group()
        data.update(step="verify")
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(blob):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def advance(job,current,save):
            self.assertEqual(job.state["parallel"],"1")
            with patch("copy_timing.perf_counter_ns",side_effect=[1000,1300,1450,1660]):
                job.checkpoint(current["local"])
                job.checkpoint(current["local"])
            job.guard.pressure.observe(200,{"RateLimit-Limit":"10","RateLimit-Remaining":"1"},"destination-info")
            return "verify",60
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send"),patch.object(
                steps,"advance",side_effect=advance) as stage,patch.object(worker,"time",return_value=100) as now,patch.object(
                store,"time",side_effect=now):
            store.throttle(self.job,21,"publication-pressure")
            worker.consume("verify",(self.uid+"/"+key).encode())
            stage.assert_not_called()
            self.assertEqual(store.read(blob)["due"],121)
            now.return_value=122
            worker.consume("verify",(self.uid+"/"+key).encode())
            self.assertEqual(store.read(blob)["publicationPauses"],1)
            self.assertEqual(store.read(blob)["publicationSaves"],2)
            self.assertEqual(store.read(blob)["local"]["sync"]["timing"]["verifycheckpoint"],510)
            self.assertNotIn("limited",store.read(blob))
            self.assertEqual(store.deadline(self.job),0)
            self.assertEqual(store.deadline(self.job,"publication-pressure"),182)

    def test_clean_publication_rechecks_short_source_pause_only_at_its_deadline(self):
        data=self.group()
        data.update(step="verify",verifyadmitted=1)
        local=data["local"]
        work=local["package"]
        work["import"]=dict(phase="verified",importid=str(uuid4()),trustImport=True)
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        with patch.object(worker,"time",return_value=1000) as now,patch.object(steps,"time",side_effect=now),patch.object(
                store,"time",side_effect=now):
            store.throttle(self.job,21,"download-pressure")
            worker.set_parallel(self.job,data,pressure,0,0)
            self.assertEqual(self.job.state["parallel"],"1")
            self.assertEqual(self.job.resume_publication_at,1021)
            with patch.object(store,"deadline") as deadline:
                steps.recover_publication(self.job,local,pressure)
                deadline.assert_not_called()
            now.return_value=1021
            store.throttle(self.job,12,"download-pressure")
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.state["parallel"],"1")
            self.assertEqual(self.job.resume_publication_at,1033)
            now.return_value=1033
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.state["parallel"],"2")
            self.assertNotIn("resume_publication_at",vars(self.job))
            self.assertTrue(work["resumedPublication"])
            with patch.object(store,"deadline") as deadline:
                steps.recover_publication(self.job,local,pressure)
                deadline.assert_not_called()

    def test_publication_does_not_accelerate_through_destination_or_shared_backoff(self):
        data=self.group()
        data.update(step="verify",verifyadmitted=1)
        local=data["local"]
        work=local["package"]
        work["import"]=dict(phase="verified",importid=str(uuid4()),trustImport=True)
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        with patch.object(worker,"time",return_value=1000),patch.object(steps,"time",return_value=1000):
            worker.set_parallel(self.job,data,pressure,702,702)
            self.assertEqual(self.job.state["parallel"],"1")
            self.assertNotIn("resume_publication_at",vars(self.job))
            for hard,publish,change in ((750,0,{}),(0,1060,{}),(0,950,{}),(0,0,{"partial":True}),
                                        (0,0,{"trustImport":False}),(0,0,{"phase":"dispatching"})):
                self.job.resume_publication_at=998
                with patch.object(store,"deadline",side_effect=[hard,publish]),patch.dict(work["import"],change):
                    steps.recover_publication(self.job,local,pressure)
                self.assertEqual(self.job.state["parallel"],"1")
                self.assertNotIn("resume_publication_at",vars(self.job))
                self.assertNotIn("resumedPublication",work)

    def test_long_target_recovery_waits_for_full_quiet_minute_and_all_peers(self):
        data=self.group()
        data.update(step="verify",verifyadmitted=1)
        local=data["local"]
        work=local["package"]
        work["import"]=dict(phase="verified",importid=str(uuid4()),trustImport=True)
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        with patch.object(worker,"time",return_value=1000) as now,patch.object(steps,"time",side_effect=now),patch.object(
                store,"time",side_effect=now):
            worker.set_parallel(self.job,data,pressure,0,963)
            self.assertEqual(self.job.state["parallel"],"1")
            self.assertEqual(self.job.resume_publication_at,1023)
            with patch.object(store,"deadline") as deadline:
                steps.recover_publication(self.job,local,pressure)
                deadline.assert_not_called()
            pressure.publish_until=963  # An earlier deadline is retained in the lease.
            store.throttle(self.job,35,"publication-pressure")
            now.return_value=1023
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.resume_publication_at,1095)
            now.return_value=1095
            store.throttle(self.job,8,"download-pressure")
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.resume_publication_at,1103)
            self.assertEqual(self.job.state["parallel"],"1")
            now.return_value=1103
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.state["parallel"],"2")
            self.assertTrue(work["resumedTarget"])
            self.assertNotIn("resume_publication_at",vars(self.job))

    def test_clean_current_verification_reuses_private_records_only_within_one_delivery(self):
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",versions=[dict(bytes=3)])
                      for n in range(249)]
        data=self.group()
        data.update(step="verify")
        key=data["key"]
        local=data["local"]
        state=dict(local["outcomes"]["0"]["import"],job=key,phase="imported",importid=str(uuid4()))
        local["package"]["import"]=state
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        guard=Mock()
        probes=[]
        for result in local["outcomes"].values():
            trial=Trial(result["import"],self.blobs,self.job.credential)
            for name,value in (("intent.json",dict(driveId="dst",folderId="f",name="doc",target=dict(fileId=trial.job))),
                               ("inventory.json",dict(revisions=[dict(bytes=3)]))):
                trial.report(name,value)
                record=self.blobs.get_blob_client("jobs",trial.job+"/"+name)
                record.download_blob=Mock(wraps=record.download_blob)
                probes.append(record.download_blob)
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(blob):
            yield guard,Mock()
        def advance(job,current,save):
            package=Package(state,job,current["local"])
            package.prepared_package=True
            package.lanes=3
            job.checkpoint=Mock()
            for child in package.members:
                child.request=Mock(return_value=dict(id=child.job,eTag="v",size=3,
                                                     sharepointIds=dict(listItemUniqueId=child.job)))
            with patch("staging_index.attach"),patch("library_package.monotonic",return_value=0):
                package.read_back(Mock())
            self.assertEqual(job.checkpoint.call_count,11)
            for result in current["local"]["outcomes"].values():
                child=Trial(result["import"],job.blobs,job.credential)
                child.guard=job.guard
                self.assertEqual(child.state["phase"],"verified")
                self.assertEqual(child.saved("intent.json")["target"]["fileId"],child.job)
                child.saved("inventory.json")["revisions"].clear()
                self.assertEqual(child.saved("inventory.json")["revisions"],[dict(bytes=3)])
            self.assertEqual(sum(p.call_count for p in probes),498)
            self.assertNotIn("publication_evidence",json.dumps(current))
            return "done",0
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(
                store,"send"),patch.object(steps,"advance",side_effect=advance) as stage:
            worker.consume("verify",(self.uid+"/"+key).encode())
            stage.assert_called_once()
            self.assertEqual(stage.call_args.args[1]["step"],"done")
        self.assertNotIn("publication_evidence",vars(guard))
        trial.guard=guard
        trial.saved("inventory.json")
        self.assertEqual(sum(p.call_count for p in probes),499)

    def test_metadata_checkpoints_flush_slow_and_interrupted_reads(self):
        data=self.group()
        local=data["local"]
        state=dict(local["outcomes"]["0"]["import"],job=data["key"],phase="imported",
                   importid=str(uuid4()),trustImport=True)
        local["package"]["import"]=state
        package=Package(state,self.job,local)
        package.prepared_package=True
        package.lanes=1
        self.job.checkpoint=Mock()
        for child in package.members:
            child.read_back=Mock(side_effect=lambda record,recovering:record("verified"))
        package.members[3].read_back.side_effect=TrialError("HTTP429")
        with patch("staging_index.attach"),patch("library_package.monotonic",side_effect=[0,5,11,11,12,13]),self.assertRaisesRegex(
                TrialError,"HTTP429"):
            package.read_back(self.save)
        self.assertEqual(self.job.checkpoint.call_count,2)
        self.save.assert_not_called()
        package.members[4].read_back.assert_not_called()
        self.assertEqual(sum(o["import"]["phase"]=="verified" for o in local["outcomes"].values()),3)

    def test_existing_import_polls_once_and_returns_to_timer(self):
        import library_document
        self.job.checkpoint=Mock()
        original=dict(job=str(uuid4()),phase="submitted",importid=str(uuid4()))
        instance=Mock()
        with patch("time.sleep") as wait:
            library_document.advance(self.job,self.progress,{},original,lambda _:instance)
            wait.assert_not_called()
            instance.verify.assert_called_once()
            instance.submit.assert_not_called()

    def test_adopted_import_only_sends_status_even_after_missing_send(self):
        data=self.group()
        self.progress.update(data["local"])
        self.progress["sync"]=start(self.job)
        self.progress["batch"].update(folders=[],removed=[])
        del self.progress["pipeline"]
        work=self.progress["package"]
        uid=str(uuid4())
        work["import"]=dict(self.progress["outcomes"]["0"]["import"],phase="submitted",
                            job=work["child"],importid=uid,cursor="15")
        with patch("trial_import.Trial.saved",return_value=dict(itemNumber=100)):
            parent.adopt(self.job,self.progress)
        self.assertNotIn("package",self.progress)
        with patch.object(store,"send") as send:
            parent.reconcile(self.job,self.job.progress(),self.save)
            send.assert_called_once_with(self.job.credential,self.uid,work["child"],"status")
        saved=store.read(store.record(self.blobs,self.uid,work["child"]))
        self.assertEqual(saved["local"]["package"]["import"]["importid"],uid)
        self.assertEqual(saved["local"]["package"]["import"]["cursor"],"15")
        self.assertEqual(store.reserve(self.job,45,2),130)

    def test_wait_diagnostics_include_counts_without_names_or_urls(self):
        package=Mock(site="https://target.sharepoint.com/sites/test",state=dict(importid=str(uuid4()),destdrive="dst"))
        package.members=[]
        package.saved.return_value={"id":"folder"}
        package.request.side_effect=[{"Logs":[dict(Event="JobWarning",JobId=package.state["importid"],
                                                  Message="user confidential@private.invalid https://example.com") ]},
                                     {"value":[]}]
        self.assertEqual(steps.diagnose_wait(package),"JobWarning+present0of0+user")
        for call in package.request.call_args_list:
            self.assertEqual(len(call.args),2)

    def test_wait_observation_counts_only_complete_matching_pages_and_events(self):
        from uuid import UUID,uuid5
        job_id=str(uuid4())
        package=Mock(site=self.job.state["site"],state=dict(importid=job_id,destdrive="dst"))
        package.saved.return_value={"id":"folder"}
        package.members=[Mock(job=str(uuid4()),state=dict(file="x")) for _ in range(249)]
        items=[dict(id=str(n),parentReference=dict(id="folder",driveId="dst"),
                    sharepointIds=dict(listItemUniqueId=str(uuid5(UUID(child.job),"x")).upper()))
               for n,child in enumerate(package.members)]
        root="https://graph.microsoft.com/v1.0/drives/dst/items/folder/children"
        link=root+"?$skipToken=next"
        event=dict(Logs=[dict(Event="JobProgress",JobId=job_id)])
        head={"value":items[:200],"@odata.nextLink":link}
        package.request.side_effect=[event,head,dict(value=items[200:])]
        self.assertEqual(steps.diagnose_wait(package),"JobProgress+present249of249")
        self.assertIn("$top=249",package.request.call_args_list[1].args[1])
        self.assertEqual(package.request.call_args.args[1],link)
        for value in (items[0],dict(items[200],parentReference={"driveId":"elsewhere","id":"folder"}),
                      dict(items[200],sharepointIds=dict(listItemUniqueId=str(uuid4()))),{}):
            package.request.side_effect=[event,head,dict(value=[value])]
            self.assertEqual(steps.diagnose_wait(package),"JobProgress+unknown")
        package.request.side_effect=[event,head,{"value":[],"@odata.nextLink":link}]
        self.assertEqual(steps.diagnose_wait(package),"JobProgress+unknown")
        package.request.reset_mock()
        package.request.side_effect=[event,{"value":items[:1],"@odata.nextLink":"https://other.invalid/private"}]
        self.assertEqual(steps.diagnose_wait(package),"JobProgress+unknown")
        self.assertEqual(package.request.call_count,2)
        for wrong in (None,str(uuid4())):
            package.request.side_effect=[dict(Logs=[dict(Event="JobProgress",JobId=wrong)])]
            self.assertEqual(steps.diagnose_wait(package),"unknown")
        package.request.side_effect=[dict(Logs=[dict(Event="JobPostponed",JobId=job_id)]),dict(value=[])]
        self.assertEqual(steps.diagnose_wait(package),"JobPostponed+present0of249")

    def test_long_wait_uses_one_poll_for_comparison_without_accepting_its_job_end(self):
        self.rows[:]=self.rows[:1]
        self.job.transfer_limits=dict(download=2,upload=10,trustImport=True)
        data=self.group()
        data.update(step="status",submittedAt=100,polls=14,diagnosis="JobQueued+present0of1")
        work=data["local"]["package"]
        uid=str(uuid4())
        state=work["import"]=dict(data["local"]["outcomes"]["0"]["import"],job=work["child"],
            phase="submitted",importid=uid,lastevent="JobQueued",cursor="18")
        replies=[dict(Logs=[dict(Event="JobEnd",JobId=uid,TotalErrors=0)],NextToken=22),
                 dict(value=[]),dict(Logs=[],NextToken=18)]
        with patch.object(Package,"request",side_effect=replies) as request,patch.object(
                Package,"saved",return_value=dict(id="folder")),patch.object(steps,"time",return_value=1000),patch.object(
                Package,"submit") as submit:
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            self.assertEqual(data["statusReview"],"JobEnd+present0of1")
            self.assertEqual(data["lastPollAt"],1000)
            self.assertEqual(state["cursor"],"18")
            self.assertEqual(state["phase"],"submitted")
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",60))
            self.assertEqual([x.args[0] for x in request.call_args_list],
                             ["migration-progress","import-members","migration-progress"])
            self.assertTrue(request.call_args_list[0].args[1].endswith("nextToken=0)"))
            self.assertTrue(request.call_args_list[2].args[1].endswith("nextToken=18)"))
            submit.assert_not_called()

    @patch.object(steps,"time",return_value=1000)
    def test_long_wait_comparison_excludes_early_faulted_and_uncertain_imports(self,clock):
        data=dict(submittedAt=100,polls=15,diagnosis="JobProgress+present2of5")
        state=dict(trustImport=True,versionmode="current",importid=str(uuid4()),cursor="8",lastevent="JobProgress")
        self.assertTrue(steps.review_due(self.job,data,state))
        for change in (dict(submittedAt=101),dict(polls=14),dict(diagnosis="unknown"),dict(diagnosis="unavailable"),
                       dict(statusReview="JobQueued"),dict(error="StageError"),dict(pollFault="HTTP500")):
            self.assertFalse(steps.review_due(self.job,dict(data,**change),state))
        for change in (dict(trustImport=False),dict(versionmode="all"),dict(importid=""),dict(cursor="0"),
                       dict(lastevent="JobError"),dict(partial=True),dict(error="ImportErrors")):
            self.assertFalse(steps.review_due(self.job,data,dict(state,**change)))

    def test_wait_diagnostics_propagate_progress_500_and_throttles(self):
        package=Mock(site=self.job.state["site"],state=dict(importid=str(uuid4()),destdrive="dst"))
        package.saved.return_value={"id":"folder"}
        for code in ("HTTP500","HTTP429","HTTP503"):
            package.request.side_effect=TrialError(code)
            with self.assertRaisesRegex(TrialError,code):
                steps.diagnose_wait(package)
        package.request.side_effect=[dict(Logs=[dict(Event="JobQueued",JobId=package.state["importid"])]),TrialError("HTTP500")]
        package.members=[]
        self.assertEqual(steps.diagnose_wait(package),"JobQueued+unavailable")

    def test_completed_slot_refills_without_advancing_or_reissuing_peer(self):
        self.group()
        self.rows.append(dict(id="extra",workid="0/extra",path="extra.txt",versions=[dict(bytes=3)],etag="t"))
        first,second=self.progress["pipeline"]
        with patch.object(store,"send") as send:
            parent.reconcile(self.job,self.progress,self.save)
            for group,status in [(first,"status"),(second,"done")]:
                blob=store.record(self.blobs,self.uid,group["child"])
                data=store.read(blob)
                data.update(step=status,due=10**11)
                if status=="done":
                    for result in data["local"]["outcomes"].values():
                        result.update(outcome="created",written=3)
                blob.upload_blob(store.encoded(data),overwrite=True)
            send.reset_mock()
            self.assertTrue(parent.reconcile(self.job,self.progress,self.save))
            self.assertEqual(self.progress["pipeline"][0],first)
            self.assertEqual(self.progress["pipeline"][1]["ids"],["extra"])
            self.assertEqual(send.call_count,1)
            self.assertEqual(send.call_args.args[-1],"download")
            self.assertEqual(self.progress["sync"]["page"],0)
            self.assertEqual(self.progress["sync"]["queuedpackages"],1)
            self.assertEqual(len(self.job.progress()["outcomes"]),30)

    def test_refill_separates_repeated_leaves_and_preserves_old_alias_assignments(self):
        from staging_names import assign
        from uuid import uuid5,UUID
        self.progress["pipeline"]=[]
        original=[]
        for i,row in enumerate(self.rows):
            row.update(path=f"{i}/"+("same.wav" if i%2 else "same.flow"),versions=[dict(bytes=1024)])
            original.append(row["path"])
            self.progress["folders"][str(i)]=dict(id=str(i))
        self.assertTrue(parent.refill(self.job,self.progress))
        group,=self.progress["pipeline"]
        self.assertEqual(len(group["ids"]),2)
        group["ids"]=[r["id"] for r in self.rows]  # Already assigned by the previous deployment.
        data=parent.initial(self.job,self.progress,group)
        self.assertTrue(worker.bound(self.job,data,group["child"]))
        local=data["local"]
        members=[Trial(local["outcomes"][k]["import"],self.blobs,self.job.credential) for k in group["ids"]]
        names=list(assign(members))
        self.assertEqual(len(set(n.casefold() for n in names)),60)
        self.assertEqual(names,list(assign(members)))
        self.assertEqual([r["path"] for r in local["batch"]["documents"]],original)
        for i,child in enumerate(members):
            leaf=original[i].split("/")[-1]
            self.assertEqual(child.state["file"],leaf)
            self.assertEqual(names[i],leaf if i<2 else "spmove-"+str(uuid5(UUID(child.job),leaf))+"."+leaf.split(".")[-1])

    def test_isolate_each_notebook_component_and_keep_the_ordinary_batch_full(self):
        from library_package import candidates
        self.rows[7:]=[]
        for row,suffix in zip(self.rows[1:5],(".ONE",".onetoc2",".OneTemp",".onepkg")):
            row["path"]+=suffix
        self.assertEqual(candidates(self.rows),self.rows[:1])
        self.assertEqual(candidates(self.rows[1:]),self.rows[1:2])
        self.job.transfer_limits=dict(download=3,upload=4,trustImport=True)
        first=self.group()
        with patch.object(parent.buffer,"extend") as extend:
            for _ in range(2):
                self.assertTrue(parent.refill(self.job,self.progress,look_ahead=True))
            self.assertFalse(parent.refill(self.job,self.progress,look_ahead=True))
            extend.assert_not_called()
        groups=self.progress["pipeline"]
        self.assertEqual([g["ids"] for g in groups],[["0","4","5","6"],["1"],["2"],["3"]])
        self.assertEqual(first["key"],groups[0]["child"])
        for group in groups:
            data=parent.initial(self.job,self.progress,group)
            self.assertTrue(worker.bound(self.job,data,data["key"]))
            self.assertTrue(all(o["import"]["trustImport"] for o in data["local"]["outcomes"].values()))

    def test_refill_balances_isolated_notebooks_with_regular_work(self):
        for row in self.rows[:3]:
            row["path"]+=".one"
        self.progress["pipeline"]=[]
        pending=[]
        for _ in range(4):
            self.assertTrue(parent.refill(self.job,self.progress,pending=pending))
            pending.append(parent.initial(self.job,self.progress,self.progress["pipeline"][-1]))
        groups=self.progress["pipeline"]
        self.assertEqual([len(g["ids"]) for g in groups],[1,30,27,1])
        self.assertEqual(groups[0]["ids"],["0"])
        self.assertEqual(groups[-1]["ids"],["1"])
        self.assertEqual({k for g in groups[1:3] for k in g["ids"]},{str(i) for i in range(3,60)})
        self.assertTrue(parent.refill(self.job,self.progress,pending=pending))
        self.assertEqual(self.progress["pipeline"][-1]["ids"],["2"])

    def test_refill_uses_normal_lookahead_budget_between_notebook_components(self):
        self.rows[2:]=[]
        for row in self.rows:
            row["path"]+=".onetoc2"
        self.progress["pipeline"]=[]
        self.assertTrue(parent.refill(self.job,self.progress))
        pending=[parent.initial(self.job,self.progress,self.progress["pipeline"][0])]
        with patch.object(parent.buffer,"extend",return_value=True) as extend:
            self.assertTrue(parent.refill(self.job,self.progress,pending=pending,look_ahead=True))
            extend.assert_called_once_with(self.job,self.progress,pending)
            self.assertEqual(len(self.progress["pipeline"]),1)
            self.assertTrue(parent.refill(self.job,self.progress,pending=pending,look_ahead=False))
            self.assertEqual(self.progress["pipeline"][-1]["ids"],["1"])

    def test_tilde_name_keeps_its_original_staging_leaf_to_preserve_time(self):
        from staging_names import assign
        members=[Mock(job=str(uuid4()),state=dict(file=name))
                 for name in ("abc~1.cab","ordinary.cab","book~1.one","leaf~2")]
        self.assertEqual(list(assign(members)),["abc~1.cab",
                         "ordinary.cab","book~1.one","leaf~2"])
        self.assertEqual(members[0].state["file"],"abc~1.cab")

    def test_refill_never_aliases_notebooks_or_identical_paths(self):
        from library_package import current_candidates
        from staging_names import assign,alias
        for leaf in ("a.one","a.onetoc2","a.ONETEMP","noextension"):
            rows=[dict(path=f"{i}/"+leaf,versions=[dict(bytes=10)]) for i in range(2)]
            self.assertEqual(current_candidates(rows),rows[:1])
        rows=[dict(path=path,versions=[dict(bytes=10)]) for path in ("a/name.wav","A/NAME.WAV")]
        self.assertEqual(current_candidates(rows),rows[:1])
        members=[Mock(job=str(uuid4()),state=dict(file="same.wav")) for _ in range(2)]
        members.append(Mock(job=str(uuid4()),state=dict(file=alias(members[1].job,"same.wav"))))
        with self.assertRaisesRegex(ValueError,"Duplicate package identity"):
            list(assign(members))

    def test_equal_basenames_are_separated_without_cutting_the_package_short(self):
        for index,row in enumerate(self.rows):
            row["path"]=str(index%2)+"/"+str(index//2)+".txt"
        self.progress["folders"]={key:dict(id=key) for key in ("0","1")}
        self.group()
        first,second=self.progress["pipeline"]
        self.assertEqual(first["ids"],[str(n) for n in range(0,60,2)])
        self.assertEqual(second["ids"],[str(n) for n in range(1,60,2)])

    def test_queue_sample_distinguishes_empty_from_failure_and_resets_after_gap(self):
        import pipeline_buffer as buffer
        from azure.core.exceptions import AzureError
        with patch.dict("os.environ",AzureWebJobsStorage__accountName="test"),patch.object(store,"QueueClient") as queue:
            props=queue.return_value.__enter__.return_value.get_queue_properties
            props.return_value.approximate_message_count=0
            self.job.state.update(downloaddepth="0",downloadsample="900",downloadempty="60")
            with patch.object(buffer,"time",return_value=1000):
                self.assertEqual(buffer.sample(self.job,[])["downloadempty"],"160")
            with patch.object(buffer,"time",return_value=2000):
                self.assertEqual(buffer.sample(self.job,[])["downloadempty"],"0")
            props.side_effect=AzureError("unavailable")
            self.assertEqual(buffer.sample(self.job,[])["downloaddepth"],"")

    def test_read_ahead_stops_on_repeated_identity_without_moving_cursor(self):
        import pipeline_buffer as buffer
        batch=self.progress["batch"]
        batch["next"]="next"
        original=self.progress["sync"]["link"]
        def resolve(job,cursor,progress):
            self.assertEqual(cursor["link"],"next")
            progress["batch"]=dict(documents=[],folders=[],removed=["0"],end="end")
        with patch("library_sync.resolve_page",resolve):
            self.assertFalse(buffer.extend(self.job,self.progress))
        self.assertEqual(batch["next"],"next")
        self.assertEqual(self.progress["sync"]["link"],original)
        self.assertNotIn("end",batch)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    @patch.object(store,"send")
    def test_buffer_keeps_two_import_lanes_and_releases_ready_once(self,send):
        self.group()
        parent.reconcile(self.job,self.progress,self.save)
        def change(group,step):
            blob=store.record(self.blobs,self.uid,group["child"])
            data=store.read(blob)
            data.update(step=step,due=0)
            if step=="done":
                for result in data["local"]["outcomes"].values():
                    result.update(outcome="created",written=3)
            blob.upload_blob(store.encoded(data),overwrite=True)
        for group in self.progress["pipeline"]:
            change(group,"status")
        self.progress["batch"]["next"]="next"
        more=[dict(self.rows[0],id=str(n),workid=f"0/{n}",path=f"file-{n}.txt",versions=[dict(bytes=3)]) for n in range(60,598)]
        def resolve(job,cursor,progress):
            progress["batch"]=dict(documents=more,folders=[],removed=[],end="end")
        with patch("library_sync.resolve_page",resolve):
            parent.reconcile(self.job,self.progress,self.save)
        first,second,third,fourth=self.progress["pipeline"]
        self.assertEqual(self.save.call_args.kwargs["downloadfiles"],"498")
        self.assertNotIn("end",self.progress["sync"])
        for group in (third,fourth):
            change(group,"prepared")
        parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(self.save.call_args.kwargs["downloadready"],"498")
        change(first,"done")
        send.reset_mock()
        parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(self.save.call_args.kwargs["downloadready"],"249")
        self.assertEqual(self.save.call_args.kwargs["downloadfiles"],"40")
        self.assertEqual(sum(call.args[-1]=="import" for call in send.call_args_list),1)
        self.assertEqual(self.progress["sync"]["page"],0)

    def test_import_window_grows_only_under_load_and_backs_off(self):
        import pipeline_buffer as buffer
        cursor=self.progress["sync"]
        done=dict(step="done",admitted=1,local=dict(outcomes={"1":dict(outcome="created")}))
        self.assertEqual(buffer.capacity(self.job,cursor,[done]*4),2)
        done.update(admitted=2)
        self.assertEqual(buffer.capacity(self.job,cursor,[done]*2),2)
        self.assertEqual(buffer.capacity(self.job,cursor,[done]),3)
        self.assertEqual(buffer.capacity(self.job,cursor,[dict(done,limited="HTTP429")]),1)
        self.assertEqual(buffer.occupied([dict(step="status"),dict(step="prepared"),dict(step="import"),
            dict(step="verify",local=dict(package={"import":{"phase":"dispatching"}}))]),3)

    def test_preparation_does_not_dispatch_without_admission(self):
        data=self.group()
        with patch.object(steps,"download",return_value=0),patch.object(steps,"prepare"),patch.object(Package,"submit") as submit:
            self.assertEqual(steps.advance(self.job,data,Mock()),("package",0))
            data["step"]="package"
            self.assertEqual(steps.advance(self.job,data,Mock()),("prepared",0))
            self.assertGreater(data["preparedAt"],0)
            submit.assert_not_called()

    @patch.object(store,"send")
    @patch("pipeline_parent.monotonic",return_value=10)
    def test_long_coordinator_recovers_ready_notification_only_after_release(self,clock,send):
        data=self.group()
        data["step"]="package"
        blob=store.record(self.blobs,self.uid,data["key"])
        def recheck(start=0,peers=()):
            parent.check_preparation(self.job,[data,*peers],1,start)
        with patch.object(store,"read") as read:
            recheck(start=9)
            recheck(peers=[dict(step="status")])
            with patch.dict(self.job.state,limited="quota"):
                recheck()
            read.assert_not_called()
        for change in (dict(step="package"),dict(limited="HTTP429"),dict(error="StageError"),dict(key="other")):
            blob.upload_blob(store.encoded(dict(dict(data,step="prepared"),**change)),overwrite=True)
            recheck()
            self.assertNotIn("pipeline_continue",vars(self.job))
        blob.upload_blob(store.encoded(dict(data,step="prepared",preparedAt=10)),overwrite=True)
        recheck()
        self.assertTrue(self.job.pipeline_continue and self.job.continue_ready)
        send.assert_not_called()
        self.assertEqual(store.read(blob)["step"],"prepared")
        with patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock()),patch("pipeline_buffer.time",return_value=15):
            parent.buffer.release(self.job,[store.read(blob)],1)
        self.assertEqual(store.read(blob)["admittedAt"],15)

    def test_read_ahead_ignores_only_unchanged_repeated_rows(self):
        import pipeline_buffer as buffer
        batch=self.progress["batch"]
        batch.update(next="next",stopahead=True)
        def resolve(job,cursor,progress):
            progress["batch"]=dict(documents=[self.rows[0].copy(),dict(self.rows[1],id="extra",path="new.txt")],
                                    folders=[],removed=[],next="following")
        with patch("library_sync.resolve_page",resolve):
            self.assertTrue(buffer.extend(self.job,self.progress))
            self.assertEqual(len(batch["documents"]),61)
            self.rows[0]["etag"]="changed"
            with patch("library_sync.resolve_page",side_effect=lambda j,c,p:p.update(batch=dict(
                    documents=[dict(self.rows[0],etag="another")],folders=[],removed=[],end="end"))):
                self.assertFalse(buffer.extend(self.job,self.progress))
        self.assertEqual(batch["next"],"following")

    @patch.object(store,"send")
    def test_coordinator_yields_for_statistics_before_further_lookups(self,send):
        del self.rows[20:]
        self.group()
        self.progress["batch"]["next"]="next"
        with patch("library_sync.resolve_page") as resolve:
            parent.reconcile(self.job,self.progress,self.save,deadline=0)
            resolve.assert_not_called()
        self.assertTrue(self.job.pipeline_continue)
        self.assertEqual(self.save.call_args.kwargs["downloadfiles"],"20")
        self.assertNotIn("refillblocked",self.progress)

    def test_control_recovery_keeps_exact_owner_etag_and_compacts_diagnostics(self):
        import json
        from azure.core.exceptions import ServiceResponseError
        from job_worker import control_properties,compact_metadata
        blobs,control=Mock(),Mock()
        control.container_name="spmove-job-"+self.uid
        control.get_container_properties.side_effect=ServiceResponseError("headers")
        other,item=Mock(),Mock()
        other.name=control.container_name+"-extra"
        item.name=control.container_name
        item.etag="version"
        blobs.list_containers.return_value=[other,item]
        self.assertIs(control_properties(blobs,control),item)
        state=dict(kind="library",sync="current",importactive="2",pipelinecheck="ok",pagefolders="5")
        compact_metadata(state)
        state["pagefolders"]="6"
        compact_metadata(state)
        self.assertEqual(json.loads(state["diagnostics"]),dict(pipelinecheck="ok",pagefolders="6"))
        self.assertEqual(state["importactive"],"2")
        self.assertNotIn("pipelinecheck",state)

    def test_sibling_pause_does_not_extend_throttle_or_count_as_remote_error(self):
        from urllib.error import HTTPError
        data=self.group()
        pressure=worker.SharedPressure(self.job)
        with patch.object(store,"deadline",return_value=220),patch("pipeline_worker.time",return_value=105):
            pressure.refresh=103
            with self.assertRaises(HTTPError) as raised:
                pressure.check()
            with patch.object(store,"throttle") as throttle:
                worker.retry(self.job,data,raised.exception,pressure)
                throttle.assert_not_called()
        self.assertEqual((data["error"],data["due"]),("SharedBackoff",220))
        self.assertNotIn("attempts",data)

    def test_remote_backoff_records_stage_and_honors_long_retry_after(self):
        from urllib.error import HTTPError
        data=self.group()
        data["step"]="verify"
        with patch.object(store,"throttle",return_value=400) as throttle:
            worker.retry(self.job,data,HTTPError("",429,"Too Many Requests",{"Retry-After":"300"},None),Pressure())
            throttle.assert_called_once_with(self.job,300)
        self.assertEqual(data["pressurestage"],"verify")
        self.assertEqual(data["limited"],"HTTP429")

    def test_sibling_pause_during_publication_survives_error_translation(self):
        from urllib.error import HTTPError
        data=self.group()
        data["step"]="verify"
        pressure=worker.SharedPressure(self.job)
        self.job.guard.pressure=pressure
        pressure.refresh=0
        self.job.document=Mock(side_effect=lambda *_: pressure.check())
        with patch.object(store,"deadline",return_value=220),patch("pipeline_worker.time",return_value=105):
            with self.assertRaises((HTTPError,TrialError)) as raised:
                self.job.process_document(self.rows[0],self.progress)
        with patch.object(store,"throttle") as throttle:
            worker.retry(self.job,data,raised.exception,pressure)
            throttle.assert_not_called()
        self.assertEqual((data["error"],data["due"]),("SharedBackoff",220))
        self.assertNotIn("attempts",data)
        # A concurrent real throttle still takes precedence.
        pressure.observe(429,{"Retry-After":"300"},"destination-write")
        with patch.object(store,"throttle",return_value=405) as throttle:
            worker.retry(self.job,data,raised.exception,pressure)
            throttle.assert_called_once_with(self.job,300)

    @patch.object(store,"send")
    def test_recover_from_old_pressure_and_refill_without_overwriting_existing(self,send):
        self.group()
        self.job.state["limited"]="HTTP429"
        self.progress["refillblocked"]=True
        with patch.object(store,"deadline",return_value=10**11):
            parent.reconcile(self.job,self.progress,self.save)
        for group in self.progress["pipeline"]:
            blob=store.record(self.blobs,self.uid,group["child"])
            data=store.read(blob)
            data.update(step="status",due=10**11)
            blob.upload_blob(store.encoded(data),overwrite=True)
        for i in range(60,78):
            self.rows.append(dict(self.rows[0],id=str(i),path=f"extra-{i}",workid=f"0/{i}"))
        self.job.optional_item.side_effect=lambda path: path!="extra-77"
        with patch.object(store,"deadline",return_value=1):
            parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(self.progress["pipeline"][-1]["ids"],["77"])
        self.assertEqual(self.save.call_args.kwargs["limited"],"")
        self.assertEqual(self.save.call_args.kwargs["importlimit"],"1")
        self.assertTrue(all(r["serial"] for r in self.rows[60:77]))

    def test_current_cleanup_batches_only_verified_member_payloads(self):
        from azure.core.exceptions import HttpResponseError
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        data=self.group()
        local=data["local"]
        work=local["package"]
        self.job.source=Mock()
        self.job.source.return_value.collection.return_value=[{"id":"src"}]
        def read(reader,site,drive,item,**kwargs):
            return dict(siteId=site,driveId=drive,itemId=item,revisions=[dict(label="1.0",bytes=3)])
        with patch.object(steps,"inventory",side_effect=read),patch.object(Trial,"stage_private"):
            self.assertEqual(steps.advance(self.job,data,Mock()),("package",0))
        self.assertTrue(work["singleRevisionBlobs"])
        state=work["import"]
        state.update(phase="verified",importid=str(uuid4()))
        children=[v["import"] for v in local["outcomes"].values()]
        for child in children:
            child.update(phase="verified",assurance="metadata")
        expected=sorted(c["job"]+"/"+c["job"]+"-revision-0.dat" for c in children)
        container=Mock()
        with patch.object(self.blobs,"get_container_client",return_value=container) as get:
            for record,change in ((work,dict(singleRevisionBlobs=False)),(state,dict(partial=True)),
                                  (state,dict(importid=None)),(state,dict(phase="imported")),
                                  (children[-1],dict(job=str(uuid4()))),(children[1],dict(versionmode="history")),
                                  (children[0],dict(phase="mismatch")),(children[0],dict(package="other"))):
                with patch.dict(record,change):
                    steps.cleanup_current(self.job,local)
            get.assert_not_called()
            success=[Mock(status_code=202) for _ in children]
            container.delete_blobs.side_effect=[HttpResponseError(),success[:-1],
                                                [Mock(status_code=403),*success[1:]],success]
            for _ in range(3):
                steps.cleanup_current(self.job,local)
                self.assertFalse(any(c.get("cleaned") for c in children))
            data.update(step="verify")
            with patch("job_worker.cleanup") as cleanup,patch.object(steps,"publish",return_value=0),patch("staging_index.publication_index"):
                # The stub simulates a publication that saved no outcomes.
                self.assertEqual(steps.advance(self.job,data,Mock()),("uncertain",0))
                cleanup.assert_called_once_with(self.job.blobs,work["child"])
            get.assert_called_with("content")
            container.delete_blobs.assert_called_with(*expected,delete_snapshots="include",raise_on_any_failure=False)
            self.assertEqual(work["batchedCleanup"],len(children))
            self.assertTrue(all(c["cleaned"]=="yes" for c in children))
            self.assertTrue(all(not v.get("outcome") for v in local["outcomes"].values()))

    def test_current_cleanup_never_includes_an_omitted_revision(self):
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        local=self.group()["local"]
        rows=local["batch"]["documents"]
        work=local["package"]
        omitted=work["ids"].pop(1)
        work.update(deferred={omitted:"IncompleteRevision"},singleRevisionBlobs=True,
                    **{"import":dict(phase="verified",trustImport=True,importid=str(uuid4()),
                                    parent=self.uid,job=work["child"])})
        original=local["outcomes"][omitted]
        original["import"]["phase"]="preparing"
        selected=steps.selected(local)
        expected=[]
        for result in selected["outcomes"].values():
            result["import"].update(phase="verified",assurance="metadata")
            key=result["child"]
            expected.append(key+"/"+key+"-revision-0.dat")
        container=Mock()
        container.delete_blobs.return_value=[Mock(status_code=202) for _ in expected]
        with patch.object(self.blobs,"get_container_client",return_value=container) as get:
            steps.cleanup_current(self.job,selected)
            for record,change in ((original,dict(child=local["outcomes"][work["ids"][0]]["child"])),
                                  (original["import"],dict(phase="submitted")),
                                  (rows[1],dict(workid=rows[0]["workid"])),
                                  (work,dict(deferred={omitted:"unknown"}))):
                with patch.dict(record,change):
                    steps.cleanup_current(self.job,selected,original=local)
            get.assert_not_called()
            steps.cleanup_current(self.job,selected,original=local)
            container.delete_blobs.assert_called_once_with(*sorted(expected),delete_snapshots="include",
                                                           raise_on_any_failure=False)
        self.assertNotIn("cleaned",original["import"])
        self.assertEqual(len(expected),work["batchedCleanup"])

    def test_queue_publication_waits_for_closed_package_and_preserves_last_cleanup(self):
        from threading import Barrier, get_ident
        data=self.group()
        local=data["local"]
        package=local["package"]
        rows=local["batch"]["documents"][:3]
        local["batch"]["documents"]=rows
        package["ids"]=[r["id"] for r in rows]
        for index,row in enumerate(rows):
            local["outcomes"][row["id"]]["import"].update(phase="verified",cleaned="yes",lastInPackage=index==2)
        package["import"]=dict(job=package["child"],parent=self.uid,phase="submitted",cleaned="yes")
        self.assertFalse(steps.publish_ready(self.job,local,rows))
        package["import"]["phase"]="verified"
        package["import"]["parent"]="foreign"
        self.assertFalse(steps.publish_ready(self.job,local,rows))
        package["import"]["parent"]=self.uid
        self.job.source=Mock(return_value=Mock())
        owner=get_ident()
        barrier=Barrier(2,timeout=4)
        self.job.checkpoint=Mock()
        def process(worker,row,progress):
            if row==rows[-1]:
                self.assertEqual(get_ident(),owner)
                self.assertTrue(all(progress["outcomes"][r["id"]].get("outcome") for r in rows[:2]))
            else:
                self.assertNotEqual(get_ident(),owner)
                self.assertTrue(all(progress["outcomes"][r["id"]].get("publishing") for r in rows[:2]))
                self.job.checkpoint.assert_called_once()
                barrier.wait()
            progress["outcomes"][row["id"]]["outcome"]="created"
        with patch.object(LibraryJob,"process_document",autospec=True,side_effect=process):
            steps.publish(self.job,local)
        self.assertTrue(all(local["outcomes"][r["id"]]["outcome"]=="created" for r in rows))

    def test_refill_packs_gaps_and_keeps_skipped_files_first_for_next_round(self):
        self.group()
        for index,size in enumerate((155,110,46,43,3,2,42),start=60):
            self.rows.append(dict(self.rows[0],id=str(index),path=f"extra-{index}",
                                  workid=f"0/{index}",versions=[dict(bytes=size*1_000_000)]))
        for expected in (["60","62","63","64","65"],["61","66"]):
            self.assertTrue(parent.refill(self.job,self.progress))
            group=self.progress["pipeline"][-1]
            self.assertEqual(group["ids"],expected)
            data=parent.initial(self.job,self.progress,group)
            self.assertTrue(worker.bound(self.job,data,group["child"]))
        self.assertFalse(parent.refill(self.job,self.progress))
        self.assertEqual(len(self.job.optional_item.call_args_list),67)
        self.assertEqual(self.progress["sync"]["page"],0)

    def test_fill_gaps_respects_member_limit_and_never_uses_duplicate_basename(self):
        from library_package import candidates,current_candidates
        rows=[dict(path=f"{i}/file-{i}.txt",versions=[dict(bytes=1)]) for i in range(300)]
        rows[1]["path"]="other/FILE-0.txt"
        rows[2]["versions"]=[dict(bytes=250_000_000)]
        chosen=current_candidates(rows)
        self.assertEqual(chosen,[rows[0]]+rows[3:251])
        self.assertEqual(candidates(rows,240),[rows[0]])

    def test_fill_chooses_near_limit_pair_and_respects_strict_byte_limit(self):
        from library_package import current_candidates,volume
        rows=[dict(path=str(i),versions=[dict(bytes=n)]) for i,n in enumerate(
            (155_000_000,95_000_000,80_000_000,50_000_000,44_999_999,20_000_000))]
        chosen=current_candidates(rows)
        self.assertEqual(chosen,[rows[0],rows[3],rows[4]])
        self.assertEqual(sum(map(volume,chosen)),249_999_999)
        self.assertEqual(current_candidates(rows,lambda r:r!=rows[3]),[rows[0],rows[2]])

    def test_underfilled_refill_reads_ahead_before_scheduling_and_drains_tail(self):
        self.group()
        self.rows.append(dict(self.rows[0],id="large",path="large",workid="0/large",versions=[dict(bytes=180_000_000)]))
        self.progress["batch"]["next"]="next"
        extra=dict(self.rows[0],id="fit",path="fit",workid="0/fit",versions=[dict(bytes=60_000_000)])
        def resolve(job,cursor,progress):
            progress["batch"]=dict(documents=[extra],folders=[],removed=[],end="end")
        with patch("library_sync.resolve_page",resolve):
            self.job.optional_item.reset_mock()
            self.assertTrue(parent.refill(self.job,self.progress,look_ahead=True))
            self.job.optional_item.assert_not_called()
        self.assertEqual(len(self.job.progress()["pipeline"]),2)
        self.assertTrue(parent.refill(self.job,self.progress,look_ahead=True))
        self.assertEqual(self.progress["pipeline"][-1]["ids"],["large","fit"])
        self.assertNotIn("end",self.progress["sync"])

    @patch.object(store,"send")
    def test_empty_backlog_combines_two_delta_pages_before_checking_destination(self,send):
        self.group()
        parent.reconcile(self.job,self.progress,self.save)
        for group in self.progress["pipeline"]:
            blob=store.record(self.blobs,self.uid,group["child"])
            data=store.read(blob)
            data.update(step="status",due=10**11)
            blob.upload_blob(store.encoded(data),overwrite=True)
        self.job.transfer_limits=dict(download=1,upload=2)
        self.progress["batch"]["next"]="first"
        def resolve(job,cursor,progress):
            page=cursor["link"]
            documents=[dict(id=f"{page}-{n}",workid=f"0/{page}-{n}",etag="tag",
                            path=f"{page}-{n}.txt",versions=[dict(bytes=1024)]) for n in range(200)]
            progress["batch"]=dict(documents=documents,folders=[],removed=[],next=page+"x")
        self.job.optional_item.reset_mock()
        self.job.optional_item.side_effect=lambda path: {"id":"existing"} if path=="first-1.txt" else None
        with patch("library_sync.resolve_page",side_effect=resolve) as pages:
            parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(pages.call_count,2)
        group=self.progress["pipeline"][-1]
        self.assertEqual(len(group["ids"]),249)
        self.assertNotIn("first-1",group["ids"])
        self.assertIn("firstx-0",group["ids"])
        self.assertEqual(self.job.optional_item.call_count,250)
        self.assertEqual(self.progress["batch"]["next"],"firstxx")
        self.assertEqual(self.progress["sync"]["page"],0)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_import_lane_remains_live_during_verification_backlog(self):
        import pipeline_buffer as buffer
        def add(stage,phase):
            key=str(uuid4())
            data=dict(step=stage,key=key,local={"package":{"import":{"phase":phase}}},due=0)
            store.record(self.blobs,self.uid,key).upload_blob(store.encoded(data))
            return data
        prepared=add("prepared","preparing")
        pending=[prepared,add("verify","imported"),add("verify","imported")]
        buffer.release(self.job,pending,1)
        self.assertEqual(prepared["step"],"import")
        pending.remove(prepared)
        pending.extend([add("prepared","preparing"),add("readback","imported"),add("readback","imported")])
        buffer.release(self.job,pending,1)
        self.assertEqual([d["step"] for d in pending],["verify","verify","import","readback","readback"])
        pending.pop(0)
        buffer.release(self.job,pending,1)
        self.assertEqual([d["step"] for d in pending],["verify","import","verify","readback"])
        self.assertTrue(all(store.read(store.record(self.blobs,self.uid,d["key"]))==d for d in pending))

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    @patch("pipeline_buffer.time",return_value=1000)
    def test_saturated_verifiers_can_reuse_a_single_vacant_third_lane(self,clock):
        import pipeline_buffer as buffer
        self.job.transfer_limits=dict(upload=6,download=4,trustImport=True)
        def add(stage,order):
            ids=list(map(str,range(64)))
            state=dict(phase="verified" if stage=="verify" else "imported",
                       importid=str(uuid4()),trustImport=True,versionmode="current")
            work=dict(ids=ids,**{"import":state})
            local=dict(package=work,outcomes={k:{} for k in ids})
            data=dict(step=stage,key=str(uuid4()),local=local,submittedAt=900,terminalObservedAt=950+order,
                      serviceClock=dict(JobEnd=940,issue=True,notices={"warning+none":1}),due=0)
            if stage=="verify":
                data["verifyadmitted"]=3
            store.record(self.blobs,self.uid,data["key"]).upload_blob(store.encoded(data))
            return data
        a,b=add("verify",0),add("verify",1)
        c,d,e=add("readback",2),add("readback",3),add("readback",4)
        pending=[a,b,e,d,c]
        a["verifyadmitted"]=1
        self.assertFalse(buffer.spare_publication_lane(self.job,pending,c,1000))
        a["verifyadmitted"]=3
        b["pressurecounts"]={"verify-destination-info-low":1}
        self.assertFalse(buffer.spare_publication_lane(self.job,pending,c,1000))
        del b["pressurecounts"]
        c["serviceClock"]["ambiguous"]=True
        self.assertFalse(buffer.spare_publication_lane(self.job,pending,c,1000))
        del c["serviceClock"]["ambiguous"]
        c["local"]["package"]["import"]["partial"]=True
        self.assertFalse(buffer.spare_publication_lane(self.job,pending,c,1000))
        del c["local"]["package"]["import"]["partial"]
        self.job.download_paused=True
        self.assertFalse(buffer.spare_publication_lane(self.job,pending,c,1000))
        self.job.download_paused=False
        buffer.release(self.job,pending,5,3)
        self.assertEqual((c["step"],c["verifyadmitted"],c["thirdLane"]),("verify",3,True))
        self.assertTrue(store.read(store.record(self.blobs,self.uid,c["key"]))["thirdLane"])
        pending.remove(a)
        buffer.release(self.job,pending,5,3)
        self.assertEqual(d["step"],"verify")
        self.assertNotIn("thirdLane",d)
        self.assertEqual(e["step"],"readback")
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        with patch.object(worker,"time",return_value=1000),patch.object(store,"download_pause",return_value=0):
            for package,expected in [(b,"2"),(c,"3"),(d,"2")]:
                worker.set_parallel(self.job,package,pressure,0,0)
                self.assertEqual(self.job.state["parallel"],expected)
            worker.set_parallel(self.job,c,pressure,0,980)
            self.assertEqual(self.job.state["parallel"],"1")
            worker.set_parallel(self.job,c,pressure,990,990)
            self.assertEqual(self.job.state["parallel"],"1")
            with patch.object(store,"download_pause",return_value=1005):
                worker.set_parallel(self.job,c,pressure,0,0)
                self.assertEqual(self.job.state["parallel"],"1")

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_unacknowledged_readback_retains_import_slot_and_original_delay(self):
        import pipeline_buffer as buffer
        data=self.group()
        data["local"]["package"]["import"]={"phase":"dispatching"}
        data.update(step="readback",due=10**11)
        store.record(self.blobs,self.uid,data["key"]).upload_blob(store.encoded(data))
        pending=[dict(step="prepared"),data]
        self.assertEqual(buffer.occupied(pending),1)
        buffer.release(self.job,pending,1)
        self.assertEqual(data["step"],"verify")
        self.assertEqual(data["due"],10**11)
        self.assertEqual(buffer.occupied(pending),1)
        self.assertEqual(pending[0]["step"],"prepared")

    @patch.object(store,"send")
    @patch("staging_recheck.recover_idle",return_value=None)
    def test_idle_capacity_never_reopens_a_failed_document(self,recover,send):
        self.group()
        parent.reconcile(self.job,self.progress,self.save)
        recover.reset_mock()
        for group in self.progress["pipeline"]:
            blob=store.record(self.blobs,self.uid,group["child"])
            data=store.read(blob)
            data.update(step="verify",due=10**11)
            blob.upload_blob(store.encoded(data),overwrite=True)
        parent.reconcile(self.job,self.progress,self.save)
        recover.assert_not_called()
        data["step"]="status"
        blob.upload_blob(store.encoded(data),overwrite=True)
        with patch.object(store,"deadline",return_value=10**11):
            parent.reconcile(self.job,self.progress,self.save)
        recover.assert_not_called()
        with patch.object(store,"deadline",return_value=1):
            parent.reconcile(self.job,self.progress,self.save)
        # After backoff one active verifier fills the reduced window.
        recover.assert_not_called()
        for group in self.progress["pipeline"]:
            blob=store.record(self.blobs,self.uid,group["child"])
            data=store.read(blob)
            data["step"]="status"
            blob.upload_blob(store.encoded(data),overwrite=True)
        parent.reconcile(self.job,self.progress,self.save)
        recover.assert_not_called()

    def test_mixed_initial_downloads_reserve_last_slot_for_an_ordinary_batch(self):
        for row in self.rows[:2]:
            row["versions"]=[dict(bytes=3_000_000_000)]
        self.job.optional_item.side_effect=lambda path: {"id":"existing"} if path=="file-2.txt" else None
        self.group()
        first,batch=self.progress["pipeline"]
        self.assertEqual(first["ids"],["0"])
        self.assertEqual(batch["ids"],list(map(str,range(3,33))))
        self.assertTrue(self.rows[2]["serial"])
        self.assertEqual(self.rows[1]["workid"],"0/1")
        # As soon as one large download leaves, the oldest one can start again.
        self.assertTrue(parent.refill(self.job,self.progress,pending=[parent.initial(self.job,self.progress,batch)]))
        self.assertEqual(self.progress["pipeline"][2]["ids"],["1"])
        for group in self.progress["pipeline"]:
            self.assertTrue(worker.bound(self.job,parent.initial(self.job,self.progress,group),group["child"]))

    def test_two_large_downloads_and_one_remaining_slot_keep_small_files_moving(self):
        self.job.transfer_limits=dict(download=3,upload=4,trustImport=True)
        self.progress["sync"].update(importwindow=dict(limit=4,success=0),largesuccess=6)
        for row in self.rows[:3]:
            row["versions"]=[dict(bytes=650_000_000)]
        self.group()
        groups=self.progress["pipeline"]
        self.assertEqual([g["ids"] for g in groups],[["0"],["1"]])
        active=[parent.initial(self.job,self.progress,g) for g in groups]
        self.assertTrue(parent.reserve_batch(self.job,active))
        self.assertFalse(parent.reserve_batch(self.job,active+[dict(step="package"),dict(step="prepared")]))
        self.assertTrue(parent.refill(self.job,self.progress,pending=active))
        self.assertEqual(groups[-1]["ids"],list(map(str,range(3,33))))
        self.assertNotIn("serial",self.rows[2])

    def test_last_slot_still_takes_large_file_when_all_smaller_paths_are_protected(self):
        self.rows[:]=self.rows[:5]
        for row in self.rows[:2]:
            row["versions"]=[dict(bytes=1_000_000_000)]
        self.job.optional_item.side_effect=lambda path: None if path in ("file-0.txt","file-1.txt") else {"id":"existing"}
        self.group()
        self.assertEqual([g["ids"] for g in self.progress["pipeline"]],[["0"],["1"]])
        self.assertTrue(all(row["serial"] for row in self.rows[2:]))
        self.assertFalse(self.progress["outcomes"])

    def test_large_current_files_get_disjoint_singletons_and_existing_target_stays_serial(self):
        for row in self.rows[:4]:
            row["versions"]=[dict(bytes=300_000_000)]
        self.job.optional_item.side_effect=lambda path: {"id":"existing"} if path=="file-2.txt" else None
        self.group()
        self.assertEqual([g["ids"] for g in self.progress["pipeline"]],[["0"],["1"]])
        self.assertTrue(parent.refill(self.job,self.progress))
        self.assertEqual(self.progress["pipeline"][2]["ids"][0],"4")
        self.progress["pipeline"].pop(0)
        self.progress["outcomes"]["0"]={"outcome":"created"}
        self.assertFalse(parent.refill(self.job,self.progress))
        self.assertTrue(self.rows[2]["serial"])
        self.assertTrue(parent.refill(self.job,self.progress))
        self.assertEqual(self.progress["pipeline"][-1]["ids"],["3"])
        self.assertNotIn("2",[key for g in self.progress["pipeline"] for key in g["ids"]])

    def test_error_diagnosis_is_bounded_redacted_and_once_per_closed_package(self):
        from import_diagnostics import review
        data=self.group()
        key=data["key"]
        data["step"]="done"
        work=data["local"]["package"]
        work["import"]=dict(self.job.state,job=key,phase="failed",error="ImportErrors",
                            operation="migration-service",errors="2",files="28",importid=str(uuid4()))
        store.record(self.blobs,self.uid,key).upload_blob(store.encoded(data))
        self.progress["outcomes"]={"a":dict(priorreason="ImportErrors",**{"import":dict(package=key)})}
        self.job.checkpoint=Mock()
        self.job.request=Mock(side_effect=[
            dict(Logs=[dict(Event="JobWarning",Message="invalid")],NextToken="12"),
            dict(Logs=[dict(Event="JobError",ErrorCode="-24",Message="duplicate private.jpg a@host.example"),
                       dict(Event="JobEnd")])])
        for _ in range(2):
            review(self.job,self.progress)
        self.assertEqual(self.job.request.call_count,2)
        self.assertIn("nextToken=12",self.job.request.call_args.args[1])
        self.assertEqual(self.progress["sync"]["lastimporterror"],
                         dict(checked=True,members=len(work["ids"]),errors=2,files=28,events="code-24+duplicate+error"))
        self.job.checkpoint.assert_called_once()

    def test_diagnosis_rejects_foreign_package(self):
        from import_diagnostics import review
        data=self.group()
        key=data["key"]
        data.update(parent=str(uuid4()),step="done")
        data["local"]["package"]["import"]={}
        store.record(self.blobs,self.uid,key).upload_blob(store.encoded(data))
        self.progress["outcomes"]={"a":dict(reason="ImportErrors",**{"import":dict(package=key)})}
        self.job.checkpoint=Mock()
        self.job.request=Mock()
        review(self.job,self.progress)
        self.job.request.assert_not_called()
        self.assertEqual(self.progress["sync"]["lastimporterror"],dict(checked=True,probe="unknown"))

    def test_missing_member_distinguishes_reserved_folder_without_disclosing_name(self):
        from import_diagnostics import missing_member
        from trial_import import Trial
        from uuid import UUID,uuid5
        data=self.group()
        local=data["local"]
        keys=local["package"]["ids"][:3]
        local["package"].update(ids=keys,**{"import":self.job.state})
        self.progress["outcomes"][keys[0]]=dict(outcome="created")
        child=Trial(local["outcomes"][keys[1]]["import"],self.blobs,self.job.credential)
        uid=uuid5(UUID(child.job),child.state["file"])
        self.job.request=Mock(side_effect=[dict(value=[dict(sharepointIds=dict(listItemId="32",
            listItemUniqueId=str(uid)))]),dict(value=[dict(FileSystemObjectType=1)])])
        store.reserve(self.job,31,3)
        store.reserve(self.job,34,2,folder_id=33)
        target=dict(itemNumber=31,listId=str(uuid4()),folderPath="/sample")
        with patch.object(Trial,"saved",side_effect=[target,dict(id="folder")]):
            result=missing_member(self.job,self.progress,local)
        self.assertEqual((result["absent"],result["position"],result["number"],result["renumbered"]),
                         (1,3,"folder",0))
        self.assertTrue(result["stagingNumber"])
        self.assertEqual(result["overlaps"],1)
        self.assertNotIn(".txt",str(result))
        self.assertTrue(self.job.request.call_args.args[1].endswith("eq%2033"))

    def test_partial_job_end_only_allows_individual_readback_of_new_current_members(self):
        for files,mode,expected in [(29,"current","readback"),(0,"current","done"),(29,"history","done")]:
            self.setUp()
            data=self.group()
            data.update(step="status")
            state=dict(data["local"]["outcomes"]["0"]["import"],phase="submitted",importid=str(uuid4()),
                       versionmode=mode)
            data["local"]["package"]["import"]=state
            with patch.object(Package,"request",return_value=dict(Logs=[
                    dict(Event="JobEnd",TotalErrors=1,FilesCreated=files)])),patch.object(Package,"submit") as submit:
                self.assertEqual(steps.advance(self.job,data,Mock()),(expected,0))
                submit.assert_not_called()
            self.assertEqual(bool(state.get("partial")),expected=="readback")
            self.assertEqual(state["error"],"ImportErrors")

    def test_partial_readback_only_isolates_missing_staged_member(self):
        from library_package import verify_member
        child=Mock(operation="destination-item",partial_import=True)
        child.read_back.side_effect=TrialError("HTTP404")
        self.assertEqual(verify_member(child),dict(phase="failed",error="ImportErrors"))
        for operation,code,partial in [("destination-readback","HTTP404",True),
                                       ("destination-item","HTTP429",True),("destination-item","HTTP404",False)]:
            child.operation=operation
            child.partial_import=partial
            child.read_back.side_effect=TrialError(code)
            with self.assertRaises(TrialError):
                verify_member(child)

    def test_completed_current_import_only_isolates_a_missing_staged_item(self):
        from library_package import verify_member
        child=Mock(operation="destination-item",confirmed_current_import=True,partial_import=False)
        child.read_back.side_effect=TrialError("HTTP404")
        self.assertEqual(verify_member(child),dict(phase="failed",error="StagedItemNotFound"))
        for operation,code in (("destination-readback","HTTP404"),("destination-item","HTTP403"),
                               ("destination-item","HTTP429"),("destination-item","HTTP503")):
            child.operation=operation
            child.read_back.side_effect=TrialError(code)
            with self.assertRaises(TrialError):
                verify_member(child)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_ramp_probes_only_one_stage_and_prioritizes_queued_verification(self,clock):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=3,success=0))
        data=dict(step="done",admitted=3,verifyadmitted=2,local=dict(outcomes={"1":dict(outcome="created")}))
        self.assertEqual(buffer.capacity(self.job,cursor,[data]*3+[dict(step="readback")]),3)
        self.assertEqual(cursor["verifywindow"]["limit"],3)
        clock.return_value=1119
        self.assertEqual(buffer.capacity(self.job,cursor,[data]*3),3)
        clock.return_value=1120
        self.assertEqual(buffer.capacity(self.job,cursor,[data]),4)
        self.assertEqual(cursor["verifywindow"]["success"],0)
        self.assertEqual(buffer.capacity(self.job,cursor,[dict(data,limited="HTTP503")]),1)
        self.assertEqual(cursor["verifywindow"]["limit"],1)
        clock.return_value=1300
        self.assertEqual(buffer.capacity(self.job,cursor,[dict(data,admitted=1)]*4),1)

    def test_partial_or_failed_package_reduces_capacity_and_preserves_buffer(self):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=4,success=2))
        done=dict(step="done",admitted=4,local=dict(outcomes={"1":dict(outcome="created")}))
        partial=dict(done,local=dict(done["local"],package={"import":dict(partial=True)}))
        self.assertEqual(buffer.capacity(self.job,cursor,[done,partial]),3)
        self.assertEqual(cursor["importwindow"]["success"],0)
        cursor=dict(importwindow=dict(limit=9,success=2),verifywindow=dict(limit=5,success=1))
        self.assertEqual(buffer.capacity(self.job,cursor,[dict(done,admitted=9)]),9)
        self.job.state["sync"]="history"
        self.assertEqual(buffer.capacity(self.job,cursor,[done]*4),2)
        self.assertEqual(cursor["verifywindow"]["limit"],2)

    def test_refill_retries_pre_dispatch_fallback_once_in_isolated_small_groups(self):
        for row in self.rows[:13]:
            row.update(serial=True,workid=row["workid"]+"/serial")
        self.rows[0]["workid"]="0/0"
        self.rows[1]["workid"]="0/1/serial/split/1/serial"
        self.job.optional_item.side_effect=lambda path: path=="file-2.txt"
        self.progress["pipeline"]=[]
        self.progress["refillblocked"]=True
        self.assertTrue(parent.refill(self.job,self.progress))
        self.assertNotIn("refillblocked",self.progress)
        group=self.progress["pipeline"][0]
        self.assertEqual(len(group["ids"]),10)
        self.assertTrue(self.rows[2]["serial"])
        self.assertTrue(all(k not in group["ids"] for k in ("0","1","2","13")))
        self.assertTrue(all(self.rows[int(k)]["workid"].endswith("/split/1") for k in group["ids"]))
        data=parent.initial(self.job,self.progress,group)
        self.assertTrue(worker.bound(self.job,data,group["child"]))

    def test_large_admission_grows_only_after_success_and_within_import_limit(self):
        for row in self.rows:
            row["versions"]=[dict(bytes=300_000_000)]
        self.group()
        self.progress["sync"].update(importwindow=dict(limit=4,success=0),largesuccess=1)
        self.assertFalse(parent.refill(self.job,self.progress))
        self.progress["sync"]["largesuccess"]=2
        self.assertTrue(parent.refill(self.job,self.progress))
        self.assertFalse(parent.refill(self.job,self.progress))
        self.progress["sync"]["largesuccess"]=20
        self.assertTrue(parent.refill(self.job,self.progress))
        self.assertFalse(parent.refill(self.job,self.progress))
        self.assertEqual(len(self.progress["pipeline"]),4)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_acknowledged_imports_can_grow_without_counting_a_publication(self,clock):
        import pipeline_buffer as buffer
        def accepted():
            return dict(step="status",local=dict(package={"import":dict(phase="submitted",importid=str(uuid4()))}))
        waiting=dict(step="prepared")
        jobs=[accepted() for _ in range(10)]
        cursor=dict(importwindow=dict(limit=4,success=0))
        for states in (jobs[:4], jobs[:3]+[jobs[0],waiting], jobs[:4]+[waiting,dict(step="readback")],
                       jobs[:3]+[dict(jobs[3],polls=4),waiting], jobs[:4]+[waiting,dict(step="uncertain")],
                       jobs[:3]+[dict(step="import"),waiting]):
            self.assertEqual(buffer.capacity(self.job,cursor,states),4)
        self.assertEqual(buffer.capacity(self.job,cursor,jobs[:4]+[waiting]),6)
        self.assertEqual(buffer.capacity(self.job,cursor,jobs[:6]+[waiting]),6)
        clock.return_value+=60
        self.assertEqual(buffer.capacity(self.job,cursor,jobs[:6]+[waiting]),8)
        self.assertEqual(cursor["verifywindow"],dict(limit=2,success=0))
        self.assertNotIn("created",cursor)
        self.assertEqual(buffer.capacity(self.job,cursor,[dict(jobs[0],limited="HTTP429")]),1)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_resume_second_import_lane_only_after_success_and_quiet_window(self,clock):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=1,success=0),probeafter=1100)
        states=[dict(step="status",local=dict(package={"import":dict(phase="submitted",importid=str(uuid4()))})),
                dict(step="prepared")]
        self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        clock.return_value=1101
        self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        cursor["importwindow"]["success"]=1
        self.job.download_paused=True
        self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        self.job.download_paused=False
        self.assertEqual(buffer.capacity(self.job,cursor,states),2)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_closed_verifier_grows_with_the_same_single_import_probe(self,clock):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=1,success=1),verifywindow=dict(limit=1,success=2))
        done=dict(step="done",admitted=1,verifyadmitted=1,local=dict(outcomes={"a":dict(outcome="created")}))
        waiting=dict(step="readback")
        self.assertEqual(buffer.capacity(self.job,cursor,[done,waiting]),1)
        self.assertEqual(cursor["verifywindow"],dict(limit=2,success=0))
        self.assertEqual(cursor["probeafter"],1030)
        self.assertEqual(cursor["verifyprobeafter"],1120)
        finished=dict(step="verify",admitted=1,submittedAt=900,terminalObservedAt=999,verifyadmitted=1,
                      local=dict(package={"import":dict(phase="verified",importid=str(uuid4()))},
                                 outcomes={"k":{"import":{"phase":"verified"}}}))
        active=dict(step="status",local=dict(package={"import":dict(phase="submitted",importid=str(uuid4()))}))
        pending=[finished,active,dict(step="prepared"),dict(step="prepared")]
        clock.return_value=1029
        self.assertEqual(buffer.capacity(self.job,cursor,pending),1)
        clock.return_value=1030
        self.assertEqual(buffer.capacity(self.job,cursor,pending[:-1]),1)
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[waiting,waiting]),1)
        self.assertEqual(buffer.capacity(self.job,cursor,pending),2)
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[dict(step="download",limited="HTTP429")]),1)
        self.assertEqual(cursor["probeafter"],1330)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_verifier_growth_leaves_one_bounded_import_recovery_probe(self,clock):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=1,success=0),verifywindow=dict(limit=1,success=0))
        verified={"import":{"phase":"verified"},"outcome":"created","written":3}
        active=dict(step="verify",verifyadmitted=1,admitted=1,submittedAt=900,terminalObservedAt=978,
                    local=dict(package={"import":dict(phase="verified",importid=str(uuid4()))},
                               outcomes={i:verified for i in range(24)}))
        waiting=dict(step="readback")
        self.assertEqual(buffer.capacity(self.job,cursor,[active,waiting]),1)
        self.assertEqual(cursor["verifywindow"]["limit"],2)
        def accepted():
            return dict(step="status",local=dict(package={"import":dict(phase="submitted",importid=str(uuid4()))}))
        pending=[active,accepted(),dict(step="prepared"),dict(step="prepared")]
        clock.return_value=1029
        self.assertEqual(buffer.capacity(self.job,cursor,pending),1)
        clock.return_value=1030
        self.assertEqual(buffer.capacity(self.job,cursor,pending[:-1]),1)
        self.assertEqual(buffer.capacity(self.job,cursor,pending[1:]),1)
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[waiting,waiting]),1)
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[dict(step="uncertain")]),1)
        for flag in ("destination_paused","download_paused"):
            with patch.dict(vars(self.job),{flag:True}):
                self.assertEqual(buffer.capacity(self.job,cursor,pending),1)
        with patch.dict(vars(self.job),transfer_limits=dict(download=2,upload=1)):
            self.assertEqual(buffer.capacity(self.job,cursor,pending),1)
        self.assertEqual(buffer.capacity(self.job,cursor,pending),2)
        clock.return_value=1095
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[accepted()]),2)
        clock.return_value=1121
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[accepted()]),4)
        self.assertEqual(buffer.capacity(self.job,cursor,pending+[dict(step="download",limited="HTTP429")]),1)
        clock.return_value+=299
        self.assertEqual(buffer.capacity(self.job,cursor,pending),1)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_recent_clean_import_can_overlap_upload_while_waiting_for_publication(self,clock):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=1,success=0),probeafter=1000)
        state=dict(phase="imported",importid=str(uuid4()))
        group=dict(step="readback",admitted=1,submittedAt=865,terminalObservedAt=991,
                   local=dict(package={"import":state},outcomes={"a":{"import":{"phase":"preparing"}}}))
        active=dict(step="status",local=dict(package={"import":dict(phase="submitted",importid=str(uuid4()))}))
        states=[active,group,dict(step="prepared")]
        for change in (dict(submittedAt=600),dict(terminalObservedAt=860),dict(error="SharedBackoff"),dict(admitted=2)):
            with patch.dict(group,change):
                self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        with patch.dict(group["local"]["outcomes"]["a"],outcome="failed"):
            self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        self.assertEqual(buffer.capacity(self.job,cursor,states+[dict(step="readback")]),1)
        with patch.dict(state,partial=True):
            self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        self.job.download_paused=True
        self.assertEqual(buffer.capacity(self.job,cursor,states),1)
        self.job.download_paused=False
        self.assertEqual(buffer.capacity(self.job,cursor,states),2)
        self.assertEqual(cursor["importwindow"]["success"],0)
        self.assertNotIn("outcome",group["local"]["outcomes"]["a"])

    def test_pre_dispatch_split_can_restart_empty_pipeline_without_claiming_submitted_rows(self):
        for row in self.rows:
            row.update(serial=True,workid=row["workid"]+"/serial")
        self.progress["outcomes"]["0"]={"import":dict(phase="submitted")}
        self.assertFalse(parent.plan(self.job,self.progress,self.rows))
        self.assertTrue(parent.plan(self.job,self.progress,self.rows[1:]))
        self.assertEqual(self.progress["pipeline"][0]["ids"],[str(i) for i in range(1,31)])
        self.assertEqual(self.rows[0]["workid"],"0/0/serial")
        self.assertEqual(self.progress["outcomes"]["0"]["import"]["phase"],"submitted")

    def test_job_end_frees_lookahead_only_for_clean_bound_packages(self):
        import pipeline_buffer as buffer
        from copy import deepcopy
        rows=[dict(id=str(n),etag="tag",path=str(n)) for n in range(2100)]
        self.progress["batch"].update(documents=rows,next="next")
        def group(start,count):
            ids=[str(n) for n in range(start,start+count)]
            package={"ids":ids,"import":dict(phase="imported",importid=str(uuid4()))}
            return dict(step="readback",submittedAt=865,terminalObservedAt=991,
                        local=dict(package=package,outcomes={k:{} for k in ids}))
        pending=[group(0,100),group(100,1)]
        pending[1]["step"]="verify"
        self.progress["pipeline"]=[dict(ids=d["local"]["package"]["ids"]) for d in pending]
        before=deepcopy(pending)
        package=pending[1]["local"]["package"]
        def resolve(job,cursor,progress):
            progress["batch"]=dict(documents=[],folders=[],removed=[],next="more")
        with patch("library_sync.resolve_page",side_effect=resolve) as read:
            self.assertFalse(buffer.extend(self.job,self.progress,pending[:1]))
            for record,change in ((package["import"],dict(phase="dispatching")),(package["import"],dict(partial=True)),
                                  (package,dict(deferred={"100":"failed"})),(package,dict(ids=["other"])),
                                  (pending[1],dict(terminalObservedAt=864)),(pending[1],dict(limited="quota")),
                                  (pending[1]["local"]["outcomes"]["100"],dict(outcome="failed"))):
                with patch.dict(record,change):
                    self.assertFalse(buffer.extend(self.job,self.progress,pending))
            read.assert_not_called()
            self.assertTrue(buffer.extend(self.job,self.progress,pending))
            read.assert_called_once()
        self.assertEqual(self.progress["outcomes"],{})
        self.assertEqual(pending,before)
        self.assertEqual(len(buffer.completed_imports([group(i*249,249) for i in range(4)])),747)
        self.assertFalse(buffer.completed_imports([group(0,250)]))

    def test_closed_failures_free_lookahead_but_keep_their_evidence_and_overlap_guards(self):
        import pipeline_buffer as buffer
        from copy import deepcopy
        rows=[dict(id=str(n),etag="tag",path=str(n)) for n in range(2100)]
        self.progress["batch"].update(documents=rows,next="next")
        self.progress["pipeline"]=[dict(ids=["2099"])]
        outcomes=self.progress["outcomes"]
        for n in range(100):
            outcomes[str(n)]=dict(outcome="failed",reason="ImportErrors",**{"import":dict(phase="failed")})
        for key in ("2099","2098","2097","2096","2095","2094"):
            outcomes[key]=dict(outcome="failed")
        outcomes["2098"]["previous"]={"id":"original"}
        outcomes["2097"]["outcome"]="indeterminate"
        outcomes["2096"]["import"]=dict(phase="dispatching")
        outcomes["2095"]["import"]=dict(phase="submitted")
        outcomes["2094"]["retrying"]="failed"
        with patch("library_sync.resolve_page") as resolve:
            self.assertFalse(buffer.extend(self.job,self.progress))
            resolve.assert_not_called()
        outcomes["100"]=dict(outcome="conflicted")
        outcomes["101"]=dict(outcome="skipped")
        self.assertEqual(buffer.outstanding(self.progress,set()),1998)
        before=deepcopy(self.progress)
        def resolve(job,cursor,progress):
            progress["batch"]=dict(documents=[],folders=[],removed=["0"],end="end")
        with patch("library_sync.resolve_page",resolve):
            self.assertFalse(buffer.extend(self.job,self.progress))
        self.assertEqual(self.progress["batch"].pop("aheadreason"),"overlap")
        self.assertEqual(self.progress,before)
        def fresh(job,cursor,progress):
            progress["batch"]=dict(documents=[],folders=[],removed=[],next="more")
        with patch("library_sync.resolve_page",fresh):
            self.assertTrue(buffer.extend(self.job,self.progress))
        self.assertEqual(self.progress["sync"],before["sync"])
        self.assertEqual(self.progress["outcomes"],before["outcomes"])
        self.assertEqual(self.progress["pipeline"],before["pipeline"])
        self.assertEqual(self.progress["batch"]["documents"],rows)

    def test_optional_page_yields_only_at_a_group_boundary_without_skipping_rows(self):
        from copy import deepcopy
        from copy_pressure import CoordinatorPressure
        import pipeline_buffer as buffer
        job=self.job
        job.source=Mock()
        job.checkpoint=Mock()
        source=job.source.return_value
        source.pressure=job.guard.pressure=CoordinatorPressure(job)
        link=self.progress["sync"]["link"]
        self.progress["batch"]["next"]=link+"?next"
        before=deepcopy(self.progress)
        requested=[]
        def metadata(url):
            if url==link+"?next":
                return {"value":[dict(id=f"dir{i}") for i in range(8)],"@odata.deltaLink":link+"?end"}
            key=url.split("/items/")[1].split("?")[0]
            if key=="root":
                return dict(id=key,folder={},root={})
            requested.append(key)
            if key=="dir0" and requested.count(key)==1:
                source.pressure.observe(200,{"RateLimit-Limit":"1250","RateLimit-Remaining":"120",
                                             "RateLimit-Reset":"7"},"source-info")
            return dict(id=key,name=key,eTag="a",parentReference=dict(id="root",driveId="src"),folder={})
        source.metadata.side_effect=metadata
        self.assertFalse(buffer.extend(job,self.progress))
        self.assertTrue(job.download_paused)
        self.assertEqual(self.progress,before)
        self.assertCountEqual(requested,[f"dir{i}" for i in range(4)])
        self.assertGreater(store.download_pause(job),0)
        self.assertEqual(store.deadline(job),0)
        self.assertFalse(buffer.extend(job,self.progress))
        self.assertEqual(source.metadata.call_count,6)
        job.checkpoint.assert_not_called()
        job.download_paused=False
        source.pressure=job.guard.pressure=CoordinatorPressure(job)
        self.assertTrue(buffer.extend(job,self.progress))
        self.assertNotIn("next",self.progress["batch"])
        self.assertEqual(self.progress["batch"]["end"],link+"?end")
        self.assertEqual([r["id"] for r in self.progress["batch"]["folders"]],[f"dir{i}" for i in range(8)])
        self.assertEqual(self.progress["sync"],before["sync"])
        job.checkpoint.assert_called_once_with(self.progress)

    def test_soft_source_pause_keeps_short_plan_eligible_and_avoids_folder_schema_work(self):
        import library_sync as sync
        self.progress["pipeline"]=[dict(ids=[])]
        self.progress["batch"].update(documents=self.rows[:1],folders=[dict(path="folder")],next="next")
        def postpone(job,*args):
            job.download_paused=True
            return False
        with patch.object(parent.buffer,"extend",side_effect=postpone) as read:
            self.assertFalse(parent.refill(self.job,self.progress,look_ahead=True))
            read.assert_called_once()
        self.assertEqual(self.progress["pipeline"],[dict(ids=[])])
        self.assertNotIn("refillblocked",self.progress)
        with patch.object(self.job,"source") as source:
            self.assertFalse(sync.apply_folders(self.job,self.progress,float("inf"),self.save))
            source.assert_not_called()

    def test_completed_work_frees_capacity_without_losing_evidence_or_advancing_delta(self):
        import pipeline_buffer as buffer
        from copy import deepcopy
        rows=[dict(id=str(n),etag="tag",path=str(n)) for n in range(2100)]
        self.progress["batch"].update(documents=rows,next="next",ahead=12)
        self.progress["pipeline"]=[dict(ids=["2099"])]
        before=deepcopy(self.progress["sync"])
        with patch("library_sync.resolve_page") as resolve:
            self.assertFalse(buffer.extend(self.job,self.progress))
            resolve.assert_not_called()
        outcomes=self.progress["outcomes"]
        for row in rows[:1900]:
            outcomes[row["id"]]={"outcome":"created","written":10,"import":dict(cleaned="yes",phase="verified")}
        outcomes["1"]["import"]["cleaned"]="no"
        outcomes["1900"]=dict(outcome="failed")
        original=deepcopy(outcomes)
        def resolve(job,cursor,progress):
            progress["batch"]=dict(documents=[dict(id="new",path="new",etag="tag")],folders=[],removed=[],next="more")
        with patch("library_sync.resolve_page",resolve):
            self.assertTrue(buffer.extend(self.job,self.progress))
        self.assertEqual(self.progress["sync"],before)
        self.assertEqual(len(rows),2101)
        self.assertIn("evidence",outcomes["0"])
        self.assertNotIn("evidence",outcomes["1"])
        self.assertEqual(outcomes["1900"],dict(outcome="failed"))
        self.assertEqual(buffer.complete_results(self.job,outcomes),original)
        with patch.object(self.job,"saved",return_value={}):
            with self.assertRaises(TrialError):
                buffer.complete_results(self.job,outcomes)
        outcomes["0"]["written"]=11
        with self.assertRaises(TrialError):
            buffer.complete_results(self.job,outcomes)

    def test_seal_clean_evidence_survives_interrupted_checkpoint_and_preserves_every_total(self):
        import pipeline_buffer as buffer
        from library_sync import report
        rows=[dict(id=str(n),etag="tag",path=str(n),workid=f"0/{n}") for n in range(6500)]
        batch=self.progress["batch"]
        batch.update(documents=rows,next="pending",ahead=41,removed=["deleted"])
        self.progress.update(pipeline=[dict(ids=["6499"])],refillblocked=True)
        cursor=self.progress["sync"]
        cursor["review"]=dict(next=0,pages=[],notes=0)
        results=self.progress["outcomes"]
        for row in rows[:4100]:
            results[row["id"]]={"outcome":"created","written":10,"import":dict(cleaned="yes",phase="verified")}
        results["1"]["sampled"]=True
        results["2"]["contentverified"]="metadata"
        results["4100"]=dict(outcome="failed")
        self.progress["warnings"]["issue"]="preserve"
        report(self.save,self.progress)
        before=self.save.call_args.kwargs
        buffer.compact(self.job,self.progress)
        self.job.checkpoint(self.progress)
        with patch.object(self.job,"checkpoint",side_effect=TimeoutError),self.assertRaises(TimeoutError):
            buffer.seal_creations(self.job,self.job.progress())
        self.assertEqual(len(self.job.saved("sync/results/0.json")["documents"]),4100)
        buffer.seal_creations(self.job,self.job.progress())
        saved=self.job.progress()
        buffer.seal_creations(self.job,saved)
        self.assertEqual(saved["sync"]["page"],1)
        self.assertEqual(saved["sync"]["review"]["next"],1)
        self.assertEqual(saved["sync"]["link"],cursor["link"])
        self.assertEqual(saved["batch"]["next"],"pending")
        self.assertEqual(saved["batch"]["removed"],["deleted"])
        self.assertEqual(saved["batch"]["documents"],rows[4100:])
        self.assertEqual(saved["pipeline"],self.progress["pipeline"])
        self.assertNotIn("refillblocked",saved)
        report(self.save,saved)
        for key in ("created","failed","warnings","scanned","writtenbytes","sampled","metadataonly","metadatabytes"):
            self.assertEqual(before[key],self.save.call_args.kwargs[key])
        for key,value in (("seals",8),("aheadreason","overlap")):
            batch[key]=value
            buffer.seal_creations(self.job,self.progress)
            self.assertEqual(cursor["page"],0)
            del batch[key]
        batch["seals"]=3
        for field,count in (("folders",1201),("removed",1001)):
            with patch.dict(batch,{field:[{}]*count}):
                buffer.seal_creations(self.job,self.progress)
                self.assertEqual(cursor["page"],0)
        with patch.dict(self.progress,warnings={str(i):{} for i in range(4001)}):
            buffer.seal_creations(self.job,self.progress)
            self.assertEqual(cursor["page"],0)
        from copy import deepcopy
        fourth=deepcopy(self.progress)
        with patch.object(self.job,"checkpoint"),patch.object(self.job,"report"):
            buffer.seal_creations(self.job,fourth)
        self.assertEqual(fourth["batch"]["seals"],4)
        self.assertEqual(fourth["batch"]["documents"],rows[4100:])
        self.assertEqual(fourth["pipeline"],self.progress["pipeline"])
        self.assertEqual(fourth["batch"]["next"],"pending")
        self.assertEqual(fourth["outcomes"],{"4100":{"outcome":"failed"}})
        self.assertNotIn("refillblocked",fourth)
        self.progress["pipeline"][0]["ids"].append("5")
        buffer.seal_creations(self.job,self.progress)
        self.assertEqual(cursor["page"],0)

    def test_full_window_can_seal_after_last_compaction_without_reading_another_page(self):
        import pipeline_buffer as buffer
        rows=[dict(id=str(n),etag="tag",path=str(n),workid=f"0/{n}") for n in range(8000)]
        self.progress["batch"].update(documents=rows,next="pending",ahead=26,seals=7)
        self.progress["pipeline"]=[dict(ids=["4000"])]
        results=self.progress["outcomes"]
        def closed():
            return {"outcome":"created","written":10,"import":dict(cleaned="yes",phase="verified")}
        for i in range(3811):
            results[str(i)]=closed()
        buffer.compact(self.job,self.progress)
        for i in range(3811,4001):
            results[str(i)]=closed()
        results["4001"]=dict(outcome="failed")
        for change in (dict(previous=dict(parked=True)),{"import":dict(phase="verified")},dict(outcome="failed")):
            with patch.dict(results["3999"],change),patch.object(self.job,"report") as report:
                buffer.seal_creations(self.job,self.progress)
                report.assert_not_called()
        self.job.checkpoint(self.progress)
        with patch.object(self.job,"checkpoint",side_effect=TimeoutError),self.assertRaises(TimeoutError):
            buffer.seal_creations(self.job,self.job.progress())
        buffer.seal_creations(self.job,self.job.progress())
        saved=self.job.progress()
        self.assertEqual(saved["batch"]["seals"],8)
        self.assertEqual(saved["batch"]["documents"],rows[4000:])
        self.assertEqual(saved["outcomes"],{"4000":closed(),"4001":dict(outcome="failed")})
        self.assertEqual(saved["sync"]["created"],4000)
        self.assertEqual(saved["sync"]["writtenbytes"],40000)
        self.assertEqual(self.job.saved("sync/results/0.json")["documents"],rows[:4000])

    def test_publication_concurrency_stays_below_observed_destination_pressure(self):
        import pipeline_buffer as buffer
        cursor=dict(verifywindow=dict(limit=5,success=3))
        buffer.capacity(self.job,cursor,[dict(step="readback")])
        self.assertEqual(cursor["verifywindow"]["limit"],3)

    def test_drained_tail_never_races_prior_submission(self):
        self.progress["batch"].update(documents=self.rows*34,next="next")
        self.progress["outcomes"]["0"]={"import":dict(phase="submitted")}
        with patch("pipeline_buffer.extend",return_value=True) as extend,patch.object(parent,"refill",return_value=True):
            self.assertFalse(parent.resume_tail(self.job,self.progress))
            extend.assert_not_called()
            self.progress["outcomes"]["0"]={}
            self.assertTrue(parent.resume_tail(self.job,self.progress))
            extend.assert_called_once()

    @patch.object(store,"send")
    def test_live_limits_cap_both_initial_and_refill_admission(self,send):
        import pipeline_buffer as buffer
        self.job.transfer_limits=dict(download=1,upload=1)
        self.group()
        self.assertEqual(len(self.progress["pipeline"]),1)
        parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(len(self.progress["pipeline"]),1)
        self.assertEqual(self.save.call_args.kwargs["importlimit"],"1")
        self.job.transfer_limits=dict(download=3,upload=2)
        parent.reconcile(self.job,self.progress,self.save)
        self.assertEqual(len(self.progress["pipeline"]),2)
        cursor={"importwindow":dict(limit=8,success=3)}
        done=dict(step="done",admitted=2,local=dict(outcomes={"1":dict(outcome="created")}))
        self.assertEqual(buffer.capacity(self.job,cursor,[done]),2)

    @patch("pipeline_buffer.time",return_value=1000)
    def test_waiting_import_can_use_proven_publications_inside_a_large_package(self,clock):
        import pipeline_buffer as buffer
        cursor=dict(importwindow=dict(limit=4,success=0),verifywindow=dict(limit=1,success=0))
        state=dict(phase="verified",importid=str(uuid4()))
        results={i:{"import":{"phase":"verified"},"outcome":"created","written":i} for i in range(24)}
        results[23].pop("outcome")
        active=dict(step="verify",verifyadmitted=1,local=dict(package={"import":state},outcomes=results))
        waiting=dict(step="readback")
        buffer.capacity(self.job,cursor,[active,waiting])
        self.assertEqual(cursor["verifywindow"]["limit"],1)
        results[23]["outcome"]="created"
        for change in (dict(partial=True),dict(phase="imported"),dict(importid=None)):
            with patch.dict(state,change):
                buffer.capacity(self.job,cursor,[active,waiting])
                self.assertEqual(cursor["verifywindow"]["limit"],1)
        self.assertEqual(buffer.capacity(self.job,cursor,[active,waiting]),4)
        self.assertEqual(cursor["verifywindow"]["limit"],2)
        clock.return_value+=121
        buffer.capacity(self.job,cursor,[active,waiting])
        self.assertEqual(cursor["verifywindow"]["limit"],2)
        buffer.capacity(self.job,cursor,[dict(active,limited="HTTP429"),waiting])
        self.assertEqual(cursor["verifywindow"]["limit"],1)

    @patch.object(store,"send")
    def test_isolate_failed_read_before_manifest_and_keep_peers_for_submission(self,send):
        data=self.group()
        self.progress["pipeline"]=self.progress["pipeline"][:1]
        local=data["local"]
        assigned=list(local["package"]["ids"])
        first=assigned[0]
        self.job.source=Mock()
        self.job.source.return_value.collection.return_value=[{"id":"src"}]
        self.job.guard=Mock()
        def read(reader,site,drive,item,**kwargs):
            if item==first:
                raise steps.RevisionSizeMismatch(before_content=True)
            return dict(siteId=site,driveId=drive,itemId=item,revisions=[dict(label="1.0",bytes=3)])
        with patch.object(steps,"inventory",side_effect=read),patch.object(Trial,"stage_private"),patch.object(Trial,"submit") as submit:
            self.assertEqual(steps.advance(self.job,data,Mock()),("package",0))
            submit.assert_not_called()
        self.assertEqual(local["package"]["ids"],assigned[1:])
        self.assertEqual(local["package"]["import"]["sourceitem"],assigned[1])
        with self.assertRaisesRegex(TrialError,"InvalidPackageStage"):
            steps.advance(self.job,data,Mock())
        self.assertTrue(worker.bound(self.job,data,data["key"]))
        data["step"]="package"
        with patch.object(steps,"prepare") as prepare:
            self.assertEqual(steps.advance(self.job,data,Mock()),("prepared",0))
            self.assertEqual([m.state["sourceitem"] for m in prepare.call_args.args[0].members],assigned[1:])
        with patch.dict(local["outcomes"][first]["import"],phase="submitted"):
            self.assertFalse(worker.bound(self.job,data,data["key"]))
        for key in assigned[1:]:
            local["outcomes"][key]["import"].update(phase="verified",cleaned="yes")
            local["outcomes"][key].update(outcome="created",written=3)
        data["step"]="done"
        store.record(self.blobs,self.uid,data["key"]).upload_blob(store.encoded(data))
        self.assertFalse(parent.reconcile(self.job,self.progress,self.save))
        self.assertEqual(self.progress["outcomes"][first]["outcome"],"failed")
        self.assertEqual(self.progress["outcomes"][first]["reason"],"IncompleteRevision")
        self.assertEqual(self.progress["outcomes"][first]["sizeMismatchAt"],"version-list")
        self.assertFalse(self.rows[0]["workid"].endswith("/individual"))
        self.assertEqual(sum(r.get("outcome")=="created" for r in self.progress["outcomes"].values()),len(assigned)-1)

    def test_deferred_member_and_publication_errors_survive_final_package_save(self):
        from urllib.error import HTTPError
        self.rows[6:]=[]
        self.job.transfer_limits=dict(download=2,upload=4,trustImport=True)
        data=self.group()
        data["step"]="verify"
        local=data["local"]
        work=local["package"]
        work["ids"]=work["ids"][1:]
        work["deferred"]={"0":"IncompleteRevision"}
        work["import"]=dict(local["outcomes"]["1"]["import"],phase="verified",
                            job=data["key"],importid=str(uuid4()),cleaned="yes")
        for key in work["ids"]:
            local["outcomes"][key]["import"].update(phase="verified",cleaned="yes")
        self.assertTrue(worker.bound(self.job,data,data["key"]))
        self.job.source=Mock()
        blob=store.record(self.blobs,self.uid,data["key"])
        self.job.checkpoint=lambda _:blob.upload_blob(store.encoded(data),overwrite=True)
        def document(job,row,progress):
            key=row["id"]
            if key=="1":
                raise TrialError("HTTP403")
            if key in ("2","5"):
                raise HTTPError("https://example.invalid",404,"missing",{},None)
            progress["outcomes"][key].update(outcome="created",written=3)
        with patch.object(LibraryJob,"document",autospec=True,side_effect=document) as publish,patch.object(
                Package,"submit") as submit:
            data["step"],_=steps.advance(self.job,data,Mock())
            self.assertEqual(data["step"],"done")
            submit.assert_not_called()
            self.assertCountEqual([c.args[1]["id"] for c in publish.call_args_list],work["ids"])
        self.assertEqual(store.read(blob)["local"]["outcomes"],local["outcomes"])
        blob.upload_blob(store.encoded(data),overwrite=True)
        del self.job.checkpoint
        self.assertFalse(parent.reconcile(self.job,self.progress,self.save))
        results=self.job.progress()["outcomes"]
        self.assertEqual({k:v.get("reason") for k,v in results.items() if v["outcome"]=="failed"},
                         {"0":"IncompleteRevision","1":"HTTP403","2":"HTTP404","5":"HTTP404"})
        self.assertEqual(self.save.call_args.kwargs["created"],"2")
        self.assertEqual(self.save.call_args.kwargs["failed"],"4")

    def test_download_errors_outside_known_read_failures_never_shrink_a_package(self):
        data=self.group()
        self.job.source=Mock()
        self.job.source.return_value.collection.return_value=[{"id":"src"}]
        work=data["local"]["package"]
        ids=list(work["ids"])
        with patch.object(steps,"inventory",side_effect=ValueError("Committed staging evidence differs")):
            with self.assertRaisesRegex(ValueError,"staging evidence"):
                steps.advance(self.job,data,Mock())
        self.assertEqual(work["ids"],ids)
        self.assertNotIn("deferred",work)

    def test_incomplete_stream_gets_one_delayed_delivery_before_becoming_a_failure(self):
        self.job.state["parallel"]="1"
        self.job.transfer_limits=dict(download=2,upload=3,trustImport=True)
        data=self.group()
        work=data["local"]["package"]
        keys=list(work["ids"])
        self.job.source=Mock()
        self.job.source.return_value.pressure=worker.SharedPressure(self.job)
        self.job.source.return_value.collection.return_value=[{"id":"src"}]
        seen=[]
        def read(reader,site,drive,item,**kwargs):
            seen.append(item)
            if item in keys[:2] and (seen.count(item)==1 or item==keys[1]):
                raise steps.RevisionSizeMismatch(before_content=False,observation=dict(
                    reason="disconnected",received=0,complete=0,expected=8_300_000))
            if item==keys[0]:
                self.assertEqual(kwargs["current_blocks"].source_start,0)
            if item==keys[2]:
                raise steps.RevisionSizeMismatch(before_content=False,observation=dict(
                    reason="range",received=0,complete=0,expected=8_300_000))
            return dict(siteId=site,driveId=drive,itemId=item,revisions=[dict(label="1.0",bytes=8_300_000)])
        with patch.object(steps,"inventory",side_effect=read),patch.object(Trial,"stage_private"),patch.object(
                Package,"submit") as submit:
            self.assertEqual(steps.advance(self.job,data,Mock()),("download",30))
            self.assertEqual(set(work["pausedReads"]),set(keys[:2]))
            self.assertEqual(work["downloaded"][keys[2]],"IncompleteRevision")
            self.assertNotIn("deferred",work)
            resumed=json.loads(json.dumps(data))
            self.assertTrue(worker.bound(self.job,resumed,resumed["key"]))
            self.assertEqual(steps.advance(self.job,resumed,Mock()),("package",0))
            final=resumed["local"]["package"]
            self.assertNotIn("pausedReads",final)
            self.assertNotIn("downloaded",final)
            self.assertEqual(final["deferred"],{k:"IncompleteRevision" for k in keys[1:3]})
            self.assertEqual(sorted(seen),sorted(keys+keys[:2]))
            submit.assert_not_called()

    def test_soft_pause_resumes_remaining_members_without_reopening_known_read_failures(self):
        self.job.state["parallel"]="1"
        data=self.group()
        work=data["local"]["package"]
        keys=list(work["ids"])
        pressure=worker.SharedPressure(self.job)
        pressure.downloading=True
        self.job.source=Mock()
        self.job.source.return_value.pressure=pressure
        self.job.source.return_value.collection.return_value=[{"id":"src"}]
        seen=[]
        def read(reader,site,drive,item,**kwargs):
            seen.append(item)
            if item==keys[0]:
                raise ValueError("Revision size changed or transfer was incomplete")
            if item==keys[1]:
                pressure.observe(200,{"RateLimit-Limit":"100","RateLimit-Remaining":"18",
                                      "RateLimit-Reset":"13"},"source-info")
            return dict(siteId=site,driveId=drive,itemId=item,revisions=[dict(label="1.0",bytes=3)])
        with patch.object(store,"time",return_value=100),patch.object(steps,"time",return_value=100) as now,patch.object(
                steps,"inventory",side_effect=read),patch.object(Trial,"stage_private"),patch.object(Package,"submit") as submit:
            self.assertEqual(steps.advance(self.job,data,Mock()),("download",14))
            self.assertEqual(seen,keys[:2])
            self.assertEqual(work["ids"],keys)
            self.assertEqual(work["downloaded"],{keys[0]:"IncompleteRevision",keys[1]:"staged"})
            self.assertEqual(store.deadline(self.job),0)
            resumed=json.loads(json.dumps(data))
            self.assertTrue(worker.bound(self.job,resumed,resumed["key"]))
            now.return_value=115
            self.assertEqual(steps.advance(self.job,resumed,Mock()),("package",0))
            self.assertEqual(seen,keys)
            self.assertEqual(resumed["local"]["package"]["deferred"],{keys[0]:"IncompleteRevision"})
            self.assertNotIn("downloaded",resumed["local"]["package"])
            submit.assert_not_called()

    def test_sibling_advisory_only_pauses_download_starts(self):
        with patch.object(worker,"time",return_value=100) as now:
            downloading=worker.SharedPressure(self.job)
            downloading.downloading=True
            uploading=worker.SharedPressure(self.job)
            with patch.object(store,"time",return_value=100):
                store.throttle(self.job,12,"download-pressure")
            now.return_value=103
            downloading.check()
            uploading.check()
            self.assertEqual(downloading.advisory_until,112)
            self.assertEqual(uploading.advisory_until,0)
            self.assertFalse(downloading.status)

    def test_low_download_redirect_headroom_obeys_only_the_source_deadline(self):
        pressure=worker.SharedPressure(self.job)
        pressure.downloading=True
        with patch.object(store,"time",return_value=100),patch.object(worker,"time",return_value=100):
            pressure.observe(302,{"RateLimit-Limit":"1250","RateLimit-Remaining":"245",
                                  "RateLimit-Reset":"21","Location":"private"},"source-content")
            self.assertEqual(store.download_pause(self.job),122)
            self.assertEqual(store.deadline(self.job),0)
            self.assertTrue(worker.source_warning("download",pressure))
            self.assertEqual(pressure.minimum,{"source-content":[245,1250,21]})

    def test_partial_download_warns_siblings_before_the_last_range(self):
        pressure=worker.SharedPressure(self.job)
        pressure.downloading=True
        with patch.object(store,"time",return_value=100),patch.object(worker,"time",return_value=100) as now:
            sibling=worker.SharedPressure(self.job)
            sibling.downloading=True
            pressure.observe(206,{"RateLimit-Limit":"1250","RateLimit-Remaining":"240",
                                  "RateLimit-Reset":"18"},"source-content")
            now.return_value=103
            sibling.check()
            self.assertEqual(pressure.advisory_until,119)
            self.assertEqual(sibling.advisory_until,119)
            self.assertEqual(store.deadline(self.job),0)
            self.assertTrue(worker.source_warning("download",pressure))
            pressure.observe(503,{"Retry-After":"60"},"source-content")
            self.assertFalse(worker.source_warning("download",pressure))

    def test_low_source_quota_pauses_new_downloads_without_blocking_sharepoint(self):
        pressure=Pressure()
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"18"}
        pressure.observe(200,headers,"source-info")
        self.assertTrue(worker.source_warning("download",pressure))
        self.assertTrue(worker.source_warning("verify",pressure))
        self.assertTrue(worker.source_warning("import",pressure))
        self.assertFalse(worker.source_warning("status",pressure))
        pressure.observe(200,headers,"destination-info")
        self.assertFalse(worker.source_warning("download",pressure))
        pressure=Pressure()
        pressure.observe(200,headers,"source-content")
        pressure.observe(429,{"Retry-After":"120"},"source-content")
        self.assertFalse(worker.source_warning("download",pressure))
        with patch.object(store,"time",return_value=100):
            store.throttle(self.job,60,"download-pressure")
            self.assertEqual(store.download_pause(self.job),160)
            self.assertEqual(store.deadline(self.job),0)
            store.throttle(self.job,240)
            self.assertEqual(store.deadline(self.job),340)

    def test_target_warning_waits_before_new_import_but_keeps_acknowledged_polls_active(self):
        data=self.group()
        data.update(step="import")
        key=data["key"]
        work=data["local"]["package"]
        work["import"]=dict(phase="preparing")
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"18","RateLimit-Reset":"27"}
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(_):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def advance(job,current,save):
            if current["step"]=="status":
                return "status",60
            pressure=job.guard.pressure
            pressure.observe(200,headers,"destination-info")
            pressure.observe(201,headers,"destination-write")
            self.assertFalse(worker.publication_warning("import",pressure))
            current["local"]["package"]["import"].update(phase="submitted",importid=str(uuid4()))
            return "status",15
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send"),patch.object(
                steps,"advance",side_effect=advance) as stage,patch.object(worker,"time",return_value=1000) as now,patch.object(
                store,"time",side_effect=now):
            body=(self.uid+"/"+key).encode()
            store.throttle(self.job,21,"publication-pressure")
            worker.consume("import",body)
            stage.assert_not_called()
            self.assertEqual(store.read(blob)["due"],1021)
            now.return_value=1021
            worker.consume("import",body)
            self.assertNotIn("limited",store.read(blob))
            self.assertEqual(store.read(blob)["due"],1036)
            self.assertEqual(store.deadline(self.job),0)
            self.assertEqual(store.deadline(self.job,"publication-pressure"),1049)
            now.return_value=1036
            worker.consume("status",body)
            self.assertEqual(stage.call_count,2)
            self.assertEqual(store.read(blob)["due"],1096)
            for code,category in ((429,"destination-info"),(503,"destination-write"),(403,"destination-info"),
                                  (200,"destination-sharepoint"),(200,"source-info")):
                pressure=worker.SharedPressure(self.job)
                pressure.admitting=True
                pressure.observe(200,headers,"destination-info")
                pressure.observe(code,headers,category)
                self.assertFalse(worker.publication_warning("import",pressure,True))

    def test_expired_preparation_advisory_allows_one_upload_during_backlog(self):
        from pipeline_buffer import active_limit,capacity,release
        data=self.group()
        data.update(step="prepared",preparedAt=900,due=960,limited="quota",attempts=0,error="",
                    pressurecounts={"package-destination-sharepoint-low":1})
        data["local"]["package"]["import"]=dict(phase="preparing")
        for change in (dict(step="import"),dict(step="package"),dict(limited="HTTP429"),
                       dict(pressurestage="package"),dict(due=1001),dict(attempts=1),dict(error="failure"),
                       dict(pressurecounts={"package-destination-sharepoint-low":1,"download-source-info-low":1})):
            self.assertTrue(active_limit(self.job,dict(data,**change),1000))
        self.assertTrue(active_limit(self.job,data,959))
        self.assertFalse(active_limit(self.job,data,960))
        self.assertEqual(data["limited"],"quota")
        blob=store.record(self.blobs,self.uid,data["key"])
        blob.upload_blob(store.encoded(data))
        cursor=dict(importwindow=dict(limit=1,success=0),verifywindow=dict(limit=1,success=0),probeafter=1200)
        done=dict(package={"import":{"phase":"imported"},"ids":[]},outcomes={})
        pending=[dict(step="verify",local=done),dict(step="readback",local=done),data]
        @contextmanager
        def lock(_):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        with patch("pipeline_buffer.time",return_value=1000),patch.object(store,"locked",lock):
            self.assertEqual(capacity(self.job,cursor,pending),1)
            self.assertEqual(cursor["probeafter"],1200)
            with patch.dict(self.job.state,limited="quota"):
                release(self.job,pending,1,1)
                self.assertEqual(data["step"],"prepared")
            release(self.job,pending,1,1)
            self.assertEqual(store.read(blob)["step"],"import")
            self.assertEqual(data["admitted"],1)

    def test_completed_preparation_scopes_only_successful_service_warnings(self):
        data=self.group()
        data.update(step="package")
        key=data["key"]
        data["local"]["package"]["import"]=dict(phase="preparing")
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"18","RateLimit-Reset":"27"}
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(_):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def advance(job,current,save):
            pressure=job.guard.pressure
            pressure.observe(200,headers,"destination-sharepoint")
            pressure.observe(201,{**headers,"RateLimit-Reset":"58"},"destination-sharepoint")
            return "prepared",0
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send"),patch.object(
                steps,"advance",side_effect=advance) as stage,patch.object(worker,"time",return_value=1000) as now,patch.object(
                store,"time",side_effect=now):
            body=(self.uid+"/"+key).encode()
            worker.consume("package",body)
            saved=store.read(blob)
            self.assertTrue(saved["serviceAdvisory"])
            self.assertEqual(saved["step"],"prepared")
            self.assertNotIn("limited",saved)
            self.assertEqual(saved["due"],1059)
            self.assertEqual(store.deadline(self.job),0)
            self.assertEqual(store.download_pause(self.job),0)
            self.assertEqual(store.deadline(self.job,"publication-pressure"),1059)
            self.assertEqual(store.deadline(self.job,"service-pressure"),1059)
            now.return_value=1028
            for step in ("package","status","import","verify"):
                blob.upload_blob(store.encoded(dict(saved,step=step,due=1027)),overwrite=True)
                worker.consume(step,body)
                self.assertEqual(stage.call_count,1)
                self.assertEqual(store.read(blob)["due"],1059)

    def test_no_scoped_pause_for_mixed_or_rejected_or_unfinished_preparation(self):
        data=self.group()
        data.update(step="prepared",due=0)
        state=dict(phase="preparing")
        data["local"]["package"]["import"]=state
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"16"}
        for code,category in ((503,"destination-sharepoint"),(429,"destination-sharepoint"),
                              (403,"destination-sharepoint"),(200,"source-info"),(200,"destination-info")):
            pressure=worker.SharedPressure(self.job)
            pressure.preparing=True
            pressure.observe(200,headers,"destination-sharepoint")
            pressure.observe(code,headers,category)
            self.assertFalse(worker.prepared_service_warning(self.job,data,pressure))
        pressure=worker.SharedPressure(self.job)
        pressure.preparing=True
        pressure.observe(200,headers,"destination-sharepoint")
        for change in (dict(phase="dispatching"),dict(importid="unknown"),dict(partial=True),dict(error="failure")):
            with patch.dict(state,change):
                self.assertFalse(worker.prepared_service_warning(self.job,data,pressure))
        with patch.dict(self.job.state,sync="history"):
            self.assertFalse(worker.prepared_service_warning(self.job,data,pressure))
        self.assertFalse(worker.prepared_service_warning(self.job,dict(data,step="package"),pressure))
        self.assertEqual(store.deadline(self.job,"service-pressure"),0)

    def test_acknowledged_service_advisory_respects_each_reset_and_delays_status(self):
        data=self.group()
        data.update(step="import")
        key=data["key"]
        data["local"]["package"]["import"]=dict(phase="preparing")
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"18","RateLimit-Reset":"27"}
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(_):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def advance(job,current,save):
            if current["step"]=="status":
                return "status",60
            pressure=job.guard.pressure
            pressure.observe(200,headers,"source-info")
            pressure.observe(200,{**headers,"RateLimit-Reset":"81"},"destination-sharepoint")
            current["local"]["package"]["import"].update(phase="submitted",importid=str(uuid4()))
            return "status",15
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send"),patch.object(
                steps,"advance",side_effect=advance) as stage,patch.object(worker,"time",return_value=1000) as now,patch.object(
                store,"time",side_effect=now):
            body=(self.uid+"/"+key).encode()
            worker.consume("import",body)
            saved=store.read(blob)
            self.assertTrue(saved["serviceAdvisory"])
            self.assertNotIn("limited",saved)
            self.assertEqual(saved["due"],1082)
            self.assertEqual(store.deadline(self.job),0)
            self.assertEqual(store.download_pause(self.job),1028)
            self.assertEqual(store.deadline(self.job,"publication-pressure"),1082)
            self.assertEqual(store.deadline(self.job,"service-pressure"),1082)
            # Another package with an earlier status or preparation message
            # must observe the same service reset before making a call.
            now.return_value=1030
            for step in ("package","status"):
                blob.upload_blob(store.encoded(dict(saved,step=step,due=1029)),overwrite=True)
                worker.consume(step,body)
                self.assertEqual(stage.call_count,1)
                self.assertEqual(store.read(blob)["due"],1082)
            now.return_value=1082
            worker.consume("status",body)
            self.assertEqual(stage.call_count,2)
            self.assertEqual(store.read(blob)["due"],1142)

    def test_service_pause_needs_confirmed_admission_and_only_successful_signals(self):
        data=self.group()
        data.update(step="status",due=0)
        state=dict(phase="submitted",importid=str(uuid4()))
        data["local"]["package"]["import"]=state
        headers={"RateLimit-Limit":"100","RateLimit-Remaining":"16"}
        for code,category in ((503,"destination-sharepoint"),(429,"source-info"),(403,"destination-sharepoint"),
                              (200,"other"),(404,"destination-info"),(403,"source-info")):
            pressure=worker.SharedPressure(self.job)
            pressure.admitting=True
            pressure.observe(200,headers,"destination-sharepoint")
            pressure.observe(code,headers,category)
            self.assertFalse(worker.admitted_service_warning(self.job,data,pressure))
        pressure=worker.SharedPressure(self.job)
        pressure.admitting=True
        pressure.observe(200,headers,"destination-sharepoint")
        for change in (dict(phase="dispatching"),dict(importid=None),dict(partial=True),dict(error="ImportErrors")):
            with patch.dict(state,change):
                self.assertFalse(worker.admitted_service_warning(self.job,data,pressure))
        self.assertEqual(store.deadline(self.job,"service-pressure"),0)

    @patch.object(store,"send")
    @patch.object(parent,"time",return_value=1000)
    def test_schedule_a_single_owner_recheck_after_the_actual_recovery_deadline(self,now,send):
        cursor=self.progress["sync"]
        cursor.update(importwindow=dict(limit=1,success=1),verifywindow=dict(limit=2,success=0),probeafter=1018)
        self.job.transfer_limits=dict(download=2,upload=4)
        item=dict(phase="submitted",importid=str(uuid4()))
        active=dict(step="status",local=dict(package={"import":item}))
        pending=[active,dict(step="prepared"),dict(step="prepared")]
        for obj,change in ((self.job.state,dict(sync="history")),(self.job.state,dict(limited="HTTP429")),
                           (vars(self.job),dict(download_paused=True)),(vars(self.job),dict(destination_paused=True)),
                           (cursor,dict(probeafter=1061)),(cursor,dict(probeafter=999)),(item,dict(lastevent="JobError")),
                           (active,dict(polls=4)),(active,dict(step="import")),(item,dict(importid=None)),
                           (self.job.transfer_limits,dict(upload=1)),(pending[1],dict(step="download"))):
            with patch.dict(obj,change):
                parent.schedule_probe(self.job,self.progress,pending)
        send.assert_not_called()
        parent.schedule_probe(self.job,self.progress,pending)
        saved=self.job.progress()
        self.assertEqual(saved["sync"]["scheduledProbe"],1018)
        self.assertEqual(saved["sync"]["importwindow"],dict(limit=1,success=1))
        parent.schedule_probe(self.job,saved,pending)
        send.assert_called_once_with(self.job.credential,self.uid,delay=18)

    @patch.object(store,"send")
    @patch.object(parent,"time",return_value=1000)
    def test_parent_rechecks_a_single_verifier_only_once_near_recovery(self,now,send):
        cursor=self.progress["sync"]
        cursor.update(importwindow=dict(limit=1,success=1),verifywindow=dict(limit=1,success=2),probeafter=951)
        self.job.transfer_limits=dict(download=2,upload=10,trustImport=True)
        def packet(step,phase):
            rows=[dict(id=str(n),path=f"m/{n}.eml",versions=[dict(bytes=1024)]) for n in range(249)]
            state=dict(phase=phase,importid=str(uuid4()),sync="current",versionmode="current",trustImport=True)
            work={"ids":[r["id"] for r in rows],"import":state}
            local=dict(package=work,batch=dict(documents=rows),
                       outcomes={k:{"import":{"phase":phase}} for k in work["ids"]})
            return dict(step=step,local=local,submittedAt=800,terminalObservedAt=900,protectNumbers=True)
        active=packet("status","submitted")
        verify=packet("verify","verified")
        verify["verifyadmitted"]=1
        waiting=packet("readback","imported")
        pending=[active,verify,waiting,dict(step="prepared"),dict(step="prepared")]
        for obj,change in ((self.job.state,dict(sync="history")),(self.job.state,dict(limited="HTTP503")),
                (vars(self.job),dict(download_paused=True)),(vars(self.job),dict(destination_paused=True)),
                (self.job.transfer_limits,dict(trustImport=False)),(cursor,dict(probeafter=909)),
                (cursor,dict(verifyprobeafter=1020)),(cursor,dict(probeafter=1061)),
                (cursor["verifywindow"],dict(limit=2)),(active,dict(polls=4)),(active,dict(protectNumbers=False)),
                (waiting,dict(sectionReadyAt=1010)),(waiting,dict(error="SharedBackoff")),
                (verify,dict(verifyadmitted=2)),(verify["local"]["package"],dict(deferred={"x":"failed"})),
                (waiting["local"]["package"]["import"],dict(partial=True)),(pending[-1],dict(step="download"))):
            with self.subTest(change=change),patch.dict(obj,change):
                parent.schedule_probe(self.job,self.progress,pending)
        send.assert_not_called()
        parent.schedule_probe(self.job,self.progress,pending)
        saved=self.job.progress()
        self.assertEqual(saved["sync"]["scheduledProbe"],951)
        self.assertEqual(saved["sync"]["verifywindow"],dict(limit=1,success=2))
        parent.schedule_probe(self.job,saved,pending)
        send.assert_called_once_with(self.job.credential,self.uid,delay=20)
        send.reset_mock()
        saved["sync"]["probeafter"]=1045
        parent.schedule_probe(self.job,saved,pending)
        send.assert_called_once_with(self.job.credential,self.uid,delay=45)

    def test_range_notice_rechecks_parent_only_between_regular_polls(self):
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",versions=[dict(bytes=3_000_000)])
                      for n in range(180)]
        data=self.group()
        key=data["key"]
        data.update(step="status",protectNumbers=True,stagingOpened=True,due=0)
        work=data["local"]["package"]
        self.assertGreaterEqual(len(work["ids"]),64)
        work["firstNumber"]=1000
        work["import"]=dict(phase="submitted",importid=str(uuid4()),trustImport=True,
                            versionmode="current",lastevent="JobProgress")
        control=self.blobs.get_container_client("spmove-job-"+self.uid)
        control.metadata.update(pipelinestages="prepared,status,prepared",importlimit="3",importactive="1")
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(_):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def poll(job,current,save):
            current.update(serviceClock=dict(JobStart="start"),polls=current.get("polls",0)+1)
            return "status",60
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send") as send, \
                patch.object(steps,"advance",side_effect=poll),patch.object(worker,"time",return_value=1000) as now:
            body=(self.uid+"/"+key).encode()
            worker.consume("status",body)
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args_list[0].args,(self.job.credential,self.uid,key,"status",60))
            self.assertEqual(send.call_args.args,(self.job.credential,self.uid))
            self.assertEqual(send.call_args.kwargs,dict(delay=30))
            saved=store.read(blob)
            self.assertEqual(saved["due"],1060)
            self.assertEqual(saved["rangeReview"],"direct")
            self.assertEqual(saved["local"]["package"]["import"],work["import"])
            send.reset_mock()
            now.return_value=1030
            worker.consume("status",body)
            send.assert_not_called()
            now.return_value=1060
            worker.consume("status",body)
            send.assert_called_once_with(self.job.credential,self.uid,key,"status",60)

    def test_range_notice_needs_a_single_healthy_acknowledgement_and_waiting_work(self):
        state=dict(phase="submitted",importid=str(uuid4()),trustImport=True,versionmode="current",lastevent="JobProgress")
        owner=dict(sync="current",pipelinestages="prepared,status,prepared",importactive="1",importlimit="5")
        clock=dict(JobStart="started")
        work={"import":state,"firstNumber":20,"ids":list(range(64))}
        data=dict(step="status",polls=1,protectNumbers=True,stagingOpened=True,
                  serviceClock=clock,local=dict(package=work))
        self.assertTrue(worker.range_notice(owner,data))
        for obj,change in ((owner,dict(sync="history")),(owner,dict(importactive="2")),(owner,dict(importlimit="1")),
                           (owner,dict(pipelinestages="prepared,status")),(owner,dict(limited="quota")),
                           (owner,dict(pipelinestages="prepared,status,import,prepared")),
                           (data,dict(limited="quota")),(data,dict(polls=2)),(data,dict(protectNumbers=False)),
                           (data,dict(stagingOpened=False)),(data,dict(attempts=1)),(data,dict(pollFault="HTTP500")),
                           (clock,dict(ambiguous=True)),(clock,dict(issue=True)),(clock,dict(JobEnd="end")),
                           (state,dict(importid=None)),(state,dict(lastevent="JobWarning")),(state,dict(partial=True)),
                           (state,dict(trustImport=False)),(work,dict(firstNumber=None)),(work,dict(ids=[1]))):
            with patch.dict(obj,change):
                self.assertFalse(worker.range_notice(owner,data))

    def test_range_notice_after_a_single_generic_warning_needs_confirmed_progress(self):
        state=dict(phase="submitted",importid=str(uuid4()),trustImport=True,versionmode="current",lastevent="JobProgress")
        owner=dict(sync="current",pipelinestages="prepared,status,prepared",importactive="1",importlimit="3")
        clock=dict(JobQueued="queued",JobStart="started",issue=True,earlyIssue=True,notices={"warning+none":1})
        report=dict(event="JobProgress",created=141,received=1000.5)
        work={"import":state,"firstNumber":20,"ids":list(range(249))}
        data=dict(step="status",polls=1,protectNumbers=True,stagingOpened=True,submittedAt=900,lastPollAt=1001,
                  serviceClock=clock,serviceReport=report,local=dict(package=work))
        self.assertTrue(worker.range_notice(owner,data))
        self.assertEqual(clock["notices"],{"warning+none":1})
        for obj,change in ((clock,dict(notices={"warning+none":2})),(clock,dict(notices={"warning+none":1,"error":1})),
                           (clock,dict(notices={"unbound":1})),(clock,dict(notices={"warning+none+file":1})),
                           (clock,dict(earlyIssue=False)),(clock,dict(JobQueued=None)),(clock,dict(ambiguous=True)),
                           (report,dict(retries=1)),(report,dict(sqlWaitMs=10)),(report,dict(event="JobWarning")),
                           (report,dict(created=True)),(report,dict(created=0)),(report,dict(created=250)),
                           (report,dict(received=899)),(report,dict(received=1002)),(report,dict(received=None)),
                           (data,dict(polls=2)),(state,dict(partial=True)),(owner,dict(importactive="2"))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertFalse(worker.range_notice(owner,data))

    def test_first_healthy_poll_can_request_only_a_marked_overlap_recheck(self):
        item=dict(phase="submitted",lastevent="JobProgress",importid=str(uuid4()))
        clock=dict(JobStart="start")
        data=dict(overlapProbe=True,admitted=1,polls=1,serviceClock=clock,local=dict(package={"import":item}))
        self.assertTrue(worker.overlap_notice(data))
        for obj,change in ((item,dict(phase="imported")),(item,dict(lastevent="JobError")),(item,dict(importid=None)),
                           (data,dict(polls=2)),(data,dict(admitted=2)),(data,dict(overlapProbe=False)),
                           (data,dict(limited="quota")),(data,dict(error="SharedBackoff")),
                           (clock,dict(ambiguous=True)),(clock,dict(issue=True)),(clock,dict(JobEnd="end"))):
            with patch.dict(obj,change):
                self.assertFalse(worker.overlap_notice(data))

    def recovery_group(self):
        data=self.group()
        data.update(step="verify",error="HTTP503",limited="HTTP503",attempts=4,pressurestage="verify",
                    publicationPause=dict(status=503,reason="serviceUnavailable"))
        work=data["local"]["package"]
        work["import"]=dict(phase="verified",cleaned="yes",versionmode="current",importid="accepted",trustImport=True)
        n=len(work["ids"])
        size=sum(v["bytes"] for r in data["local"]["batch"]["documents"] for v in r["versions"])
        state=dict(self.job.state,downloadsample="198",pipelinestages="verify,status,verify",
                   diagnostics=json.dumps(dict(packagefiles=[n,1,1],packagebytes=[size,100,100])))
        return data,state,n,size

    def test_expired_unavailable_move_can_only_delay_a_larger_verifier(self):
        data,state,n,size=self.recovery_group()
        def delay(at=202):
            return worker.publication_delay(state,data,200,at)
        self.assertEqual(delay(),60)
        self.assertEqual(delay(199),0)
        self.assertEqual(delay(260),0)
        for obj,change in ((data,dict(step="status")),(data,dict(attempts=0)),(data,dict(pressurestage="import")),
                           (data,dict(error="HTTP429")),(data["publicationPause"],dict(reason="unknown")),
                           (data["local"]["package"]["import"],dict(trustImport=False)),
                           (data["local"]["package"],dict(historyStaging=True)),
                           (state,dict(sync="history")),(state,dict(downloadsample="50")),
                           (state,dict(pipelinestages="verify,readback,prepared")),
                           (state,dict(diagnostics="{")),(state,dict(diagnostics="{}"))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertEqual(delay(),0)
        for files,sizes,extra in (([n,n,n],[size,100,size],0),([n,1,n],[size,100,size+1],0),
                                  ([n,1,n],[size,100,size-1],60),([n,1,1],[size+1,1,1],0),
                                  ([n,1],[size,1,2],0),([n,1,True],[size,100,0],0)):
            with patch.dict(state,diagnostics=json.dumps(dict(packagefiles=files,packagebytes=sizes))):
                self.assertEqual(delay(),extra)
        with patch.dict(state,pipelinestages="verify,verify,verify"):
            state["diagnostics"]=json.dumps(dict(packagefiles=[n,2,1],packagebytes=[size,100,100]))
            self.assertEqual(delay(),120)
            self.assertEqual(delay(320),0)

    def test_delayed_publisher_preserves_attempts_and_obeys_extended_pause(self):
        data,state,_,_=self.recovery_group()
        published=next(iter(data["local"]["outcomes"].values()))
        published.update(outcome="created",written=1)
        self.blobs.get_container_client("spmove-job-"+self.uid).set_container_metadata(state)
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(_):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def consume(at,deadline):
            with patch("pipeline_worker.time",return_value=at),patch.object(
                    store,"deadline",side_effect=lambda job,scope="pressure":deadline if scope=="pressure" else 0):
                worker.consume("verify",(self.uid+"/"+key).encode())
            return store.read(blob)
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(
                store,"send") as send,patch.object(steps,"advance",return_value=("done",0)) as advance:
            waiting=consume(190,200)
            self.assertEqual((waiting["limited"],waiting["due"]),("HTTP503",200))
            paused=consume(205,200)
            self.assertNotIn("limited",paused)
            self.assertEqual(paused["publicationFloor"],1)
            self.assertEqual((paused["step"],paused["publicationRamp"],paused["attempts"],paused["due"]),
                             ("verify",60,4,260))
            send.assert_called_with(self.job.credential,self.uid,key,"verify",55)
            self.assertEqual(consume(255,200)["due"],260)
            self.assertEqual(consume(260,315)["due"],315)
            advance.assert_not_called()
            self.assertEqual(consume(315,315)["step"],"done")
            advance.assert_called_once()
            self.assertEqual(advance.call_args.args[0].state["parallel"],"1")

    def test_expired_backoff_clears_on_progress_but_preserves_new_pressure(self):
        data=self.group()
        data.update(limited="HTTP429",error="HTTP429",attempts=1,due=150,resumeReaders=3)
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(blob):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        def advance(job,current,save):
            self.assertEqual(job.state["parallel"],"1")
            self.assertNotIn("limited",store.read(blob))
            self.assertEqual(store.read(blob)["error"],"")
            self.assertEqual(store.read(blob)["attempts"],1)
            job.guard.pressure.observe(429,{"Retry-After":"240"},"source-content")
            raise TrialError("HTTP429")
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send"),patch.object(store,"download_pause",return_value=0),patch.object(
                steps,"advance",side_effect=advance) as stage,patch("pipeline_worker.time",return_value=180),patch.object(
                store,"deadline",side_effect=[200,200]),patch.object(store,"throttle",return_value=440) as throttle:
            worker.consume("download",(self.uid+"/"+key).encode())
            stage.assert_not_called()
            self.assertEqual(store.read(blob)["limited"],"HTTP429")
            with patch("pipeline_worker.time",return_value=201):
                worker.consume("download",(self.uid+"/"+key).encode())
            self.assertEqual(throttle.call_args.args[1],240)
            self.assertEqual(store.read(blob)["pressurecounts"],{"download-source-content-429":1})
            self.assertEqual(store.read(blob)["limited"],"HTTP429")
            data.update(error="SharedBackoff")
            del data["limited"]
            blob.upload_blob(store.encoded(data),overwrite=True)
            with patch("pipeline_worker.time",return_value=201),patch.object(store,"deadline",return_value=200):
                worker.consume("download",(self.uid+"/"+key).encode())
            self.assertEqual(store.read(blob)["limited"],"HTTP429")

    def test_assign_complementary_download_budgets_once_per_record(self):
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",versions=[dict(bytes=2000)])
                      for n in range(498)]
        self.group()
        with patch.object(store,"send"):
            parent.reconcile(self.job,self.progress,self.save)
        records=[store.read(store.record(self.blobs,self.uid,g["child"])) for g in self.progress["pipeline"]]
        self.assertEqual([d["resumeReaders"] for d in records],[3,1])
        first,second=records
        fresh=dict(local=first["local"])
        parent.reserve_readers(self.job,fresh,[dict(first,step="package"),second])
        self.assertEqual(fresh.pop("resumeReaders"),3)
        for peers in ([dict(step="download")],[first,second],[dict(first,resumeReaders=42)]):
            parent.reserve_readers(self.job,fresh,peers)
            self.assertNotIn("resumeReaders",fresh)
        with patch.dict(self.job.state,sync="history"):
            parent.reserve_readers(self.job,fresh,[])
            self.assertNotIn("resumeReaders",fresh)
        for limit in (1,3,8):
            self.job.transfer_limits={"download":limit}
            parent.reserve_readers(self.job,fresh,[])
            self.assertNotIn("resumeReaders",fresh)

    def test_bound_reader_widths_for_dense_pooled_transfers(self):
        for limit,expected in ((1,[5]),(2,[3,2]),(3,[2,2,1]),(4,[1,1,1,1])):
            self.job.transfer_limits={"download":limit}
            peers=[]
            for _ in range(limit):
                current=dict(step="download",local=dict(package=dict(ids=list(range(249)))))
                parent.reserve_readers(self.job,current,peers)
                peers.append(current)
            self.assertEqual([x["bufferLanes"] for x in peers],expected)
            replacement=dict(step="download",local=peers[0]["local"])
            parent.reserve_readers(self.job,replacement,peers[1:])
            self.assertEqual(replacement["bufferLanes"],expected[0])
        small=dict(local=dict(package=dict(ids=["one"])))
        parent.reserve_readers(self.job,small,[])
        self.assertNotIn("bufferLanes",small)

    def test_one_of_three_dense_downloads_leads_through_resets_and_short_tails(self):
        self.job.transfer_limits=dict(download=3,upload=4,trustImport=True)
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",
                           versions=[dict(bytes=2000)],deltaparent="p",parentcount=747)
                      for n in range(747)]
        self.group()
        with patch.object(store,"send"):
            parent.reconcile(self.job,self.progress,self.save)
        peers=[store.read(store.record(self.blobs,self.uid,g["child"])) for g in self.progress["pipeline"]]
        self.assertEqual([len(d["local"]["package"]["ids"]) for d in peers],[249]*3)
        self.assertEqual([d["bufferLanes"] for d in peers],[3,1,1])
        self.assertEqual([d["resumeReaders"] for d in peers],[3,1,1])
        for done,expected in [(0,3),(1,1),(2,1)]:
            data=dict(local=peers[done]["local"])
            active=peers[:done]+peers[done+1:]
            parent.reserve_readers(self.job,data,active)
            self.assertEqual(data["resumeReaders"],expected)
            self.assertEqual(sum(r["bufferLanes"] for r in active)+data["bufferLanes"],5)
        protected=peers[1]
        self.job.state["parallel"]="6"
        with patch.object(steps,"download",return_value=0) as download:
            self.assertEqual(steps.advance(self.job,protected,Mock()),("package",0))
        self.assertEqual(download.call_args.args[0].lanes,1)
        self.job.state["parallel"]="1"
        with patch.object(steps,"download",return_value=4) as download:
            self.assertEqual(steps.advance(self.job,peers[0],Mock()),("download",4))
        self.assertEqual(download.call_args.args[0].lanes,1)

    def test_preflight_sees_the_actual_largest_fit_instead_of_the_first_page_prefix(self):
        self.job.transfer_limits=dict(download=1,upload=4,trustImport=True)
        self.progress["sync"]["sizechecks"]=dict(xlsx="changed")
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.xlsx",workid=f"0/{n}",etag="tag",
                           versions=[dict(bytes=2000)]) for n in range(300)]
        self.rows[-1]["versions"]=[dict(bytes=200000)]
        with patch.object(parent,"refresh_candidates") as check:
            data=self.group()
        check.assert_called_once()
        keys=[row["id"] for row in check.call_args.args[2]]
        self.assertIn("299",keys)
        self.assertEqual(keys,data["local"]["package"]["ids"])
        self.assertEqual(len(keys),249)

    def test_growth_during_preflight_keeps_the_lead_and_returns_overflow_to_unassigned_work(self):
        self.job.transfer_limits=dict(download=1,upload=4,trustImport=True)
        self.progress["sync"]["sizechecks"]=dict(xlsx="changed")
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.xlsx",workid=f"0/{n}",etag="tag",
                           versions=[dict(bytes=size)]) for n,size in enumerate((1_000_000,248_999_999))]
        def refresh(job,progress,chosen):
            self.assertNotIn("pipeline",progress)
            chosen[0].update(etag="fresh",versions=[dict(bytes=2_000_000)])
        with patch.object(parent,"refresh_candidates",side_effect=refresh):
            data=self.group()
        self.assertEqual(data["local"]["package"]["ids"],["0"])
        self.assertEqual(data["local"]["outcomes"]["0"]["import"]["sourceetag"],"fresh")
        self.assertNotIn("1",self.progress["outcomes"])
        self.assertEqual(len(self.progress["batch"]["documents"]),2)

    def test_paused_first_member_does_not_hold_unrelated_downloads_or_reuse_its_id(self):
        from uuid import UUID,uuid5
        self.job.transfer_limits=dict(download=1,upload=4,trustImport=True)
        self.progress["sync"]["sizechecks"]=dict(xlsx="changed")
        self.rows[:]=self.rows[:3]
        with patch.object(parent,"refresh_candidates",return_value={"0"}):
            data=self.group()
        keys=data["local"]["package"]["ids"]
        self.assertEqual(set(keys),{"1","2"})
        self.assertEqual(data["key"],str(uuid5(UUID(self.uid),"package/0/"+keys[0])))
        self.assertNotIn("0",self.progress["outcomes"])
        self.assertNotIn("0",data["local"]["outcomes"])
        self.assertFalse(vars(self.job).get("preflight_wait"))

    def test_full_source_hold_leaves_the_group_unassigned_until_another_invocation(self):
        self.job.transfer_limits=dict(download=1,upload=4,trustImport=True)
        self.progress["sync"].update(sizechecks=dict(xlsx="changed"),lengthChecks=dict(checked=33,refreshed=5))
        self.rows[:]=[dict(id="f",path="file.xlsx",workid="0/f",etag="original",versions=[dict(bytes=2000)],
                          deltaparent="p",parentcount=1)]
        self.job.download_paused=True
        self.assertFalse(parent.plan(self.job,self.progress,self.rows))
        self.assertTrue(self.job.preflight_wait)
        self.assertNotIn("pipeline",self.progress)
        self.assertNotIn("f",self.progress["outcomes"])
        self.assertNotIn("serial",self.rows[0])
        self.job.__dict__.pop("preflight_wait")
        self.job.download_paused=False
        with patch.object(parent,"refresh_candidates",return_value=set()):
            self.assertTrue(parent.plan(self.job,self.progress,self.rows))
        self.assertEqual(self.progress["pipeline"][0]["ids"],["f"])

    def test_mixed_and_legacy_downloads_do_not_receive_a_second_lead(self):
        self.job.transfer_limits=dict(download=3,upload=4,trustImport=True)
        self.rows[:]=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",
                           versions=[dict(bytes=2000)],deltaparent="p",parentcount=249)
                      for n in range(249)]
        data=self.group()
        first=data["local"]["batch"]["documents"][0]
        initial=data["local"]["outcomes"][first["id"]]["import"]
        for field,values in ((initial,dict(trustImport=False)),(first,dict(omission=True)),
                             (first,dict(versions=[dict(bytes=5*1024*1024)]))):
            with patch.dict(field,values):
                current=dict(local=data["local"])
                parent.reserve_readers(self.job,current,[])
                self.assertNotIn("staggerSmall",current)
                self.assertEqual(current["bufferLanes"],2)
        parent.reserve_readers(self.job,data,[dict(step="download",bufferLanes=2)])
        self.assertEqual(data["bufferLanes"],1)
        for row in data["local"]["batch"]["documents"]:
            row.pop("parentcount")
        self.assertFalse(parent.stagger_small(data,[]))

    def test_download_pause_and_admission_lag_use_existing_package_state_only(self):
        data=dict(due=114,downloadPausedAt=100)
        worker.record_resume(data,122)
        self.assertEqual(data["resumeSeconds"],dict(count=1,held=14,late=8))
        worker.record_resume(data,150)
        self.assertNotIn("downloadPausedAt",data)
        data.update(due=141,downloadPausedAt=140)
        worker.record_resume(data,146)
        self.assertEqual(data["resumeSeconds"],dict(count=2,held=15,late=13))

    def test_active_publication_yields_at_ten_percent_and_rechecks_after_reset(self):
        data=self.group()
        local=data["local"]
        work=local["package"]
        work["import"]=dict(phase="verified",importid=str(uuid4()),trustImport=True)
        self.job.state["parallel"]="3"
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        with patch.object(steps,"time",return_value=100) as now,patch.object(worker,"time",return_value=100),patch.object(
                store,"time",return_value=100):
            low={"RateLimit-Limit":"1250","RateLimit-Reset":"14"}
            pressure.observe(200,dict(low,**{"RateLimit-Remaining":"180"}),"source-info")
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.state["parallel"],"3")
            pressure.observe(200,dict(low,**{"RateLimit-Remaining":"124"}),"source-info")
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.state["parallel"],"1")
            self.assertTrue(work["sourceYielded"])
            self.assertEqual(self.job.resume_publication_at,115)
            now.return_value=116
            steps.recover_publication(self.job,local,pressure)
            self.assertEqual(self.job.state["parallel"],"2")

    def test_source_exhaustion_delays_next_publication_group_only_until_reset(self):
        data=self.group()
        local=data["local"]
        work=local["package"]
        work["import"]=dict(phase="verified",versionmode="current",importid=str(uuid4()),trustImport=True)
        keys=work["ids"]
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        self.job.guard.pressure=pressure
        self.job.state["parallel"]="3"
        self.job.checkpoint=Mock()
        published=[]
        def finish(job,progress,rows,*,source_window):
            # An earlier look-ahead may never be reused across queue invocations.
            if not published:
                source_window["discard"]=True
                pressure.observe(200,{"RateLimit-Limit":"1250","RateLimit-Remaining":"125",
                                      "RateLimit-Reset":"8"},"source-info")
            else:
                self.assertNotIn("discard",source_window)
            for row in rows[:3]:
                self.assertNotIn(row["id"],published)
                progress["outcomes"][row["id"]]["outcome"]="created"
                published.append(row["id"])
            return True
        with patch.object(worker,"time",return_value=100) as now,patch.object(steps,"time",side_effect=now), \
                patch.object(store,"time",side_effect=now),patch("copy_pressure.time",side_effect=now), \
                patch.object(steps,"publish_ready",side_effect=finish):
            self.assertEqual(steps.publish(self.job,local),9)
            self.assertEqual(published,keys[:3])
            self.job.checkpoint.assert_called_once_with(local)
            self.assertEqual(work["sourceQuotaPauses"],1)
            self.assertTrue(worker.source_warning("verify",pressure))
            self.assertEqual(store.download_pause(self.job),109)
            self.assertEqual(store.deadline(self.job),0)
            self.assertEqual(store.deadline(self.job,"publication-pressure"),0)
            now.return_value=109
            self.assertEqual(steps.publish(self.job,local),0)
            self.assertEqual(published,keys)

    def test_verifier_uses_latest_source_reset_even_after_an_earlier_advisory(self):
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        with patch.object(worker,"time",return_value=100) as now,patch.object(store,"time",side_effect=now), \
                patch("copy_pressure.time",side_effect=now):
            headers={"RateLimit-Limit":"1250","RateLimit-Reset":"5"}
            pressure.observe(200,dict(headers,**{"RateLimit-Remaining":"126"}),"source-info")
            self.assertEqual(pressure.advisory_until,106)
            self.assertEqual(pressure.source_yield_until,0)
            now.return_value=102
            pressure.observe(200,dict(headers,**{"RateLimit-Remaining":"73","RateLimit-Reset":"7"}),"source-info")
            self.assertEqual(pressure.source_yield_until,110)
            self.assertEqual(pressure.publish_until,0)
            now.return_value=111
            pressure.observe(200,dict(headers,**{"RateLimit-Remaining":"200"}),"source-info")
            self.assertEqual(pressure.source_yield_until,110)
            pressure.observe(429,{"Retry-After":"60"},"source-info")
            self.assertFalse(worker.source_warning("verify",pressure))
            self.assertEqual(pressure.status,429)
            self.assertEqual(pressure.delay,60)

    def test_scoped_yield_never_suppresses_unrelated_work_or_a_real_rejection(self):
        data=self.group()
        local=data["local"]
        state=dict(phase="verified",versionmode="current",importid=str(uuid4()),trustImport=True)
        local["package"]["import"]=state
        pressure=worker.SharedPressure(self.job)
        pressure.publishing=True
        pressure.source_yield_until=114
        self.job.guard.pressure=pressure
        self.job.checkpoint=Mock()
        with patch.object(steps,"time",return_value=100),patch.object(steps,"publish_ready",return_value=True):
            for change in (dict(partial=True),dict(phase="dispatching"),dict(importid=None),
                           dict(trustImport=False),dict(versionmode="history")):
                with patch.dict(state,change):
                    self.assertEqual(steps.publish(self.job,local),0)
            pressure.publish_until=120
            self.assertEqual(steps.publish(self.job,local),20)
            pressure.publish_until=0
            pressure.status=429
            with patch.object(steps,"publish_ready",side_effect=TrialError("HTTP429")):
                with self.assertRaisesRegex(TrialError,"HTTP429"):
                    steps.publish(self.job,local)

    def test_only_a_recent_expired_source_advisory_uses_paired_readers(self):
        data=self.group()
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        @contextmanager
        def clients(*,stage):
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(_):
            yield Mock(),Mock()
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(
                store,"send"),patch("pipeline_worker.time",return_value=100),patch.object(
                store,"deadline",return_value=0),patch.object(steps,"advance",return_value=("package",0)) as advance:
            for readers,until,expected in [(3,90,"3"),(1,90,"1"),(None,90,"2"),(8,90,"2"),(3,10,"6"),(3,150,None)]:
                advance.reset_mock()
                blob.upload_blob(store.encoded(dict(data,resumeReaders=readers)),overwrite=True)
                with patch.object(store,"download_pause",return_value=until):
                    worker.consume("download",(self.uid+"/"+key).encode())
                if expected is None:
                    advance.assert_not_called()
                else:
                    self.assertEqual(advance.call_args.args[0].state["parallel"],expected)

    def test_only_pressured_source_with_sufficient_prepared_work_defers_new_downloads(self):
        import pipeline_buffer as buffer
        ready=[dict(step="prepared") for _ in range(5)]
        self.assertFalse(buffer.reserve_source_capacity(ready,1))
        ready[0]["pressurecounts"]={"verify-destination-info-429":1}
        self.assertFalse(buffer.reserve_source_capacity(ready,1))
        ready[0]["pressurecounts"]={"download-source-info-low":2}
        self.assertTrue(buffer.reserve_source_capacity(ready,4))
        self.assertFalse(buffer.reserve_source_capacity(ready[:4],4))
        self.assertFalse(buffer.reserve_source_capacity(ready[:2],1))
        ready[0]=dict(step="verify",pressurestage="download")
        self.assertTrue(buffer.reserve_source_capacity(ready,2))
        self.assertFalse(buffer.reserve_source_capacity(ready[1:],2))


class LegacySplitTests(TestCase):
    def setUp(self):
        fixture=PipelineTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.job,self.progress=fixture.job,fixture.progress
        self.rows=fixture.rows
        del self.rows[8:]
        for row in self.rows:
            row.update(workid=row["workid"]+"/serial/split/1")
        self.data=fixture.group()
        self.data.update(step="fallback",error="ValueError")
        self.groupid=self.data["key"]
        self.blob=store.record(fixture.blobs,fixture.uid,self.groupid)
        state=self.data["local"]["outcomes"]["0"]["import"]
        self.data["local"]["package"]["import"]=dict(state,job=self.groupid,phase="preparing")
        self.progress["pipeline"]=[]
        from copy import deepcopy
        self.data=deepcopy(self.data)
        for row in self.rows:
            row.update(workid=row["workid"]+"/serial",serial=True)

    def test_legacy_failed_download_stays_closed_on_refill(self):
        self.blob.upload_blob(store.encoded(self.data))
        self.assertFalse(parent.refill(self.job,self.progress))
        self.assertEqual(self.progress["pipeline"],[])
        self.assertTrue(all(row["serial"] for row in self.rows))
        self.assertEqual(store.read(self.blob)["step"],"fallback")

    def test_reject_ambiguous_dispatch_or_stale_assignment(self):
        from legacy_download import recover
        for target,change in ((self.data,dict(step="import")),(self.data,dict(error="HTTP429")),
                              (self.data["local"]["package"]["import"],dict(importid="accepted")),
                              (self.data["local"]["outcomes"]["3"],dict(publishing=True)),
                              (self.rows[4],dict(etag="changed"))):
            with patch.dict(target,change):
                self.progress["batch"].pop("checkedfallback",None)
                self.blob.upload_blob(store.encoded(self.data),overwrite=True)
                recover(self.job,self.progress)
                self.assertTrue(all(r["serial"] for r in self.rows))


class VerificationProgressTests(TestCase):
    def test_only_selected_verification_members_contribute_and_diagnostics_stay_private(self):
        import pipeline_buffer
        from job_worker import compact_metadata
        from job_summary import verification_counts,flow_pause
        local=dict(package=dict(ids=[1,2,3]),outcomes={
            1:{"import":{"phase":"verified"},"outcome":"created"},
            2:{"import":{"phase":"mismatch"}},
            3:{"import":{"phase":"preparing"}},
            4:{"import":{"phase":"verified"}}})
        values=pipeline_buffer.verification_progress([dict(step="verify",local=local),dict(step="readback",local=local)])
        self.assertEqual(values,[2,3,1])
        state=dict(kind="library",sync="current",verifyprogress=values,pipelinecheck="private",flowpause="source")
        compact_metadata(state)
        self.assertEqual(flow_pause(state),"source")
        self.assertEqual(flow_pause(dict(diagnostics='{"flowpause":"destination"}')),"destination")
        self.assertIsNone(flow_pause(dict(diagnostics='{"flowpause":"private"}')))
        self.assertEqual(verification_counts(state),dict(checked=2,total=3,finished=1))
        for value in ("invalid",'{"verifyprogress":[1,2,3]}','{"verifyprogress":["private",3,1]}'):
            self.assertIsNone(verification_counts(dict(diagnostics=value)))


class SelectedThroughputTests(TestCase):
    @patch("pipeline_buffer.time",return_value=1057)
    def test_expired_signal_between_samples_cannot_bypass_shared_recovery(self,now):
        from copy import deepcopy
        import pipeline_buffer as buffer
        job=SimpleNamespace(state=dict(sync="current"))
        def publisher(n,done):
            outcomes={i:{"import":{"phase":"verified"},"outcome":"created","written":i}
                      for i in range(done)}
            work={"import":dict(phase="verified",importid=str(n)),"ids":list(outcomes)}
            return dict(step="verify",verifyadmitted=n,publicationFloor=49 if n==1 else 0,
                        local=dict(package=work,outcomes=outcomes))
        pending=[publisher(1,105),publisher(2,45),dict(step="readback")]
        before=deepcopy(pending)
        cursor=dict(importwindow=dict(limit=1,success=0),verifywindow=dict(limit=2,success=0),
                    probeafter=979,verifyprobeafter=995)
        self.assertEqual(buffer.capacity(job,cursor,pending,shared_until=1000.2),1)
        self.assertEqual((cursor["verifywindow"]["limit"],cursor["probeafter"]),(1,1301))
        self.assertEqual(pending,before)
        # A later pass keeps the deadline fixed and retains new progress.
        del pending[1]
        cursor["verifywindow"]["success"]=1
        now.return_value=1300
        self.assertEqual(buffer.capacity(job,cursor,pending,shared_until=1000.2),1)
        self.assertEqual(cursor["verifywindow"],dict(limit=1,success=1))
        now.return_value=1301
        buffer.capacity(job,cursor,pending,shared_until=1000.2)
        self.assertEqual(cursor["verifywindow"]["limit"],2)

    @patch("pipeline_buffer.time",return_value=1100)
    def test_shared_recovery_honors_existing_longer_delay_and_blocks_import_growth(self,now):
        import pipeline_buffer as buffer
        job=SimpleNamespace(state=dict(sync="current"))
        cursor=dict(importwindow=dict(limit=5,success=3),verifywindow=dict(limit=3,success=3),probeafter=1550)
        self.assertEqual(buffer.capacity(job,cursor,[],shared_until=1020),1)
        self.assertEqual(cursor["verifywindow"],dict(limit=1,success=0))
        self.assertEqual(cursor["probeafter"],1550)
        self.assertEqual(buffer.capacity(job,cursor,[dict(limited="HTTP503")],shared_until=1020),1)
        self.assertEqual(cursor["probeafter"],1550)

    def test_only_new_creations_after_shared_backoff_can_expand_the_publication_window(self):
        import pipeline_buffer as buffer
        job=SimpleNamespace(state=dict(sync="current"))
        results={i:{"import":{"phase":"verified"}} for i in range(249)}
        work={"import":dict(phase="verified",importid=str(uuid4())),"ids":list(results)}
        active=dict(step="verify",verifyadmitted=1,attempts=2,pressurestage="verify",publicationRamp=60,
                    local=dict(package=work,outcomes=results))
        def width():
            cursor=dict(importwindow=dict(limit=1,success=0),verifywindow=dict(limit=1,success=0),probeafter=1)
            self.assertEqual(buffer.capacity(job,cursor,[active,dict(step="readback")]),1)
            return cursor["verifywindow"]["limit"]
        for i in range(181):
            results[i].update(outcome="created",written=1)
        self.assertEqual(width(),1)
        for bad in (-1,"0",False,250):
            with patch.dict(active,publicationFloor=bad):
                self.assertEqual(width(),1)
        active["publicationFloor"]=buffer.published_count(results)
        self.assertEqual(width(),1)
        for i in range(181,204):
            results[i].update(outcome="created",written=1)
        results[204].update(publishing=True)
        self.assertEqual(width(),1)
        results[204].update(outcome="created",written=1)
        self.assertEqual(width(),2)
        active.update(attempts=0,publicationFloor=buffer.published_count(results))
        self.assertEqual(width(),1)

    def test_only_confirmed_deferred_rows_are_excluded_from_ramp(self):
        import pipeline_buffer as buffer
        job=Mock(state=dict(sync="current"))
        ids=list(range(24))
        results={i:{"import":{"phase":"verified"},"outcome":"created","written":i} for i in ids}
        results[24]={"import":{"phase":"preparing"}}
        work={"import":dict(phase="verified",importid=str(uuid4())),"ids":ids,"deferred":{24:"IncompleteRevision"}}
        local=dict(package=work,outcomes=results,sync=dict(mode="current"),
                   batch=dict(documents=[dict(id=i) for i in range(25)]))
        active=dict(step="verify",verifyadmitted=1,admitted=2,local=local)
        active.update(submittedAt=910,terminalObservedAt=970)
        self.assertFalse(buffer.clean_import(active,1000))
        self.assertTrue(buffer.clean_import(active,1000,submitted_only=True))
        self.assertEqual(buffer.completed_imports([active]),frozenset())
        self.assertTrue(buffer.verified_backlog([active],1))
        cursor=dict(verifywindow=dict(limit=1,success=0))
        self.assertEqual(buffer.capacity(job,cursor,[dict(active,step="done")]),2)
        self.assertEqual(cursor["verifywindow"]["success"],1)
        self.assertNotIn("outcome",results[24])
        for obj,change in ((results[0],dict(outcome="failed")),(results[24],dict(publishing=True)),
                           (work,dict(sampleFailure=True)),(work,dict(deferred={24:"unknown"})),
                           (work["import"],dict(partial=True))):
            with patch.dict(obj,change):
                self.assertFalse(buffer.verified_backlog([active],1))
                self.assertFalse(buffer.clean_import(active,1000,submitted_only=True))
                self.assertEqual(buffer.capacity(job,{},[dict(active,step="done")]),1)


class AdmissionOrderTests(TestCase):
    def setUp(self):
        self.job=Mock(state={"sync":"current"})
        self.small=self.work("prepared",50)
        self.large=self.work("prepared",1,1_908_647_936)
        self.other=self.work("prepared",1,805_037_908)
        self.busy=self.work("verify",100)

    def work(self,stage,count,size=1024):
        ids=[str(i) for i in range(count)]
        rows=[dict(id=k,versions=[dict(bytes=size)]) for k in ids]
        package={"ids":ids,"import":{"phase":"preparing" if stage=="prepared" else "imported"}}
        return dict(step=stage,key=str(uuid4()),local=dict(package=package,batch=dict(documents=rows),
                                                         outcomes={k:{} for k in ids}))

    @patch("pipeline_buffer.time",return_value=1000)
    def test_long_acknowledgements_keep_their_slots_during_one_post_cooldown_probe(self,clock):
        from pipeline_buffer import capacity
        self.job.transfer_limits=dict(download=2,upload=5,trustImport=True)
        active=[self.work("status",1),self.work("status",5),self.work("status",1)]
        for i,data in enumerate(active):
            service=dict(JobQueued="queued")
            label="JobQueued+present0of1"
            if i==1:
                service.update(JobStart="started",issue=True,notices={"warning+none":1})
                label="JobProgress+JobQueued+JobStart+JobWarning+present2of5"
            data.update(submittedAt=100,polls=15,lastPollAt=950,diagnosis=label,statusReview=label,
                        serviceClock=service)
            data["local"]["package"]["import"].update(phase="submitted",importid=str(uuid4()),
                trustImport=True,versionmode="current",lastevent="JobProgress" if i==1 else "JobQueued")
        peers=[*active,self.small,self.large]
        def limits(items=peers,**changes):
            cursor=dict(importwindow=dict(limit=1,success=0),probeafter=999,largesuccess=1,
                        withheldImports={"previous":{}})
            cursor.update(changes)
            return capacity(self.job,cursor,items)
        self.assertEqual(limits(),4)
        self.assertEqual(limits([active[0],self.small,self.large]),2)
        self.assertEqual(limits(peers[:-1]),1)
        for stage in ("uncertain","readback","verify","import","fallback"):
            self.assertEqual(limits([*peers,self.work(stage,1)]),1)
        for change in (dict(probeafter=1001),dict(verifyprobeafter=1001),dict(largesuccess=0),
                       dict(withheldImports={"a":{},"b":{}})):
            self.assertEqual(limits(**change),1)
        for field in ("destination_paused","download_paused"):
            with patch.dict(vars(self.job),{field:True}):
                self.assertEqual(limits(),1)
        for obj,changes in ((self.job.transfer_limits,[dict(upload=3),dict(trustImport=False)]),
                            (active[0],[dict(lastPollAt=910),dict(submittedAt=101),dict(polls=14),
                                        dict(statusReview="JobEnd"),dict(pollFault="HTTP500"),
                                        dict(limited="HTTP429"),dict(error="SharedBackoff")]),
                            (active[1]["serviceClock"],[dict(ambiguous=True),dict(JobEnd="ended"),
                                                       dict(notices={"error":1})]),
                            (active[1]["local"]["package"]["import"],[dict(lastevent="JobError"),
                                dict(importid=active[0]["local"]["package"]["import"]["importid"]),
                                dict(partial=True),dict(phase="dispatching")])):
            for change in changes:
                with patch.dict(obj,change):
                    self.assertEqual(limits(),1,change)

    def test_only_one_large_import_moves_ahead_of_small_packages(self):
        from pipeline_buffer import admission_order
        waiting=self.work("readback",5)
        pending=[self.small,self.large,self.other,self.busy,waiting]
        self.assertEqual(admission_order(self.job,pending),[waiting,self.large,self.small,self.other,self.busy])
        self.assertIs(pending[0],self.small)
        self.busy["step"]="readback"
        self.assertEqual(admission_order(self.job,pending),[self.busy,waiting,self.large,self.small,self.other])
        self.busy["step"]="verify"
        for stage in ("import","status","readback","verify"):
            self.large["step"]=stage
            self.assertEqual(admission_order(self.job,pending),sorted(pending,key=lambda d:d["step"]!="readback"))

    @patch("pipeline_buffer.time",return_value=1000)
    def test_full_low_item_package_can_overlap_busy_publication_without_starving_small_files(self,clock):
        from pipeline_buffer import admission_order
        first=self.work("prepared",24,10_000_000)
        second=self.work("prepared",12,20_000_000)
        self.small["due"]=821
        pending=[self.small,first,second,self.busy]
        self.assertEqual(admission_order(self.job,pending),[first,self.small,second,self.busy])
        first["step"]="status"
        self.assertEqual(admission_order(self.job,pending),pending)
        first["step"]="prepared"
        clock.return_value=1001
        self.assertEqual(admission_order(self.job,pending),pending)
        for ordinary in (self.work("prepared",33,7_000_000),self.work("prepared",10,22_499_999)):
            self.small["due"]=990
            normal=[self.small,ordinary,self.busy]
            self.assertEqual(admission_order(self.job,normal),normal)

    def test_fifo_without_busy_verifier_or_when_limited(self):
        from pipeline_buffer import admission_order
        pending=[self.small,self.large,self.busy]
        for state in (dict(sync="history"),dict(sync="changes"),dict(sync="current",limited="quota")):
            self.job.state=state
            self.assertEqual(admission_order(self.job,pending),pending)
        self.job.state={"sync":"current"}
        self.assertEqual(admission_order(self.job,pending[:2]),pending[:2])
        self.busy["error"]="SharedBackoff"
        self.assertEqual(admission_order(self.job,pending),pending)
        del self.busy["error"]
        for result in list(self.busy["local"]["outcomes"].values())[:69]:
            result["outcome"]="created"
        self.assertEqual(admission_order(self.job,pending),pending)

    def test_waiting_imports_use_terminal_observation_order_across_different_package_sizes(self):
        from pipeline_buffer import admission_order
        last=self.work("readback",249)
        first=self.work("readback",1,253_403_254)
        middle=self.work("readback",118)
        legacy=self.work("readback",2)
        first["terminalObservedAt"]=110
        middle["terminalObservedAt"]=400
        last["terminalObservedAt"]=650
        pending=[last,self.small,middle,first,legacy]
        self.assertEqual(admission_order(self.job,pending),[legacy,first,middle,last,self.small])
        first["terminalObservedAt"]=750
        self.assertEqual(admission_order(self.job,pending),[legacy,middle,last,first,self.small])

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    @patch("pipeline_buffer.time",return_value=1000)
    def test_one_overlap_after_half_of_a_full_verification_window_has_published(self,clock):
        from pipeline_buffer import release
        self.job.blobs=Blobs()
        self.job.job=str(uuid4())
        active=self.work("status",100)
        active_state=active["local"]["package"]["import"]
        active_state.update(phase="submitted",importid=str(uuid4()))
        checks=[self.work(stage,100) for stage in ["verify"]*3+["readback"]*3]
        for data in checks:
            data.update(submittedAt=800,terminalObservedAt=950)
            data["local"]["package"]["import"].update(importid=str(uuid4()))
            if data["step"]=="verify":
                data["local"]["package"]["import"]["phase"]="verified"
                for n,item in enumerate(data["local"]["outcomes"].values()):
                    item["import"]=dict(phase="verified")
                    if n<50:
                        item.update(outcome="created",written=1024)
        pending=[active,*checks,self.small,self.other]
        for data in pending:
            store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(data))
        def verify_held(entries=pending,limit=4):
            release(self.job,entries,limit,3)
            self.assertEqual(self.small["step"],"prepared")
            self.assertEqual(self.other["step"],"prepared")
        verify_held(limit=1)
        verify_held([*pending,self.work("readback",3)])
        verify_held([*pending,*[self.work("download",1) for _ in range(6)]])
        first=checks[0]["local"]["outcomes"]["0"]
        for record,change in ((self.job.state,dict(sync="history")),(active_state,dict(importid=None)),
                              (active,dict(polls=4)),(active_state,dict(lastevent="JobError")),
                              (checks[0],dict(due=1010)),(checks[1],dict(limited="quota")),
                              (checks[2],dict(error="SharedBackoff")),(first,dict(outcome=None)),
                              (first,dict(outcome="failed")),(first["import"],dict(phase="preparing")),
                              (checks[4]["local"]["package"]["import"],dict(partial=True))):
            with patch.dict(record,change):
                verify_held()
        with patch.object(store,"deadline",return_value=1050) as deadline:
            verify_held()
            deadline.assert_called_once_with(self.job,"publication-pressure")
        release(self.job,pending,4,3)
        self.assertEqual(sum(d["step"]=="import" for d in pending),1)
        self.assertEqual(next(d["admitted"] for d in pending if d["step"]=="import"),2)
        release(self.job,pending,4,3)
        self.assertEqual(sum(d["step"]=="prepared" for d in pending),1)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    @patch("pipeline_buffer.time",return_value=1000)
    def test_four_waiting_need_two_thirds_published_and_a_recent_service_observation(self,clock):
        from pipeline_buffer import release
        self.job.blobs=Blobs()
        self.job.job=str(uuid4())
        active=self.work("status",100)
        active.update(polls=1,lastPollAt=980,serviceClock=dict(JobStart="start"))
        active_state=active["local"]["package"]["import"]
        active_state.update(phase="submitted",importid=str(uuid4()),lastevent="JobProgress")
        checks=[self.work(stage,99) for stage in ["verify"]*3+["readback"]*4]
        for data in checks:
            data.update(submittedAt=800,terminalObservedAt=950)
            data["local"]["package"]["import"].update(importid=str(uuid4()))
            if data["step"]=="verify":
                data["local"]["package"]["import"]["phase"]="verified"
                for n,item in enumerate(data["local"]["outcomes"].values()):
                    item["import"]=dict(phase="verified")
                    if n<66:
                        item.update(outcome="created",written=1024)
        pending=[active,*checks,self.small,self.other]
        for data in pending:
            store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(data))
        first=checks[0]["local"]["outcomes"]["0"]
        for record,change in ((active,dict(lastPollAt=910)),(active_state,dict(lastevent="JobQueued")),
                              (active["serviceClock"],dict(ambiguous=True)),(active_state,dict(partial=True)),
                              (active["serviceClock"],dict(JobEnd="end")),(first,dict(outcome=None))):
            with patch.dict(record,change):
                release(self.job,pending,4,3)
                self.assertEqual(self.small["step"],"prepared")
                self.assertEqual(self.other["step"],"prepared")
        release(self.job,[*pending,self.work("readback",3)],4,3)
        self.assertEqual(self.small["step"],"prepared")
        self.assertEqual(self.other["step"],"prepared")
        release(self.job,pending,4,3)
        self.assertEqual(sum(d["step"]=="import" for d in pending),1)
        self.assertEqual(next(d["admitted"] for d in pending if d["step"]=="import"),2)

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_one_submission_survives_backlog_but_respects_pressure_and_ceiling(self):
        from pipeline_buffer import release
        self.job.blobs=Blobs()
        self.job.job=str(uuid4())
        pending=[self.small,self.large,self.other,self.busy]
        for data in pending:
            store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(data))
        backlog=pending+[self.work("readback",3)]
        with patch.dict(self.job.state,limited="quota"):
            release(self.job,backlog,1,1)
        self.assertEqual(self.large["step"],"prepared")
        release(self.job,backlog,4,1)
        self.assertEqual(self.large["step"],"import")
        self.assertEqual(self.small["step"],"prepared")
        release(self.job,pending,1,1)
        self.assertEqual(self.small["step"],"prepared")
        self.assertEqual(self.other["step"],"prepared")
