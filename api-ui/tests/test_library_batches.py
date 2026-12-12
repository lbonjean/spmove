import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import library_batches
import library_document
from test_library_copy import Blobs, Graph, LibraryJob, settings
from trial_import import Trial, TrialError


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.blobs = Blobs()
        self.state = dict(job=str(uuid4()), phase="preparing", site="https://target.sharepoint.com/sites/test",
            sourcetenant="source", desttenant="target", sourcedrive="src", destdrive="dst",
            sourcesite="site", destsite="target", versionmode="history")
        self.job = LibraryJob(self.state, self.blobs, Mock())
        self.job.source = Mock(return_value=Graph())
        self.job.settings = Mock(return_value=settings())
        self.job.optional_item = Mock(side_effect=lambda path: {"id":"root", "folder":{}} if not path else None)
        self.save = Mock()

    def test_interrupted_dispatch_recovers_without_second_post(self):
        job = self.job
        progress = job.progress()
        outcome = progress.setdefault("outcomes", {}).setdefault("doc", {})
        initial = dict(self.state,job=str(uuid4()),phase="requested")
        def dispatch(save):
            save("dispatching")
            raise TimeoutError
        def verify(save, recovering):
            self.assertTrue(recovering)
            save("verified", destinationetag="verified")
        with patch.object(Trial, "submit",side_effect=dispatch) as submit, patch.object(
                Trial,"read_back",side_effect=verify), patch("job_worker.cleanup") as cleanup:
            library_document.advance(job,progress,outcome,initial)
            resumed = job.progress()
            state = library_document.advance(job,resumed,resumed["outcomes"]["doc"],initial)
            self.assertEqual(state["phase"], "verified")
            submit.assert_called_once()
            cleanup.assert_called_once()
            self.assertFalse(self.blobs.controls)

    def test_unresolved_dispatch_never_restarts(self):
        progress = self.job.progress()
        outcome = progress.setdefault("outcomes", {}).setdefault("doc", {})
        initial = dict(self.state,phase="dispatching",checks=9)
        with patch.object(Trial,"read_back",side_effect=TrialError("HTTP404")), patch.object(Trial,"submit") as submit:
            state = library_document.advance(self.job,progress,outcome,initial)
            self.assertEqual(state["phase"], "indeterminate")
            submit.assert_not_called()

    def test_copy_resumes_across_pages_and_preserves_existing_files(self):
        job = self.job
        job.report("library-inventory.json",dict(documents=3,folders=2,pageSize=1,minor=False,major=1,warnings=4))
        for i,path in enumerate(["A","A/B"]):
            job.report(f"inventory/folders/{i}.json", {"rows":[dict(id=str(i),path=path,etag="source-etag")]})
        for i,path in enumerate(["A/B/a","A/b","c"]):
            job.report(f"inventory/documents/{i}.json", {"rows":[dict(id=str(i),path=path,etag="source-etag")]})
        job.optional_item.side_effect = lambda path: ({"id":path or "root","folder":{}} if path in ("","A","A/B")
                                                    else {"id":"file", "eTag":"unknown"})
        original = library_batches.archive
        def crash(job,progress,kind,offset):
            original(job,progress,kind,offset)
            if kind == "documents":
                raise TimeoutError
        with patch("folder_metadata.schema",return_value={}), patch.object(Trial,"submit") as submit:
            with patch("library_batches.archive",side_effect=crash), self.assertRaises(TimeoutError):
                job.copy(self.save)
            self.assertEqual(job.progress()["copy"]["documents"],1)
            job.copy(self.save)
            submit.assert_not_called()
        self.assertEqual(self.save.call_args.args,("completed",))
        self.assertEqual(self.save.call_args.kwargs["conflicted"],"3")
        self.assertEqual(self.save.call_args.kwargs["warnings"],"4")
        self.assertEqual(job.progress()["outcomes"],{})
        self.assertEqual(job.saved("results/documents/2.json")["outcomes"]["2"]["outcome"],"conflicted")
        self.assertEqual(sum(call.args==("A/B/a",) for call in job.optional_item.call_args_list),1)
