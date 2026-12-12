from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

import pilot_check


class Audit(TestCase):
    def test_only_completed_rechecked_pilots_and_no_private_errors(self):
        job = Mock()
        job.state = dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",phase="completed",stage="copy",
                         kind="library",revisionrecheck="list-version",limit="10",selected="1",foldercount="0",
                         versioncount="1",selectedbytes="10")
        self.assertTrue(pilot_check.due(job.state))
        for change in (dict(phase="preparing"),dict(limit=""),dict(selected="19"),dict(audit="mismatch",auditversion="4")):
            self.assertFalse(pilot_check.due(dict(job.state,**change)))
        job.saved.return_value = {"documents":[{"id":"a","path":"private"}],"folders":[]}
        job.progress.return_value = dict(warnings={"secret":{"attribute":"_ColorHex"}},
            outcomes={"a":dict(outcome="failed",reason="private",**{"import":{"fields":"utc,secret"}})})
        job.optional_item.return_value = None
        result = pilot_check.compare(job)
        self.assertEqual(result["audit"],"mismatch")
        self.assertEqual(result["warncolor"],"1")
        self.assertEqual(result["auditissues"],"diffutc=1,other=1")
        job.request.assert_not_called()

    def test_stage_etag_drift_requires_new_proof_and_uses_rechecked_if_match(self):
        from library_job import LibraryJob
        from trial_import import TrialError
        job = LibraryJob(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",destdrive="dst"),Mock(),Mock())
        row = dict(id="item",path="file.txt")
        progress = dict(inline=True,outcomes={"item":{}},folders={"":{"id":"root"}})
        child = Mock(state={"destinationetag":"old"})
        child.saved.return_value = {"target":{"fileId":"original"},"folderId":"staged","name":"file.txt"}
        staged = {"id":"id","eTag":"new","sharepointIds":{"listItemUniqueId":"original"}}
        with patch.object(job,"request",return_value=staged) as request,patch.object(job,"revalidate",return_value=False):
            with self.assertRaisesRegex(TrialError,"VerifiedStagingChanged"):
                job.publish(row,progress,child,None)
            request.assert_called_once()
        with patch.object(job,"request",side_effect=[staged,TrialError("HTTP412")]) as request,patch.object(
                job,"revalidate",return_value=True) as proof:
            job.publish(row,progress,child,None)
            proof.assert_called_once_with(child,staged)
            self.assertEqual(request.call_args.kwargs["etag"],"new")
            self.assertEqual(progress["outcomes"]["item"]["outcome"],"conflicted")

    def test_pilot_issue_is_limited_to_submitter_and_single_mismatch(self):
        from operator_api import pilot_issue
        from test_library_copy import Blobs, LibraryJob
        blobs = Blobs()
        job = str(uuid4())
        state=dict(job=job,site="https://target.sharepoint.com/sites/test",phase="completed",
                   submitter="owner",sourcedrive="source",kind="library",failed="1",limit="10")
        blobs.create_container("spmove-job-"+job,metadata=state)
        LibraryJob(state,blobs,Mock()).checkpoint(dict(documents={"a":{"path":"folder/a","etag":"v"}},
            outcomes={"a":{"outcome":"failed","reason":"mismatch"}}))
        with patch.object(LibraryJob,"source") as source:
            with self.assertRaises(PermissionError):
                pilot_issue(blobs,Mock(),{"id":"other"},job)
            source.assert_not_called()
            source.return_value.metadata.return_value={"eTag":"v","createdBy":{"user":{"id":"private"}}}
            found=pilot_issue(blobs,Mock(),{"id":"owner"},job)
            self.assertEqual(found["path"],"folder/a")
            self.assertNotIn("private",str(found))
            self.assertTrue(found["userCreated"])

    def test_retired_stage_requires_exact_identity_history_and_empty_folder(self):
        from uuid import uuid5, UUID
        from retired_stage import recycle
        job = Mock()
        job.job = str(uuid4())
        child = str(uuid5(UUID(job.job), "item"))
        job.state = dict(parsertrial="item", destsite="site", destdrive="drive")
        job.progress.return_value = {"previous":{"item":{"child":child,"import":{"phase":"mismatch"}}},
            "outcomes":{"item":{"child":"new","outcome":"created","import":{"phase":"verified"}}}}
        job.optional_item.return_value = {"id":"folder","sharepointIds":{"listItemUniqueId":"folder-guid"}}
        intent = dict(driveId="drive",folderId="folder",name="a.mht",target=dict(folderId="folder-guid", fileId="guid"))
        item = dict(id="old",name="a.mht",eTag="tag",file={},sharepointIds=dict(listItemUniqueId="guid"))
        with patch("retired_stage.Trial") as trial, patch("retired_stage.inventory") as read:
            trial.return_value.saved.side_effect = lambda name: intent if name=="intent.json" else {"observed":["same"]}
            for observed in ("changed","same"):
                read.return_value = {"revisions":[observed]}
                job.request.reset_mock()
                job.request.side_effect = [{"value":[item]}, {}, {"eTag":"ftag"}, {"value":[]}, {}]
                result = recycle(job)
                deletes = [c.kwargs["etag"] for c in job.request.call_args_list if c.kwargs.get("method")=="DELETE"]
                self.assertEqual(deletes, [] if observed=="changed" else ["tag","ftag"])
                self.assertEqual(result, "review" if observed=="changed" else "recycled")
