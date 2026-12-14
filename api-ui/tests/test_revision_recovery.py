import unittest
from contextlib import contextmanager
from unittest.mock import patch, Mock
from uuid import uuid4

from job_worker import run_job, recheck_inventory
from control_fixture import enroll
from job_control import control_state
from source_inventory import revision_author
from test_library_copy import Graph, LibraryJob, Blobs, settings


class RecoveryTests(unittest.TestCase):
    def test_conflicting_list_timestamp_cannot_supply_an_author_or_editor(self):
        from source_inventory import revision_identity
        graph = Mock()
        graph.metadata.return_value = dict(id="1.0",lastModifiedDateTime="2026-01-01T11:00:00Z",
            lastModifiedBy={"user":{"id":"wrong","displayName":"wrong"}},fields={"EditorLookupId":"4"})
        result = revision_identity(graph,"item",dict(id="1.0",lastModifiedDateTime="2026-01-01T10:00:00Z"))
        self.assertTrue(result["authorId"].startswith("unresolved:"))
        self.assertEqual(result["sourceAuthorEvidence"], {"rejectedFallback":"list-version-time"})
        state = dict(kind="library",phase="failed",operation="source-revisions",error="RevisionIdentityMismatch")
        self.assertTrue(recheck_inventory(state))
        self.assertFalse(recheck_inventory(dict(state,revisionrecheck="list-version")))

    def test_only_stable_source_author_keys_can_reach_resolution(self):
        for kind in ("application","siteUser"):
            self.assertEqual(revision_author({"lastModifiedBy":{kind:{"id":"123"}}}),kind+":123")
        self.assertEqual(revision_author({"lastModifiedBy":{"siteUser":{"id":"123"},"user":{"id":"abc"}}}),"abc")
        with self.assertRaisesRegex(ValueError,"RevisionAuthorUnavailable"):
            revision_author({"lastModifiedBy":{"user":{"displayName":"Unknown"}}})

    def test_resume_legacy_preview_without_other_reads_or_imports(self):
        state = dict(kind="library",phase="failed",job=str(uuid4()),site="https://target.sharepoint.com/sites/test",
                     sourcetenant="source",desttenant="dest",sourcedrive="src",destdrive="dst",versionmode="history",
                     error="IncompleteRevisionInventory",operation="source-revisions")
        blobs = Blobs()
        enroll(self,blobs,state)
        control = blobs.get_container_client("spmove-job-"+state["job"])
        control.metadata = state
        LibraryJob(state,blobs,Mock()).report("library-tree.json",dict(documents=[
            {"path":"a","id":"a","etag":"source-etag"}],folders=[],available=15))
        @contextmanager
        def clients():
            yield blobs,Mock()
        graph = Graph()
        with patch("job_worker.clients",clients),patch.object(LibraryJob,"source",return_value=graph),patch.object(
                LibraryJob,"settings",return_value=settings()),patch.object(LibraryJob,"copy") as copy:
            run_job(state["job"])
            self.assertEqual(control_state(control.metadata)["phase"],"preview")
            self.assertFalse(any("/children" in url for url in graph.urls))
            copy.assert_not_called()
        for change in (dict(kind="file"),dict(phase="completed"),dict(revisionrecheck="list-version"),dict(operation="copy")):
            self.assertFalse(recheck_inventory(dict(state,**change)))

    def test_lookup_same_label_and_mark_unresolved_without_guessing_an_account(self):
        from source_inventory import revision_identity
        from author_resolution import resolve_revisions
        from urllib.error import HTTPError
        graph = Mock()
        item = "https://graph.microsoft.com/v1.0/drives/d/items/i"
        version = {"id":"3.0","lastModifiedBy":{"user":{"displayName":"Unknown"}}}
        graph.metadata.return_value = {"id":"3.0","lastModifiedBy":{"user":{"id":"author"}}}
        self.assertEqual(revision_identity(graph,item,version),{"authorId":"author"})
        self.assertIn("/listItem/versions/3.0?",graph.metadata.call_args.args[0])
        graph.metadata.return_value = {"id":"2.0"}
        with self.assertRaisesRegex(ValueError,"RevisionIdentityMismatch"):
            revision_identity(graph,item,version)
        graph.metadata.side_effect = HTTPError(item,503,"retry",{},None)
        with self.assertRaises(HTTPError):
            revision_identity(graph,item,version)
        graph.metadata.side_effect = HTTPError(item,404,"missing",{},None)
        evidence = revision_identity(graph,item,version)
        self.assertEqual(evidence["sourceAuthorEvidence"]["user.displayName"],"Unknown")
        self.assertTrue(evidence["authorId"].startswith("unresolved:"))
        user = dict(id=str(uuid4()),login="operator",systemId="1234567890abcdef")
        resolved = resolve_revisions([dict(evidence,label="3.0")],str(uuid4()),{},user,Mock())
        self.assertEqual(resolved["3.0"]["destinationAuthorId"],user["id"])
        self.assertEqual(resolved["3.0"]["substitution"],"missing-source-identity")
