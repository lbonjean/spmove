from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

import history_exclusions as exclusions
import library_sync as sync
from library_job import LibraryJob
from test_library_copy import Blobs,settings
from trial_import import TrialError


class HistoryExclusionTests(TestCase):
    def setUp(self):
        self.blobs=Blobs()
        self.state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",phase="requested",
                        kind="library",sync="history",versionmode="history",submitter="owner",
                        sourcetenant="source",desttenant="target",sourcesite="s",destsite="d",
                        sourcedrive="src",destdrive="dst")
        self.job=LibraryJob(self.state,self.blobs,Mock())
        self.job.guard=Mock()
        self.job.settings=Mock(return_value=settings())
        self.job.optional_item=Mock(return_value={"id":"root","folder":{}})
        self.job.source=Mock()
        self.job.process_document=Mock()
        self.old=dict(self.state,job=str(uuid4()),phase="completed",ended="2026-12-13T04:00:00+00:00",
                      sync="current",versionmode="current",failed="1",conflicted="1")
        self.prior=LibraryJob(self.old,self.blobs,Mock())
        self.prior.checkpoint(dict(sync=dict(page=2,mode="current",end="private",failed=1,conflicted=1)))
        self.pages=[dict(documents=[dict(id="a",path="a.one"),dict(id="b",path="b.txt"),dict(id="c",path="c.docx")],
                         outcomes=dict(a=dict(outcome="failed"),b=dict(outcome="conflicted"),c=dict(outcome="failed"))),
                    dict(documents=[dict(id="c",path="c.docx")],outcomes=dict(c=dict(outcome="created")))]
        for n,page in enumerate(self.pages):
            self.prior.report(f"sync/results/{n}.json",page)
        self.listing([self.old])

    def listing(self,rows):
        self.blobs.list_containers=Mock(return_value=[
            SimpleNamespace(metadata=m,name="spmove-job-"+m["job"]) for m in rows])

    def test_only_same_operator_library_pair_and_latest_completed_full_pass(self):
        later=dict(self.old,job=str(uuid4()),ended="2026-12-13T04:30:00+00:00",failed="0",conflicted="0")
        for change in ([{key:"other"} for key in exclusions.BINDING]+
                       [dict(phase="preparing"),dict(sync="changes"),dict(kind="library-document")]):
            self.listing([dict(later,**change),self.old])
            self.assertEqual(exclusions.latest(self.job)["job"],self.old["job"])
        self.listing([later,self.old])
        self.assertIsNone(exclusions.latest(self.job))

    def test_resume_from_sealed_pages_and_reject_wrong_counts(self):
        index=exclusions.latest(self.job)
        progress=dict(sync=dict(page=0,mode="history",exclusions=index))
        with patch.object(exclusions,"monotonic",side_effect=[0,50]):
            self.assertFalse(exclusions.load(self.job,progress))
        self.assertTrue(self.job.exclusion_continue and self.job.continue_ready)
        saved=self.job.progress()
        self.assertEqual(saved["sync"]["exclusions"]["next"],1)
        self.assertTrue(exclusions.load(self.job,saved))
        self.assertEqual(set(saved["sync"]["exclusions"]["items"]),{"a","b"})
        self.job.source.assert_not_called()
        index["expected"]["failed"]=9
        with self.assertRaisesRegex(TrialError,"InvalidPriorCopy"):
            exclusions.load(self.job,progress)

    def test_full_history_does_not_fetch_revisions_or_repair_even_when_renamed(self):
        source=self.job.source.return_value
        root="https://graph.microsoft.com/v1.0/drives/src/root/delta"
        def metadata(url):
            if url==root:
                return {"value":[dict(id="a",name="renamed.one"),dict(id="b")],"@odata.nextLink":root+"?next"}
            if url==root+"?next":
                return {"value":[dict(id="a")],"@odata.deltaLink":root+"?done"}
            raise AssertionError("Closed files must not be fetched")
        source.metadata.side_effect=metadata
        save=Mock()
        self.job.step(save)
        self.job.process_document.assert_not_called()
        self.assertEqual(self.job.optional_item.call_count,1)
        self.assertEqual(save.call_args.args,("completed",))
        result=save.call_args.kwargs
        self.assertEqual((result["failed"],result["conflicted"],result["previouslyclosed"]),("1","1","2"))
        self.assertEqual(result["checkpoint"],"retained")
        self.assertEqual(result["notebookfailed"],"1")
        self.assertNotIn("a.one",str(result))
        self.assertEqual(self.prior.saved("sync/results/0.json"),self.pages[0])

    def test_source_deletions_and_new_identities_are_not_filtered(self):
        cursor=dict(mode="history",exclusions=dict(ready=True,items={"a":["failed","old"]}))
        events=dict(a=True,b=False)
        self.assertEqual(exclusions.exclude(cursor,events,dict(outcomes={})),[])
        self.assertEqual(events,dict(a=True,b=False))

    def test_legacy_job_indexes_sealed_results_once_without_reopening_members(self):
        import failure_index
        progress=self.prior.progress()
        self.prior.guard=Mock()
        self.prior.saved=Mock(wraps=self.prior.saved)
        with patch.object(failure_index,"monotonic",side_effect=[0,16]):
            self.assertFalse(failure_index.restore_closed(self.prior,progress))
        self.assertTrue(self.prior.continue_ready and self.prior.pipeline_continue)
        progress=self.prior.progress()
        self.assertEqual(progress["sync"]["closedScan"]["next"],1)
        self.assertTrue(failure_index.restore_closed(self.prior,progress))
        self.assertTrue(failure_index.restore_closed(self.prior,self.prior.progress()))
        self.assertEqual(self.prior.saved.call_count,2)
        self.assertEqual(self.prior.progress()["sync"]["closedIds"],{"a":True,"b":True})
        self.assertNotIn("closedScan",progress["sync"])
