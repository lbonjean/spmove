from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch, Mock
from uuid import uuid4

import pipeline_parent as parent
import pipeline_steps as steps
import pipeline_store as store
import pipeline_worker as worker
from copy_pressure import Pressure
from library_job import LibraryJob,claim_destination
from library_package import Package
from library_sync import start
from test_library_copy import Blobs
from trial_import import TrialError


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
        self.rows=[dict(id=str(n),path=f"file-{n}.txt",workid=f"0/{n}",etag="tag",versions=[dict(bytes=3)])
                   for n in range(60)]
        self.progress=dict(sync=start(self.job),outcomes={},folders={"":{"id":"root"}},warnings={},
                           batch=dict(documents=self.rows,folders=[],removed=[]))
        self.blobs.create_container("spmove-job-"+self.uid,metadata=state)
        claim_destination(self.blobs,state)
        self.save=Mock()

    def group(self):
        self.assertTrue(parent.plan(self.job,self.progress,self.rows))
        return parent.initial(self.job,self.progress,self.progress["pipeline"][0])

    def test_isolated_members_and_recover_missing_notification_before_merging(self):
        self.group()
        plans=self.progress["pipeline"]
        self.assertEqual(len(plans),2)
        self.assertTrue(set(plans[0]["ids"]).isdisjoint(plans[1]["ids"]))
        self.assertIn("pipeline",self.job.progress())
        with patch.object(store,"send") as send:
            for _ in range(2):
                self.assertTrue(parent.reconcile(self.job,self.progress,self.save))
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

    def test_never_handoff_pending_or_existing_target(self):
        self.progress["package"]={}
        self.assertFalse(parent.plan(self.job,self.progress,self.rows))
        del self.progress["package"]
        self.job.optional_item.return_value={"id":"existing"}
        self.assertFalse(parent.plan(self.job,self.progress,self.rows))
        self.assertEqual(self.progress["outcomes"],{})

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
            self.assertEqual(steps.advance(self.job,data,Mock()),("verify",60))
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
            self.assertEqual(steps.advance(self.job,data,Mock()),("verify",0))
            self.assertIn("nextToken=7",poll.call_args.args[1])
            read.assert_not_called()
        self.assertEqual(data["polls"],2)

    def test_delayed_queue_only_contains_ids(self):
        data=self.group()
        with patch.dict("os.environ",AzureWebJobsStorage__accountName="example"),patch.object(store,"QueueClient") as queue:
            store.send(self.job.credential,self.uid,data["key"],"status",15.2)
            queue.return_value.__enter__.return_value.send_message.assert_called_once_with(
                self.uid+"/"+data["key"],visibility_timeout=16)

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

    def test_duplicate_delivery_cannot_advance_twice(self):
        data=self.group()
        key=data["key"]
        blob=store.record(self.blobs,self.uid,key)
        blob.upload_blob(store.encoded(data))
        @contextmanager
        def clients():
            yield self.blobs,self.job.credential
        @contextmanager
        def lock(blob):
            yield Mock(),lambda value: blob.upload_blob(store.encoded(value),overwrite=True)
        with patch("job_worker.clients",clients),patch.object(store,"locked",lock),patch.object(store,"send") as send,patch.object(
                steps,"advance",return_value=("package",0)) as advance:
            for _ in range(2):
                worker.consume("download",(self.uid+"/"+key).encode())
            advance.assert_called_once()
            send.assert_called_once()
            self.assertEqual(store.read(blob)["step"],"package")

    def test_sibling_throttle_interrupts_an_active_stage(self):
        with patch("pipeline_worker.time",return_value=100):
            pressure=worker.SharedPressure(self.job)
        with patch("pipeline_worker.time",return_value=104),patch.object(store,"deadline",return_value=220):
            from urllib.error import HTTPError
            with self.assertRaises(HTTPError):
                pressure.check()
            self.assertGreaterEqual(pressure.delay,116)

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
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",15))
            self.assertEqual(steps.advance(self.job,data,Mock()),("status",15))
            self.assertEqual(data["local"]["package"]["import"]["importid"],uid)
            post.assert_called_once()
            sleep.assert_not_called()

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
        package.request.side_effect=[{"Logs":[dict(Event="JobWarning",Message="user confidential@private.invalid https://example.com") ]},
                                     {"value":[]}]
        self.assertEqual(steps.diagnose_wait(package),"JobWarning+present0of0+user")
        for call in package.request.call_args_list:
            self.assertEqual(len(call.args),2)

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

    def test_equal_basenames_are_separated_without_cutting_the_package_short(self):
        for index,row in enumerate(self.rows):
            row["path"]=str(index%2)+"/"+str(index//2)+".txt"
        self.progress["folders"]={key:dict(id=key) for key in ("0","1")}
        self.group()
        first,second=self.progress["pipeline"]
        self.assertEqual(first["ids"],[str(n) for n in range(0,60,2)])
        self.assertEqual(second["ids"],[str(n) for n in range(1,60,2)])
