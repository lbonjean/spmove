from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

import pipeline_parent as parent
import pipeline_store as store
import pipeline_worker as worker
from staging_allocation import Admission


class RangeReviewTests(TestCase):
    def setUp(self):
        self.owner=dict(sync="current",importlimit="3",importactive="1",pipelinestages="status,prepared")
        self.state=dict(phase="submitted",importid=str(uuid4()),trustImport=True,
                        versionmode="current",lastevent="JobProgress")
        self.clock=dict(JobQueued="queued",JobStart="started",issue=True,
                        earlyIssue=True,notices={"warning+none":1})
        self.report=dict(event="JobProgress",created=191,received=1000.5)
        self.work={"import":self.state,"firstNumber":20,"ids":list(range(249))}
        self.data=dict(key=str(uuid4()),step="status",polls=1,due=1061,protectNumbers=True,
                       stagingOpened=True,submittedAt=900,lastPollAt=1001,serviceClock=self.clock,
                       serviceReport=self.report,local=dict(package=self.work))
        self.pending=[self.data,dict(step="prepared")]
        self.job=SimpleNamespace(state=dict(sync="current"),transfer_limits=dict(trustImport=True,upload=3),
                                 defer_folders=True,observed_list_id=210,credential=object(),job=str(uuid4()),
                                 checkpoint=Mock())
        self.progress={"sync":{}}

    def plan(self):
        return worker.plan_range_review(self.owner,self.data)

    def schedule(self,limit=3):
        parent.schedule_range_review(self.job,self.progress,self.pending,limit,2)

    def test_one_prepared_peer_requires_a_recent_positive_majority(self):
        for obj,change in ((self.report,dict(created=124)),(self.report,dict(received=995)),
                           (self.report,dict(created=250)),(self.report,dict(retries=1)),
                           (self.report,dict(sqlWaitMs=1)),(self.clock,dict(earlyIssue=False)),
                           (self.clock,dict(JobQueued=None)),(self.clock,dict(notices={"warning+none":2})),
                           (self.data,dict(limited="quota")),(self.owner,dict(pipelinestages="status")),
                           (self.owner,dict(pipelinestages="status,prepared,readback,readback,readback")),
                           (self.state,dict(versionmode="all")),(self.data,dict(pollFault="HTTP500"))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertIsNone(self.plan())
                self.assertNotIn("rangeReview",self.data)
        self.report["created"]=125
        before=deepcopy(self.data)
        self.assertEqual(self.plan(),30)
        self.assertEqual(self.data,dict(before,rangeReview="direct"))
        self.data.update(polls=2,firstStatusDelay=15)
        self.assertIsNone(self.plan())

    def test_second_check_only_after_short_first_poll_and_without_prior_notice(self):
        self.clock.clear()
        self.clock.update(JobStart="start",JobQueued="queued")
        self.data.update(polls=2)
        self.owner.update(pipelinestages="prepared,status,prepared")
        for change in (dict(firstStatusDelay=68),dict(firstStatusDelay=95),dict(firstStatusDelay=15,polls=3),
                       dict(firstStatusDelay=15,rangeReview="pending"),dict(firstStatusDelay=15,attempts=1)):
            with self.subTest(change=change),patch.dict(self.data,change):
                self.assertIsNone(self.plan())
        self.data["firstStatusDelay"]=15
        with patch.dict(self.report,received=994):
            self.assertIsNone(self.plan())
        self.assertEqual(self.plan(),30)
        self.assertIsNone(self.plan())

    def test_overlap_wakeup_wins_but_ineligible_early_poll_leaves_later_chance(self):
        self.data.update(firstStatusDelay=15,overlapProbe=True,admitted=1)
        with patch.dict(self.clock,issue=False),patch.dict(self.data):
            self.assertTrue(worker.overlap_notice(self.data))
            self.assertIsNone(self.plan())
            self.assertEqual(self.data["rangeReview"],"overlap")
            self.data["polls"]=2
            self.assertIsNone(self.plan())
        with patch.dict(self.report,created=0):
            self.assertFalse(worker.overlap_notice(self.data))
            self.assertIsNone(self.plan())
            self.assertNotIn("rangeReview",self.data)
        self.data["polls"]=2
        self.assertEqual(self.plan(),30)

    def test_simultaneous_status_workers_can_only_mark_a_possible_review(self):
        self.owner.update(importactive="2",pipelinestages="status,status,prepared")
        for obj,change in ((self.owner,dict(importlimit="1")),(self.owner,dict(importactive="11")),
                           (self.data,dict(polls=2,firstStatusDelay=15)),(self.state,dict(trustImport=False)),
                           (self.owner,dict(sync="history")),(self.owner,dict(limited="quota")),
                           (self.report,dict(created=124))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertIsNone(self.plan())
                self.assertNotIn("rangeReview",self.data)
        before=deepcopy(self.data)
        self.assertIsNone(self.plan())
        self.assertEqual(self.data,dict(before,rangeReview="pending"))
        self.owner.update(importactive="1",pipelinestages="status,prepared")
        self.assertIsNone(self.plan())

    @patch.object(store,"send")
    @patch.object(parent,"time",return_value=1011)
    def test_lease_holder_can_recheck_only_a_single_live_partial_range(self,now,send):
        self.schedule()
        self.data["rangeReview"]="pending"
        self.schedule(limit=1)
        for obj,change in ((vars(self.job),dict(observed_list_id=19)),(vars(self.job),dict(observed_list_id=268)),
                           (vars(self.job),dict(observed_list_id=None)),(vars(self.job),dict(defer_folders=False)),
                           (vars(self.job),dict(destination_paused=True)),(vars(self.job),dict(download_paused=True)),
                           (self.job.transfer_limits,dict(upload=1)),(self.job.transfer_limits,dict(trustImport=False)),
                           (self.job.state,dict(limited="quota")),(self.job.state,dict(sync="history")),
                           (self.pending[1],dict(step="download")),(self.pending[1],dict(error="SharedBackoff")),
                           (self.data,dict(polls=2)),(self.clock,dict(ambiguous=True)),(self.report,dict(created=0)),
                           (self.data,dict(due=1025)),(self.data,dict(due=1072))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.schedule()
        for more in ([dict(step="status")],[dict(step="import")],
                     [dict(step="readback",local=dict(package={}))]*2):
            with patch.object(self,"pending",self.pending+more):
                self.schedule()
        now.return_value=1045
        self.schedule()
        now.return_value=1011
        self.job.checkpoint.assert_not_called()
        send.assert_not_called()
        before=deepcopy(self.pending)
        self.schedule()
        self.schedule()
        self.assertEqual(self.pending,before)
        self.assertEqual(self.progress,{"sync":dict(rangeReviewed=self.data["key"])})
        self.job.checkpoint.assert_called_once_with(self.progress)
        send.assert_called_once_with(self.job.credential,self.job.job,delay=20)


class MailReviewTests(TestCase):
    def setUp(self):
        self.job=SimpleNamespace(state=dict(sync="current",destdrive="drive"),
                                 transfer_limits=dict(trustImport=True,upload=6),
                                 defer_folders=True,observed_list_id=207,credential=object(),job=str(uuid4()),
                                 checkpoint=Mock(),request=Mock())
        self.progress={"sync":{}}
        self.current=self.group(100,1000)
        self.ready=self.group(400)
        self.pending=[self.current,self.ready]
        self.send=self.enterContext(patch.object(store,"send"))
        self.now=self.enterContext(patch.object(parent,"time",return_value=1045))

    def group(self,first,accepted=None):
        ids=[str(i) for i in range(first,first+228)]
        docs=[dict(id=k,path=k+".eml",versions=[dict(bytes=200)]) for k in ids]
        state=dict(sync="current",versionmode="current",trustImport=True,phase="preparing")
        work={"ids":ids,"import":state}
        local=dict(package=work,batch=dict(documents=docs),outcomes={k:{"import":dict(state)} for k in ids})
        data=dict(key=str(uuid4()),step="prepared",preparedAt=950,protectNumbers=True,local=local)
        if accepted:
            data.update(step="status",stagingOpened=True,submittedAt=accepted,due=accepted+82,firstStatusDelay=82)
            work.update(firstNumber=first,folderReady=True)
            state.update(phase="submitted",importid=str(uuid4()))
        return data

    def schedule(self,limit=6):
        parent.schedule_range_review(self.job,self.progress,self.pending,limit,2)

    def test_once_per_latest_ack_only_parent_id_no_status_or_capacity_change(self):
        self.pending.append(self.group(700,1004))
        before=deepcopy(self.pending)
        self.schedule()
        self.schedule()
        self.pending.pop()
        self.schedule()
        self.job.checkpoint.assert_called_once_with(self.progress)
        self.send.assert_called_once_with(self.job.credential,self.job.job,delay=27)
        self.assertEqual(self.pending,before[:2])
        self.assertEqual(self.progress,{"sync":dict(mailReviewAfter=1004,mailReviews=1)})
        self.job.request.assert_not_called()

    def test_next_lease_must_still_observe_the_entire_range(self):
        self.schedule()
        del self.job.observed_list_id
        self.job.request.side_effect=[dict(id=str(uuid4())),dict(value=[dict(Id=326)])]
        self.job.site="https://target.invalid"
        self.assertFalse(Admission(self.job,self.pending).allow())
        self.assertEqual(self.job.request.call_count,2)
        self.assertEqual(self.ready["step"],"prepared")
        self.assertTrue(self.job.defer_folders)

    def test_current_incomplete_range_and_idle_capacity_required(self):
        work=self.current["local"]["package"]
        other=self.ready["local"]["package"]
        for obj,change in ((self.job.state,dict(sync="history")),(self.job.state,dict(limited="quota")),
                 (self.job.transfer_limits,dict(upload=1)),(self.job.transfer_limits,dict(trustImport=False)),
                 (vars(self.job),dict(download_paused=True)),(vars(self.job),dict(destination_paused=True)),
                 (vars(self.job),dict(observed_list_id=99)),(vars(self.job),dict(observed_list_id=327)),
                 (vars(self.job),dict(defer_folders=False)),(vars(self.job),dict(observed_list_id=None)),
                 (work,dict(firstNumber=0)),(work,dict(folderReady=False)),(work,dict(highestFirst=True)),
                 (work["import"],dict(phase="dispatching")),(work["import"],dict(partial=True)),
                 (work["import"],dict(importid="")),(self.current,dict(submittedAt=None)),
                 (self.current,dict(protectNumbers=False)),(self.current,dict(polls=1)),
                 (self.current,dict(overlapProbe=True)),(self.current,dict(rangeReview="direct")),
                 (self.current,dict(firstStatusDelay=68)),(self.current,dict(due=1073)),
                 (self.current,dict(stagingOpened=False)),(self.current,dict(attempts=1)),
                 (self.current,dict(pollFault="HTTP500")),(self.current,dict(reservedPeer="other")),
                 (self.ready,dict(limited=True)),(self.ready,dict(step="package")),
                 (self.ready,dict(error="SharedBackoff")),(other,dict(parentPending=True)),
                 (other,dict(deferred={"400":"reason"})),(other,dict(historyStaging=True)),
                 (self.progress["sync"],dict(mailReviewAfter=1000))):
            with self.subTest(field=change),patch.dict(obj,change):
                self.schedule()
        for extra in ([dict(step="import")],[dict(step="uncertain")],[dict(step="readback")]*2,
                      [self.group(k,1000) for k in (700,1000,1300)]):
            with patch.object(self,"pending",self.pending+extra):
                self.schedule()
        self.schedule(limit=1)
        for instant in (1019,1066):
            self.now.return_value=instant
            self.schedule()
        self.job.checkpoint.assert_not_called()
        self.send.assert_not_called()

    def test_checkpoint_failure_never_enqueues_and_missed_hint_does_not_repeat(self):
        self.job.checkpoint.side_effect=RuntimeError("lease")
        with self.assertRaises(RuntimeError):
            self.schedule()
        self.send.assert_not_called()
        self.progress={"sync":{}}
        self.job.checkpoint.side_effect=None
        self.send.side_effect=parent.AzureError("unavailable")
        self.schedule()
        self.schedule()
        self.send.assert_called_once()
        self.assertEqual(self.current["due"],1082)

    def test_slow_checkpoint_leaves_urgent_poll_to_the_existing_worker(self):
        self.now.side_effect=[1045,1069]
        self.schedule()
        self.job.checkpoint.assert_called_once()
        self.send.assert_not_called()
