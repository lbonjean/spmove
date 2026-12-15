"""An import receipt may accept metadata differences only on a stable, newly-created file."""
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import import_receipt
from library_job import LibraryJob
from library_package import Package, initialize
from document_import import DocumentImport, ImportFailure


class Receipts(TestCase):
    def setUp(self):
        state = dict(job=str(uuid4()), kind="library", site="https://example.sharepoint.com/sites/test",
                     destdrive="drive", sync="current", versionmode="current", filelog="1")
        self.job = LibraryJob(state, Mock(), Mock())
        self.job.transfer_limits = dict(trustImport=True)
        self.job.checkpoint = Mock()
        self.job.baseline_blob = Mock()
        self.row = dict(path="book/A.one", id="source", etag="s1", versions=[dict(bytes=200)])
        self.progress = dict(inline=True, outcomes={}, folders={"book":{"id":"final"}})
        initialize(self.job, self.progress, [self.row])
        self.result = self.progress["outcomes"]["source"]
        self.state = self.result["import"]
        work = self.progress["package"]
        self.packet = work["import"] = dict(self.state, job=work["child"], importid=str(uuid4()), phase="submitted")
        self.end = dict(JobId=self.packet["importid"], Event="JobEnd", Time="12/14/2026 10:11:12.123",
                        TotalErrors="0", FilesCreated=1)
        self.target = str(uuid4())
        self.intent = dict(name="A.one", target=dict(fileId=self.target), driveId="drive", folderId="private")
        self.staged = dict(id="item", name="A.one", size=177, eTag="before", cTag="content", file={},
                           parentReference=dict(id="private",driveId="drive"),
                           sharepointIds=dict(listItemUniqueId=self.target))
        self.versions = [dict(bytes=200, label="3.0", utc="2026-01-01T00:00:00+00:00")]
        self.facts = {"inventory.json": dict(revisions=self.versions), "intent.json": self.intent,
                      "resolutions.json":{"3.0":{"destinationAuthorId":"owner"}}}
        self.version = dict(id="1.0", size=200, lastModifiedBy=dict(user=dict(id="owner")),
                            lastModifiedDateTime="2026-01-01T00:00:00Z")

    def poll(self, *events):
        package = Package(self.packet, self.job, self.progress)
        package.status_only = True
        package.service_clock = {}
        package.request = Mock(return_value=dict(Logs=events, NextToken=123))
        package.verify(lambda phase, **data:self.packet.update(data, phase=phase))
        package.request.assert_called_once()

    def stage(self):
        package = Package(self.packet, self.job, self.progress)
        member = package.members[0]
        member.saved = Mock(side_effect=self.facts.__getitem__)
        member.request = Mock(return_value=self.staged)
        with patch("document_import.inventory", side_effect=AssertionError):
            package.read_back(lambda phase, **data:self.packet.update(data, phase=phase))
        member.request.assert_called_once()
        self.assertNotIn("$expand", member.request.call_args.args[1])
        self.assertNotIn("/content", member.request.call_args.args[1])
        self.state["lastInPackage"] = False

    def publish(self, *, change=None, already=None, refusal=None):
        child = DocumentImport(self.state, self.job.blobs, self.job.credential)
        child.saved = Mock(side_effect=self.facts.__getitem__)
        child.request = Mock(return_value={"value":[self.version]})
        final = dict(self.staged, parentReference=dict(id="final", driveId="drive"), eTag="after")
        self.job.request = Mock(side_effect=[self.staged, refusal or final])
        self.job.optional_item = Mock(return_value=dict(final, **(change or {})))
        with patch("library_job.inventory",side_effect=AssertionError):
            self.job.publish(self.row, self.progress, child, already)
        self.assertFalse(any("/content" in call.args[1] for call in child.request.call_args_list))

    def test_confirmed_section_is_published_once_without_a_replacement_baseline(self):
        self.poll(dict(Event="JobWarning", JobId=self.end["JobId"], Message="private"), self.end)
        self.assertEqual(self.packet["phase"], "imported")
        self.assertNotIn("private", str(self.packet))
        self.stage()
        self.assertEqual(self.state["phase"], "verified")
        self.assertEqual(self.state["stagedbytes"], "177")
        self.publish()
        self.assertEqual(self.result["outcome"], "created")
        self.assertEqual(self.result["observation"], dict(fields="bytes", staged=177, destination=177))
        self.assertEqual(self.result["contentverified"], "service")
        self.assertEqual(self.result["written"], 200)
        self.assertEqual(self.job.request.call_count, 2)
        self.assertIn("conflictBehavior=fail", self.job.request.call_args.args[1])
        self.assertEqual(self.job.request.call_args.kwargs, dict(method="PATCH", etag="before"))
        self.job.baseline_blob.assert_not_called()

    def test_final_author_discrepancy_keeps_the_file_and_an_advisory_only(self):
        self.staged["size"]=200
        self.version["lastModifiedBy"]["user"]["id"]="other"
        self.poll(self.end)
        self.stage()
        self.publish()
        self.assertEqual(self.result["outcome"], "created")
        self.assertEqual(self.result["observation"]["fields"], "authorId")
        self.job.baseline_blob.assert_not_called()

    def test_stage_etag_drift_requires_new_proof_and_uses_rechecked_if_match(self):
        from library_job import LibraryJob
        from document_import import ImportFailure
        job = LibraryJob(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",destdrive="dst"),Mock(),Mock())
        row = dict(id="item",path="file.txt")
        progress = dict(inline=True,outcomes={"item":{}},folders={"":{"id":"root"}})
        child = Mock(state={"destinationetag":"old"})
        child.saved.return_value = {"target":{"fileId":"original"},"folderId":"staged","name":"file.txt"}
        staged = {"id":"id","eTag":"new","sharepointIds":{"listItemUniqueId":"original"}}
        with patch.object(job,"request",return_value=staged) as request,patch.object(job,"revalidate",return_value=False):
            with self.assertRaisesRegex(ImportFailure,"VerifiedStagingChanged"):
                job.publish(row,progress,child,None)
            request.assert_called_once()
        with patch.object(job,"request",side_effect=[staged,ImportFailure("HTTP412")]) as request,patch.object(
                job,"revalidate",return_value=True) as proof:
            job.publish(row,progress,child,None)
            proof.assert_called_once_with(child,staged)
            self.assertEqual(request.call_args.kwargs["etag"],"new")
            self.assertEqual(progress["outcomes"]["item"]["outcome"],"conflicted")

    def test_clean_receipt_never_authorizes_a_foreign_or_flagged_staging_member(self):
        self.poll(self.end)
        for size in (177, 200):
            for change in (dict(parentReference=dict(id="foreign",driveId="drive")),
                           dict(parentReference=dict(id="private",driveId="other")),
                           dict(sharepointIds={}),dict(name="another.one"), dict(malware={}),
                           dict(publication=dict(level="checkout")),dict(package={}), dict(file=None)):
                with self.subTest(size=size,change=change),patch.dict(self.staged,change,size=size),patch.dict(self.state):
                    self.stage()
                    self.assertEqual(self.state["phase"], "failed")
                    self.assertEqual(self.state["error"], "StagedIdentityMismatch")
                    self.assertNotIn("serviceConfirmed", self.state)

    def test_location_is_rechecked_immediately_before_the_conditional_move(self):
        self.staged["size"]=200
        self.poll(self.end)
        self.stage()
        for change in (dict(parentReference=dict(id="other",driveId="drive")),dict(malware={}),dict(cTag="changed")):
            with self.subTest(change=change),patch.dict(self.staged,change),self.assertRaisesRegex(ImportFailure,"VerifiedStagingChanged"):
                self.publish()
            self.assertEqual(self.job.request.call_count,1)

    def test_matching_metadata_is_not_a_log_row(self):
        self.staged["size"]=200
        self.poll(self.end)
        self.stage()
        self.publish()
        self.assertNotIn("observation", self.result)
        self.assertEqual(self.result["contentverified"], "metadata")
        self.job.baseline_blob.return_value.upload_blob.assert_called_once()

    def test_failure_even_on_an_earlier_poll_is_not_a_success(self):
        for kind in ("JobFatalError", "JobError"):
            with self.subTest(kind=kind), patch.dict(self.packet):
                self.poll(dict(JobId=self.end["JobId"], Event=kind, Message="private"), self.end)
                self.assertEqual(self.packet["phase"], "failed")
                self.assertNotIn("private", str(self.packet))
        self.poll(dict(JobId=self.end["JobId"], Event="JobError"))
        self.assertEqual(self.packet["phase"], "submitted")
        self.poll(self.end)
        self.assertEqual(self.packet["phase"], "failed")
        self.job.request = Mock()
        self.assertNotIn("serviceConfirmed", self.packet)
        self.assertNotIn("observation", self.result)

    def test_missing_ambiguous_partial_or_unrelated_receipts_are_not_evidence(self):
        for change in (dict(TotalErrors=None), dict(TotalErrors=False), dict(TotalErrors=1),
                       dict(FilesCreated=0), dict(JobId="other"), dict(JobId=None), dict(FilesCreated=True)):
            with self.subTest(change=change):
                self.assertFalse(import_receipt.confirmed(self.packet, dict(self.end, **change), {}, 1))
        self.assertFalse(import_receipt.confirmed(self.packet, self.end, {"ambiguous":True}, 1))
        for change in (dict(filelog=None), dict(replacement=True), dict(trustImport=False),
                       dict(partial=True), dict(error="unknown"), dict(kind="library")):
            with self.subTest(change=change):
                self.assertFalse(import_receipt.confirmed(dict(self.packet, **change), self.end, {}, 1))
        self.poll(self.end,self.end)
        self.stage()
        self.assertEqual(self.state["phase"], "mismatch")

    def test_staged_size_mismatch_cannot_bypass_an_existing_target_or_race(self):
        self.poll(self.end)
        self.stage()
        self.publish(already=dict(id="other",sharepointIds=dict(listItemUniqueId=str(uuid4()))))
        self.job.request.assert_not_called()
        self.assertEqual(self.result["outcome"], "conflicted")
        self.result.pop("outcome")
        self.publish(refusal=ImportFailure("HTTP409"))
        self.assertEqual(self.result["outcome"], "conflicted")
        self.assertNotIn("observation", self.result)
        self.job.baseline_blob.assert_not_called()

    def test_replacement_and_changed_or_flagged_stage_are_never_moved(self):
        self.poll(self.end)
        self.stage()
        with patch.dict(self.result, previous={"id":"original"}), self.assertRaisesRegex(ImportFailure,"VerifiedStagingChanged"):
            self.publish()
        for change in (dict(size=0),dict(eTag="changed"),dict(cTag="changed"),dict(id="other"),
                       dict(malware={}),dict(publication=dict(level="checkout")),dict(folder={}),dict(deleted={})):
            with self.subTest(change=change),patch.dict(self.staged,change),self.assertRaisesRegex(ImportFailure,"VerifiedStagingChanged"):
                self.publish()
            self.assertEqual(self.job.request.call_count,1)
        self.job.baseline_blob.assert_not_called()

    def test_no_final_success_on_identity_change_broken_tags_or_missing_proof(self):
        self.poll(self.end)
        self.stage()
        for change in (dict(id="another"),dict(sharepointIds={}),dict(parentReference={}),dict(name="wrong"),
                       dict(cTag="changed"),dict(eTag="changed"),dict(size=150),dict(file=None)):
            with self.subTest(change=change),patch.dict(self.result):
                self.publish(change=change)
                self.assertEqual(self.result["outcome"], "failed")
                self.assertNotIn("observation", self.result)
        self.job.baseline_blob.assert_not_called()

    def test_resume_after_move_requires_original_graph_id_and_unmodified_location(self):
        self.poll(self.end)
        self.stage()
        moved=dict(self.staged,eTag="after",parentReference=dict(id="final",driveId="drive"))
        self.publish(already=moved)
        self.assertEqual(self.result["outcome"],"created")
        self.job.request.assert_not_called()
        self.job.baseline_blob.assert_not_called()
