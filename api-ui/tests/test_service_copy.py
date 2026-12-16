"""Isolated API and import tests for new copies alongside legacy jobs."""
from unittest import TestCase
from unittest.mock import Mock, patch

import file_log
import job_control
import job_summary
import library_sync
import replacement
import test_destination_location as locations
import test_import_receipt as receipts
from document_import import ImportFailure
from library_job import LibraryJob
from library_package import Package
from selection_fixtures import OperatorFixture
from test_library_copy import settings
from test_selection_rules import choice, fixture_items


class CopyApi(OperatorFixture):
    def setUp(self):
        super().setUp()
        self.params = dict(self.pair, sourcedrive="src", destdrive="dst", sync="history", copyflow="whole")

    def start(self, params):
        with patch.object(LibraryJob, "settings", return_value=settings()), \
                patch("library_sync.cursor_blob", side_effect=AssertionError):
            key = self.call(params, 202, "sync")["job"]
        raw = self.blobs.get_container_client("spmove-job-" + key).metadata
        self.assertTrue(raw["phase"].startswith("control-copy-v1/"))
        state = job_control.control_state(raw)
        self.assertEqual(job_control.control_record(state), raw)
        job_control.load(self.blobs, state)
        for changes in (dict(sync="changes"), dict(copyflow="other"),
                        dict(phase=raw["phase"].removeprefix("control-copy-v1/"))):
            with self.assertRaises(job_control.Unavailable):
                job_control.control_state(dict(raw, **changes))
        row = next(r for r in self.call(None, action="jobs")["jobs"] if r["job"] == key)
        self.assertEqual(job_summary.overview(row)["copyflow"], params["copyflow"])
        return state

    def test_whole_has_no_baseline_or_replacement_authority(self):
        state = self.start(self.params)
        for mode in ("history", "current"):
            job = LibraryJob(dict(state, sync=mode, versionmode=mode), self.blobs, Mock())
            with patch("library_sync.cursor_blob", side_effect=AssertionError), \
                    patch("replacement.matching_proofs", side_effect=AssertionError):
                cursor = library_sync.start(job)
                self.assertTrue(cursor["link"].endswith("/src/root/delta"))
                self.assertEqual(cursor["mode"], mode)
                result = {}
                replacement.classify(job, {}, {"id":"existing"}, result)
                self.assertEqual(result["outcome"], "conflicted")
                self.assertNotIn("previous", result)

    def test_folders_freeze_the_path_and_target(self):
        items = fixture_items()
        self.source.request.side_effect = lambda op, url: items[url.partition("?")[0].split("/")[-1]]
        self.runtime.return_value.metadata.side_effect = lambda url: self.source.request("runtime", url)
        self.dest.request.return_value = locations.FOLDER
        scope = dict(format=1, rules=[choice("projects"), choice("empty")])
        with patch.object(locations.DocumentImport, "request", return_value=locations.FOLDER):
            state = self.start(dict(self.params, sync="current", copyflow="folders",
                                    scope=scope, target=locations.TARGET))
        self.assertEqual(locations.location.from_state(state), locations.TARGET)
        self.assertTrue(state["scopedigest"])
        self.assertEqual(state["versionmode"], "current")

    def test_incompatible_scopes_are_never_expanded(self):
        folders = dict(self.params, copyflow="folders")
        for data in (dict(self.params, sync="changes"), dict(self.params, target=locations.TARGET),
                     dict(self.params, scope=dict(format=1, rules=[choice("projects")])), folders,
                     *(dict(folders, scope=dict(format=1, rules=rules)) for rules in
                       ([choice("doc")], [choice("root")], [choice("projects"), choice("archive", False)]))):
            self.call(data, 400, "sync")
        self.grant.assert_not_called()


class ServiceCopy(TestCase):
    poll = receipts.Receipts.poll
    publish = receipts.Receipts.publish

    def setUp(self):
        receipts.Receipts.setUp(self)
        for state in (self.job.state, self.state, self.packet):
            state.update(copyflow="whole", sync="history", versionmode="history")
        self.intent["name"] = self.staged["name"] = "photo.jpg"
        self.row.update(path="book/photo.jpg", versions=[dict(bytes=369500)])

    def confirm(self):
        self.poll(dict(Event="JobWarning", JobId=self.end["JobId"], Message="private"), self.end)
        self.assertNotIn("private", str(self.packet))
        package = Package(self.packet, self.job, self.progress)
        package.members[0].request = Mock(side_effect=AssertionError)
        with patch("staging_index.attach", side_effect=AssertionError):
            package.read_back(lambda phase, **data: self.packet.update(data, phase=phase))
        self.state["lastInPackage"] = False

    def test_jpeg_and_version_drift_are_advisory_once(self):
        self.confirm()
        self.staged.update(eTag="fresh", cTag="different")
        self.publish()
        self.assertEqual(self.result["outcome"], "created")
        self.assertEqual(self.result["written"], 369500)
        self.assertEqual(self.result["contentverified"], "service")
        self.assertEqual(self.result["observation"], dict(fields="bytes", staged=177, destination=177))
        self.assertEqual(self.job.request.call_count, 2)
        self.assertIn("conflictBehavior=fail", self.job.request.call_args.args[1])
        self.assertEqual(self.job.request.call_args.kwargs, dict(method="PATCH", etag="fresh"))
        self.job.optional_item.assert_not_called()
        self.publish()
        self.job.request.assert_not_called()
        self.job.baseline_blob.assert_not_called()

    def test_redelivery_retains_one_log_key_and_one_success_in_totals(self):
        self.confirm()
        self.publish()
        entry = file_log.entry(self.job.job, self.row, self.result)
        self.assertEqual(entry["Reason"], "MetadataDifference")
        self.assertEqual(entry["ExpectedBytes"], "369500")
        self.assertEqual(entry, file_log.entry(self.job.job, self.row, self.result))
        cursor = dict.fromkeys(library_sync.COUNTS, 0)
        cursor.update(page=1, folders=1, deleted=0, warnings=0, mode="history", writtenbytes=100,
                      created=1, serviceWindow=dict(first=0, ranges=[[0, 3600000]]))
        self.progress.update(sync=cursor, warnings={})
        for _ in range(2):
            save = Mock()
            library_sync.report(save, self.progress)
            fields = save.call_args.kwargs
            self.assertEqual((fields["created"], fields["reported"], fields["writtenbytes"]), ("2", "1", "369600"))
            self.assertEqual(fields["servicehour"], [3600, 0])

    def test_untagged_member_cannot_resume_as_legacy_work(self):
        self.state.pop("copyflow")
        with self.assertRaises(ImportFailure):
            Package(self.packet, self.job, self.progress)

    def test_timing_retries_and_warnings_are_not_import_failures(self):
        self.poll(dict(Event="JobWarning"), dict(self.end, TotalRetryCount=1))
        self.assertTrue(self.packet["serviceConfirmed"])

    def test_unattributed_partial_package_is_never_counted_as_a_whole(self):
        other = dict(self.state, sourceitem="other")
        self.progress["package"]["ids"].append("other")
        self.progress["outcomes"]["other"] = {"import":other}
        self.poll(dict(self.end, FilesCreated=1, TotalErrors=1))
        self.assertEqual(self.packet["phase"], "indeterminate")
        self.assertFalse(any(o.get("outcome") for o in self.progress["outcomes"].values()))

    def test_only_confirmed_imports_can_proceed(self):
        self.poll(dict(Event="JobQueued", JobId=self.end["JobId"]))
        self.assertEqual(self.packet["phase"], "submitted")
        for end in (dict(self.end, FilesCreated=0), dict(self.end, TotalErrors=None),
                    dict(self.end, TotalErrors="unknown"),
                    {k:v for k,v in self.end.items() if k != "JobId"}):
            self.poll(end)
            self.assertEqual(self.packet["phase"], "indeterminate")
        self.poll(self.end, self.end)
        self.assertEqual(self.packet["phase"], "indeterminate")
        self.poll(dict(self.end, TotalErrors=1, FilesCreated=0))
        self.assertEqual(self.packet["phase"], "failed")
        self.assertEqual(self.packet["operation"], "migration-service")

    def test_concurrent_target_and_wrong_stage_are_protected(self):
        self.confirm()
        self.publish(refusal=ImportFailure("HTTP409"))
        self.assertEqual(self.result.pop("outcome"), "conflicted")
        self.staged["sharepointIds"] = {"listItemUniqueId":"other"}
        self.publish()
        self.assertEqual(self.result["outcome"], "indeterminate")
        self.assertEqual(self.job.request.call_count, 1)
        self.assertNotIn("written", self.result)

    def test_redelivery_recognizes_exact_item_without_moving_again(self):
        self.confirm()
        self.row["versions"].append(dict(bytes=123))
        self.publish(already=dict(self.staged, parentReference=dict(id="final", driveId="drive")))
        self.job.request.assert_not_called()
        self.assertEqual(self.result["written"], 369623)

    def test_ambiguous_move_requires_identity(self):
        self.confirm()
        self.publish(refusal={"id":"item"}, change=dict(id="different"))
        self.assertEqual(self.result["outcome"], "indeterminate")
        self.assertNotIn("written", self.result)
