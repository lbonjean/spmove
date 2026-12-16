import unittest
from copy import deepcopy
from time import time
from unittest.mock import Mock, patch
from uuid import uuid4

import download_ahead as ahead
import pipeline_buffer as buffer
import pipeline_parent as parent
import pipeline_steps as steps
import pipeline_store as store
import pipeline_worker as worker
from library_job import LibraryJob
from library_sync import start
from test_library_copy import Blobs
from document_import import ImportFailure


@patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
class PrivateDownloadTests(unittest.TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",sync="current",
                   versionmode="current",sourcetenant="a",desttenant="b",sourcedrive="src",destdrive="dst",
                   sourcesite="srcsite",destsite="dstsite",submitter="test",phase="preparing",kind="library")
        job=self.job=LibraryJob(state,Blobs(),Mock())
        job.guard=Mock()
        job.pipeline_enabled=True
        job.defer_folders=True
        job.transfer_limits=dict(download=2,upload=10,trustImport=True)
        job.optional_item=Mock(return_value=None)
        job.request=Mock(return_value={"name":"videos","id":"target-parent"})
        self.rows=[dict(id=str(n),path=f"videos/{n}.mp4",etag="v1",workid=f"0/{n}",deltaparent="p",
                        versions=[dict(bytes=size*1_000_000)]) for n,size in enumerate((700,8600,2000,3100,950))]
        self.progress=dict(sync=dict(start(job),largesuccess=3),batch=dict(documents=self.rows,folders=[],removed=[]),
                           folders={"":{"id":"root"}},warnings={},outcomes={},pipeline=[])
        report=dict(event="JobProgress",received=time()-995,stamp="t",created=146)
        package=dict(ids=list(range(249)),firstNumber=900,
                     **{"import":dict(phase="submitted",importid=str(uuid4()),versionmode="current",
                                      lastevent="JobProgress",trustImport=True)})
        self.waiting=dict(key=str(uuid4()),step="status",protectNumbers=True,stagingOpened=True,attempts=0,
                          submittedAt=time()-1200,lastPollAt=time()-11,polls=17,serviceReport=report,
                          pressurecounts={"download-source-info-low":2,"download-source-content-low":2},
                          serviceClock=dict(JobQueued="queued",JobStart="started",issue=True,notices={"warning+none":1}),
                          local=dict(package=package))
        self.pending=[self.waiting]+[dict(step="prepared") for _ in range(4)]

    def group(self):
        self.assertTrue(ahead.plan(self.job,self.progress,self.pending))
        group=self.progress["pipeline"][-1]
        data=parent.initial(self.job,self.progress,group)
        self.assertTrue(worker.bound(self.job,data,data["key"]))
        self.assertEqual(data["local"]["folders"],{})
        self.assertTrue(data["local"]["package"]["parentPending"])
        return data

    def prepare(self):
        data=self.group()
        with patch.object(steps,"download",return_value=0),patch.object(steps,"prepare"):
            for stage in ("package","prepared"):
                self.assertEqual(steps.advance(self.job,data,Mock()),(stage,0))
                data["step"]=stage
        store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(data))
        return data

    def test_expired_advisory_allows_only_two_fresh_assignments_below_byte_limit(self):
        self.assertTrue(buffer.reserve_source_capacity(self.pending,2))
        first=self.group()
        first["local"]["package"]["import"]=dict(phase="preparing")
        self.pending.append(first)
        second=self.group()
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        self.assertEqual([g["ids"] for g in self.progress["pipeline"]],[["1"],["3"]])
        self.assertNotEqual(first["key"],second["key"])
        self.assertEqual(self.job.optional_item.call_count,2)
        self.job.request.assert_not_called()
        self.assertEqual(self.job.progress(),self.progress)
        self.assertEqual(self.progress["outcomes"],{})
        self.assertEqual(self.progress["sync"]["page"],0)
        self.assertEqual(self.progress["folders"],{"":{"id":"root"}})

    def test_ordinary_or_uncertain_waits_and_current_quota_pauses_preserve_the_reserve(self):
        for change in (dict(polls=12),dict(lastPollAt=time()-100),dict(statusReview="changed"),
                       dict(submittedAt=time()-150),dict(step="import"),dict(protectNumbers=False),
                       dict(pressurecounts={"download-source-info-429":1}),dict(stagingOpened=False),
                       dict(pollFault="HTTP500"),dict(attempts=1),dict(serviceReport={"retries":1}),
                       dict(serviceReport={"sqlWaitMs":1})):
            with patch.dict(self.waiting,change):
                self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        for field in ("download_paused","destination_paused"):
            with patch.object(self.job,field,True,create=True):
                self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        with patch.dict(self.job.transfer_limits,trustImport=False):
            self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        with patch.dict(self.job.state,sync="history"):
            self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        for more in ([dict(step="download")]*2,[dict(step="prepared",pressurecounts={"download-source-info-low":1})],
                     [dict(step="uncertain")],[self.waiting]):
            self.assertFalse(ahead.plan(self.job,self.progress,self.pending+more))
        self.job.optional_item.assert_not_called()

    def test_only_a_clean_prepared_pair_can_extend_after_thirty_minutes(self):
        first=self.prepare()
        second=self.prepare()
        self.pending.extend([first,second])
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        self.waiting.update(submittedAt=time()-1900,polls=27)
        for change in (dict(step="package"),dict(step="download"),dict(preparedAt=None),
                       dict(attempts=1),dict(pressurecounts={"download-source-info-low":1})):
            with patch.dict(second,change):
                self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        with patch.dict(first["local"]["package"],parentPending=False):
            self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending+[dict(step="prepared")]*5))
        third=self.group()
        self.assertEqual(self.progress["pipeline"][-1]["ids"],["2"])
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending+[third]))
        self.job.request.assert_not_called()

    def test_private_stage_never_exceeds_byte_or_package_ceiling(self):
        self.rows[0]["versions"]=[dict(bytes=3_400_000_000)]
        first=self.prepare()
        second=self.prepare()
        self.assertEqual([g["ids"] for g in self.progress["pipeline"]],[["1"],["0"]])
        self.waiting.update(submittedAt=time()-1900,polls=27)
        self.pending.extend([first,second])
        self.rows[2]["versions"]=[dict(bytes=12_000_000_000)]
        self.pending.append(self.prepare())
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        self.assertEqual(ahead.budget([{}]*8,[]),0)

    def test_reject_closed_unobserved_duplicate_and_deep_paths(self):
        self.rows[0]["serial"]=True
        self.progress["sync"]["closedIds"]={"1":"failed"}
        self.rows[2]["path"]="a/b/c/d/e/video.mp4"
        self.rows[3]["path"]=self.rows[4]["path"].upper()
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        self.job.optional_item.assert_not_called()
        self.rows[4]["path"]="videos/other.mp4"
        self.rows[4].pop("deltaparent")
        self.job.optional_item.return_value={"id":"existing"}
        self.assertFalse(ahead.plan(self.job,self.progress,self.pending))
        self.assertTrue(self.rows[3].get("serial"))
        self.job.request.assert_not_called()
        self.assertEqual(self.progress["pipeline"],[])

    def test_held_folder_stays_unallocated_until_original_range_is_safe(self):
        data=self.prepare()
        self.job.observed_list_id=1045
        buffer.release(self.job,[self.waiting,data],2,progress=self.progress)
        self.assertEqual(data["step"],"prepared")
        self.job.request.assert_not_called()
        with patch("pipeline_steps.Package.submit") as submit:
            with self.assertRaisesRegex(ImportFailure,"InvalidPackageStage"):
                steps.advance(self.job,dict(data,step="import"),Mock())
            submit.assert_not_called()
        self.job.observed_list_id=1148
        buffer.release(self.job,[self.waiting,data],2,progress=self.progress)
        self.assertEqual(data["step"],"import")
        self.assertEqual(data["local"]["folders"]["videos"]["id"],"target-parent")
        self.assertNotIn("parentPending",data["local"]["package"])
        self.assertEqual(self.job.request.call_count,1)
        self.assertEqual(self.job.request.call_args.args[2]["@microsoft.graph.conflictBehavior"],"fail")
        self.assertEqual(self.job.optional_item.call_args.args,("videos/1.mp4",))
        self.assertEqual(store.read(store.record(self.job.blobs,self.job.job,data["key"])),data)
        buffer.release(self.job,[data],2,progress=self.progress)
        self.assertEqual(self.job.request.call_count,1)

    def test_collision_at_release_stays_closed_without_import(self):
        data=self.prepare()
        self.job.optional_item.side_effect=[dict(id="folder",name="videos",folder={}),dict(id="external")]
        buffer.release(self.job,[data],2,progress=self.progress)
        self.assertEqual(data["step"],"done")
        self.assertEqual(data["local"]["outcomes"]["1"]["outcome"],"conflicted")
        self.assertNotIn("importid",data["local"]["package"]["import"])
        self.job.request.assert_not_called()
        self.assertEqual(store.read(store.record(self.job.blobs,self.job.job,data["key"])),data)
        self.assertFalse(parent.reconcile(self.job,self.progress,Mock()))
        self.assertEqual(self.progress["outcomes"]["1"]["reason"],"DestinationChangedBeforePublish")

    def test_unverified_assignment_never_creates_parent(self):
        data=self.prepare()
        buffer.release(self.job,[data],1)
        self.assertEqual(data["step"],"prepared")
        for field in ("path","etag","workid","deltaparent"):
            progress=deepcopy(self.progress)
            progress["batch"]["documents"][1][field]="changed"
            with self.assertRaisesRegex(ImportFailure,"PackageIdentityMismatch"):
                buffer.release(self.job,[data],1,progress=progress)
        self.job.request.assert_not_called()

    def test_largest_prefetch_and_oldest_ordinary_share_two_free_lanes(self):
        first=self.prepare()
        second=self.prepare()
        ordinary=self.rows[0]
        import library_package
        local=dict(outcomes={})
        library_package.initialize(self.job,local,[ordinary])
        self.progress["folders"]["videos"]=dict(id="verified")
        small=parent.initial(self.job,self.progress,local["package"])
        small.update(step="prepared",due=time()-1000)
        small["local"]["package"]["import"]=dict(phase="preparing")
        store.record(self.job.blobs,self.job.job,small["key"]).upload_blob(store.encoded(small))
        buffer.release(self.job,[small,second,first],2,progress=self.progress)
        self.assertEqual([first["step"],small["step"],second["step"]],["import","import","prepared"])
        self.assertEqual(first["admitted"],1)
        self.assertEqual(small["admitted"],2)
        self.job.request.assert_not_called()
