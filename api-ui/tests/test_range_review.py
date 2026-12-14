from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

import pipeline_parent as parent
import pipeline_store as store
import pipeline_worker as worker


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
