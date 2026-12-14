"""Offline upgrade, stop and settlement through real parent and stage consumers."""
import json
from unittest.mock import Mock, patch
from uuid import uuid4

from azure.core.exceptions import ResourceModifiedError

import job_control as controls
import job_gate
import job_overview
import job_worker
import library_sync as sync
from library_job import LibraryJob
from library_package import Package
from overview_fixture import OWNER, request
import pipeline_buffer
import pipeline_parent
import pipeline_steps
import pipeline_store as store
from test_library_copy import settings
from trial_import import Trial
from worker_stop_fixture import DELTA, WorkerStopFixture


class WorkerStopTests(WorkerStopFixture):
    def test_single_stop_before_discovery_or_before_final_transport(self):
        for stop_before_delivery in (True, False):
            with self.subTest(stop_before_delivery=stop_before_delivery):
                self.create(kind="document", phase="requested")
                if stop_before_delivery:
                    self.stop()
                with self.transport(before=self.stop):
                    self.run_parent()
                    self.run_parent()
                self.http.open.assert_not_called()
                self.assertEqual(self.state["remaining"], "1")
                self.assertEqual(self.state["failed"], "0")
                self.assertEqual(self.state["phase"], "stopped")
                self.assertFalse(self.decision()["pending"])
                self.assertIsNone(self.claim.data)

    def test_single_stop_during_send_settles_only_accepted_import(self):
        self.create(kind="document", phase="requested", file="A%20B", encodedfile="yes")

        def stop_in_transport():
            self.assertEqual(self.decision()["pending"], {self.uid: "single"})
            self.stop()

        with self.transport(send=stop_in_transport):
            self.run_parent()
        self.http.open.assert_called_once()
        self.assertEqual(self.state["phase"], "submitted")
        self.assertEqual(self.decision()["status"], "stopping")
        self.assertIsNotNone(self.claim.data)
        replies = [dict(Logs=[dict(Event="JobProgress", JobId=self.import_id)], NextToken="123"),
                   dict(Logs=[dict(Event="JobEnd", JobId=self.import_id, TotalErrors=0)])]

        def verify(trial, save):
            self.assertEqual(trial.state["file"], "A B")
            save("verified", differences="0")

        with patch.object(Trial, "request", side_effect=replies) as progress, \
                patch.object(Trial, "read_back", autospec=True, side_effect=verify) as read, \
                patch.object(Trial, "submit") as submit, patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
            self.run_parent()
            self.assertEqual(self.state["cursor"], "123")
            self.assertEqual(self.decision()["status"], "stopping")
            self.assertIsNotNone(self.claim.data)
            self.run_parent()
            self.run_parent()
        self.assertEqual(progress.call_count, 2)
        self.assertIn("nextToken=123", progress.call_args.args[1])
        self.assertTrue(all(call.args[0] == "migration-progress" for call in progress.call_args_list))
        read.assert_called_once()
        submit.assert_not_called()
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["result"], "verified")
        self.assertEqual(self.state["created"], "1")
        self.assertEqual(self.state["remaining"], "0")
        self.assertFalse(self.decision()["pending"])
        self.assertIsNone(self.claim.data)

    def test_single_failure_is_counted_only_for_a_matching_final_observation(self):
        for matching in (False, True):
            with self.subTest(matching=matching):
                acknowledged = str(uuid4())
                self.create(kind="document", phase="submitted", importid=acknowledged)
                self.stop()
                event = dict(Event="JobEnd", JobId=acknowledged if matching else str(uuid4()), TotalErrors=1)
                with patch.object(Trial, "request", return_value=dict(Logs=[event])), \
                        patch.object(Trial, "read_back") as read:
                    self.run_parent()
                read.assert_not_called()
                if matching:
                    self.assertEqual(self.state["phase"], "stopped")
                    self.assertEqual(self.state["failed"], "1")
                    self.assertEqual(self.state["remaining"], "0")
                    self.assertIsNone(self.claim.data)
                else:
                    self.assertEqual(self.state["phase"], "review")
                    self.assertEqual(self.state["remaining"], "unknown")
                    self.assertIsNotNone(self.claim.data)

    def test_lost_single_or_package_submission_response_retains_evidence_and_claim(self):
        for single in (True, False):
            with self.subTest(single=single):
                if single:
                    self.create(kind="document", phase="requested")
                else:
                    self.create(sync="current")
                    self.assign("import")

                def lose_response():
                    self.stop()
                    raise TimeoutError

                with self.transport(send=lose_response), patch.object(Trial, "read_back") as recover:
                    if single:
                        self.run_parent()
                        self.assertEqual(self.state["phase"], "dispatching")
                    else:
                        self.deliver("import")
                        saved = self.packages[0].data
                        self.assertEqual(store.read(self.packages[0])["local"]["package"]["import"]["phase"],
                                         "dispatching")
                        self.deliver("import")
                    self.run_parent()
                    self.run_parent()
                    if not single:
                        self.deliver("verify")
                        self.assertEqual(self.packages[0].data, saved)
                recover.assert_not_called()
                self.http.open.assert_called_once()
                self.assertEqual(self.state["phase"], "review")
                self.assertEqual(self.decision()["status"], "review")
                self.assertEqual(len(self.decision()["pending"]), 1)
                self.assertIsNotNone(self.claim.data)
                self.assertEqual(self.action(self.admin, "archive", archived=True)[0], 409)
                self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata))

    def test_prepared_package_stop_after_dispatch_intent_and_before_send(self):
        self.create(sync="current")
        self.assign("import")
        with self.transport(before=self.stop):
            self.deliver("import")
            self.deliver("import")
            self.run_parent()
        self.http.open.assert_not_called()
        self.assertEqual(store.read(self.packages[0])["local"]["package"]["import"]["unsent"], "yes")
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["remaining"], "1")
        self.assertFalse(self.decision()["pending"])
        self.assertIsNone(self.claim.data)

    def poll(self, event, n=0, **fields):
        data = self.update_stage(n, due=0)
        imported = data["local"]["package"]["import"]["importid"]
        reply = dict(Logs=[dict(Event=event, JobId=imported, **fields)], NextToken="87")
        with patch.object(Trial, "request", return_value=reply) as request:
            self.deliver("status", n)
            self.deliver("status", n)
        request.assert_called_once()
        self.assertEqual(request.call_args.args[0], "migration-progress")
        self.assertIn(imported, request.call_args.args[1])

    def verify_publication(self, *, conflict=False):
        """Use real conditional publication and a simulated destination with fresh observations."""
        package = store.read(self.packages[0])
        item = package["local"]["outcomes"]["0"]
        wanted = str(uuid4())
        child = Trial(item["import"], self.blobs, self.credential)
        child.report("intent.json", dict(name="staged", folderId="folder", target=dict(fileId=wanted)))
        staged = dict(id="original", eTag="verified-etag", cTag="content", size=3, file={},
                      sharepointIds=dict(listItemUniqueId=wanted))
        target = dict(staged, eTag="published")
        observed = [dict(id="external", sharepointIds=dict(listItemUniqueId=str(uuid4())))] if conflict else [
            None, target, target]
        mutations = []

        def verify(trial, save, recovering=False):
            self.assertFalse(recovering)
            for result in trial.progress["outcomes"].values():
                result["import"].update(phase="verified", destinationetag="verified-etag", cleaned="yes")
            save("verified")

        def destination(operation, url, body=None, **options):
            if operation == "publish-new-file":
                self.assert_reserved()
                self.assertEqual(options, dict(method="PATCH", etag="verified-etag"))
                self.assertIn("/items/original?@microsoft.graph.conflictBehavior=fail", url)
                self.assertEqual(body["name"], "file-0.txt")
                mutations.append(operation)
                return {}
            self.assertIsNone(body)
            self.assertNotIn("method", options)
            return {"read-staged-file": staged, "staging-folder-etag": {"eTag": "folder-tag"},
                    "staging-folder-contents": {"value": ["preserved"]}}[operation]

        source = Mock(pressure=None)
        source.metadata.return_value = {"eTag": "source-tag"}
        with patch.object(Package, "read_back", autospec=True, side_effect=verify) as read, \
                patch.object(pipeline_steps, "cleanup_current"), patch("staging_index.publication_index"), \
                patch("staging_index.publication_item", return_value=None), \
                patch("staging_index.current_media", return_value=None), \
                patch("staging_index.staged_by_name", return_value=None), \
                patch.object(LibraryJob, "source", return_value=source), \
                patch.object(LibraryJob, "optional_item", side_effect=observed), \
                patch.object(LibraryJob, "revalidate", return_value=True), \
                patch.object(LibraryJob, "request", side_effect=destination):
            self.deliver("verify")
            self.deliver("verify")
        read.assert_called_once()
        record = store.read(self.packages[0])
        self.assertEqual(record["step"], "done")
        self.assertEqual(mutations, [] if conflict else ["publish-new-file"])
        outcome = record["local"]["outcomes"]["0"]
        self.assertEqual(outcome["outcome"], "conflicted" if conflict else "created")
        if conflict:
            self.assertEqual(outcome["reason"], "DestinationChangedBeforePublish")

    def test_outstanding_package_survives_rollback_and_finishes_once_without_opening_prepared_peer(self):
        for conflict in (False, True):
            with self.subTest(conflict=conflict):
                self.create(sync="current")
                self.assign("import", "prepared")
                unsent = self.packages[1].data

                def stop_in_transport():
                    self.stop()

                with self.transport(send=stop_in_transport):
                    self.deliver("import")
                    self.deliver("import")
                self.http.open.assert_called_once()
                self.assert_reserved()
                with patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
                    self.run_parent()
                    self.assertEqual(self.decision()["status"], "stopping")
                    self.assertEqual(self.state["pipelinestages"], "status")
                    self.poll("JobProgress")
                    self.assert_reserved()
                    self.poll("JobEnd", TotalErrors=0)
                    self.assertEqual(store.read(self.packages[0])["step"], "readback")
                    self.assert_reserved()
                    self.run_parent()
                    self.assertEqual(store.read(self.packages[0])["step"], "verify")
                    self.verify_publication(conflict=conflict)
                    self.assert_reserved()
                    self.run_parent()
                self.assertIsNone(self.claim.data)
                self.assertFalse(self.decision()["pending"])
                self.assertEqual(self.state["phase"], "stopped")
                self.assertEqual(self.state["created"], "0" if conflict else "1")
                self.assertEqual(self.state["conflicted"], "1" if conflict else "0")
                self.assertEqual(self.state["writtenbytes"], "0" if conflict else "3")
                self.assertEqual(self.state["remaining"], "1")
                self.assertEqual(self.state["failed"], "0")
                self.assertEqual(self.packages[1].data, unsent)
                self.assertEqual(self.action(self.admin, "archive", archived=True)[0], 200)
                saved = dict(self.state)
                self.deliver("import", 1)
                self.deliver("verify")
                self.run_parent()
                self.assertEqual(self.state, saved)

    def test_only_confirmed_import_errors_count_as_failed_and_an_unanswered_peer_forces_review(self):
        for uncertain in (False, True):
            with self.subTest(uncertain=uncertain):
                self.create(sync="current")
                self.assign("status", "uncertain" if uncertain else "prepared")
                self.stop()
                self.run_parent()
                self.assertEqual(self.decision()["status"], "stopping")
                self.assert_reserved()
                self.poll("JobEnd", TotalErrors=1, FilesCreated=0)
                self.run_parent()
                self.assertEqual(self.state["failed"], "1")
                self.assertEqual(self.state["created"], "0")
                self.assertEqual(self.state["phase"], "review" if uncertain else "stopped")
                if uncertain:
                    self.assert_reserved()
                else:
                    self.assertEqual(self.state["remaining"], "1")
                    self.assertIsNone(self.claim.data)

    def test_selected_stop_fences_old_consumers_during_upgrade_and_disabled_rollback(self):
        self.create(legacy=True, sync="current")
        self.assign("prepared", "download", "package", "import")
        original = [blob.data for blob in self.packages]
        self.assertIn(self.container.metadata["phase"], controls.ACTIVE)
        job_overview.reconcile(self.blobs, self.blobs.list_containers())
        owner_before = self.state["submitter"]
        status, response = self.action(self.admin, "stop")
        self.assertEqual((status, response["phase"]), (202, "stopping"))
        self.assertNotIn(self.container.metadata["phase"], controls.ACTIVE)
        self.assertNotEqual(self.container.metadata["phase"], "preparing")
        decision = self.decision()
        self.assertEqual(decision["stop"]["actor"], self.admin_id)
        with patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"), patch.object(
                LibraryJob, "step") as copy, patch.object(pipeline_steps, "advance") as work:
            self.assertIn(self.uid, job_overview.dispatch(self.blobs))
            for attempt in range(2):
                for n, stage in enumerate(("import", "download", "package", "import")):
                    self.deliver(stage, n)
                self.run_parent()
            copy.assert_not_called()
            work.assert_not_called()
            self.send.assert_not_called()
            self.assertEqual(self.action(self.owner, "archive", archived=True)[0], 503)
        self.assertEqual([blob.data for blob in self.packages], original)
        self.assertEqual(self.decision()["stop"], decision["stop"])
        self.assertEqual(self.state["submitter"], owner_before)
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["remaining"], "4")
        self.assertEqual(self.state["failed"], "0")
        self.assertIsNone(self.claim.data)
        self.assertEqual(self.action(self.owner, "archive", archived=True)[0], 200)
        with patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
            self.assertNotIn(self.uid, job_overview.dispatch(self.blobs))
            self.assertTrue(self.decision()["archived"])
            self.assertEqual(request(self.blobs, self.owner)[1]["total"], 0)
            self.run_parent()
        self.assertEqual(self.action(self.admin, "archive", archived=False)[0], 200)
        self.assertEqual(self.state["phase"], "stopped")

    def test_active_other_job_and_its_download_are_unaffected(self):
        self.create(sync="current")
        self.assign("download")
        stopped = self.uid
        first = self.container
        self.stop()
        self.create(sync="current")
        self.assign("download")
        with patch.object(pipeline_steps, "advance", return_value=("package", 0)) as advance:
            self.deliver("download")
        advance.assert_called_once()
        self.assertEqual(store.read(self.packages[0])["step"], "package")
        self.assertTrue(job_worker.should_dispatch(self.blobs, self.container.metadata))
        self.assertEqual(self.decision()["status"], "open")
        job_worker.run_job(stopped)
        self.assertEqual(first.metadata["phase"], "stopped")
        self.assertEqual(json.loads(self.claim.data)["job"], self.uid)

    def test_enrolled_job_missing_decision_is_blocked_at_timer_parent_and_queue(self):
        self.create(sync="current")
        self.assign("download")
        self.blobs.get_blob_client("jobs", controls.CONTROL_PREFIX + self.uid + ".json").data = None
        with patch.object(LibraryJob, "step") as copy, patch.object(pipeline_steps, "advance") as work, \
                self.assertLogs(level="WARNING"):
            self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata))
            self.run_parent()
            self.deliver("download")
        copy.assert_not_called()
        work.assert_not_called()
        self.assertIsNotNone(self.claim.data)

    def test_no_direct_enumeration_lookahead_refill_or_late_recovery(self):
        self.create(sync="current")
        self.assign("prepared", known=False)
        self.job.guard.job_gate = job_gate.Gate(self.blobs, self.state)
        self.stop()
        with patch.object(self.job, "source") as source, patch.object(
                self.job, "optional_item") as target, patch.object(sync, "read_delta") as delta:
            for operation, args in (
                    (sync.resolve_page, (self.job, self.progress["sync"], self.progress)),
                    (pipeline_buffer.extend, (self.job, self.progress)),
                    (pipeline_parent.refill, (self.job, self.progress)),
                    (pipeline_parent.reconcile, (self.job, self.progress, Mock())),
                    (pipeline_buffer.release, (self.job, [store.read(self.packages[0])], 1))):
                with self.subTest(operation=operation.__name__), self.assertRaises(controls.Stopping):
                    operation(*args)
            self.run_parent()
            self.run_parent()
        self.assertEqual(self.state["remaining"], "unknown")
        self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata))
        self.assertFalse(controls.can_stop(self.state, self.decision()))
        source.assert_not_called()
        target.assert_not_called()
        delta.assert_not_called()
        self.send.assert_not_called()

    def test_all_direct_modes_keep_the_previous_delta_and_confirmed_outcome_counts(self):
        for mode in ("history", "current", "changes"):
            with self.subTest(mode=mode):
                self.create(sync=mode, versionmode="history" if mode == "history" else "current")
                prior = dict(job=str(uuid4()), link=DELTA + "?previous", mode="current")
                self.cursor.upload_blob(json.dumps(prior).encode())
                self.assign("prepared")
                self.progress["sync"].update(created=2, updated=1, skipped=1, failed=1, writtenbytes=75)
                self.progress["batch"]["documents"].append(dict(id="closed"))
                self.progress["outcomes"]["closed"] = dict(outcome="created", written=15)
                self.job.checkpoint(self.progress)
                self.stop()
                self.run_parent()
                self.assertEqual(self.state["phase"], "stopped")
                self.assertEqual(self.state["remaining"], "1")
                self.assertEqual(self.state["created"], "3")
                self.assertEqual(self.state["failed"], "1")
                self.assertEqual(self.state["writtenbytes"], "90")
                self.assertEqual(self.state["checkpoint"], "retained")
                self.assertEqual(json.loads(self.cursor.data), prior)
                self.assertEqual(self.cursor.etag, 1)

    def test_stop_wins_before_checkpoint_promotion(self):
        self.create(sync="current")
        progress = dict(sync=dict(sync.start(self.job), end=DELTA + "?complete"), inline=True, outcomes={},
                        folders={"": {"id": "root"}}, warnings={})
        self.job.checkpoint(progress)

        def at_last_boundary():
            self.stop()
            return settings()

        with patch.object(LibraryJob, "settings", side_effect=at_last_boundary), patch.object(sync, "promote") as promote:
            self.run_parent()
        self.assertEqual(self.decision()["status"], "stopped")
        self.assertEqual(self.state["remaining"], "0")
        self.assertIsNone(self.cursor.data)
        promote.assert_not_called()

    def test_completion_wins_and_restarts_at_last_write_without_duplicate_promotion(self):
        self.create(sync="current")
        progress = dict(sync=dict(sync.start(self.job), end=DELTA + "?complete"), inline=True, outcomes={},
                        folders={"": {"id": "root"}}, warnings={})
        self.job.checkpoint(progress)
        upload = self.cursor.upload_blob

        def lose_response(data, **options):
            self.assertIsNone(self.stop()["stop"])
            upload(data, **options)
            raise TimeoutError

        with patch.object(LibraryJob, "settings", return_value=settings()), patch.object(
                self.cursor, "upload_blob", side_effect=lose_response), self.assertRaises(TimeoutError):
            self.run_parent()
        self.assertEqual(self.decision()["status"], "completing")
        self.assertTrue(job_worker.should_dispatch(self.blobs, self.container.metadata))
        with patch.object(LibraryJob, "step") as fresh:
            self.run_parent()
            fresh.assert_not_called()
        self.assertEqual(self.decision()["status"], "final")
        self.assertIsNone(self.stop()["stop"])
        self.assertEqual(self.cursor.etag, 1)
        self.assertEqual(self.state["checkpoint"], "saved")
        self.assertEqual(self.state["phase"], "completed")
        self.assertIsNone(self.claim.data)

    def test_older_terminal_entry_cannot_release_another_jobs_new_claim(self):
        self.create(selected="4", created="1")
        self.stop()
        other = str(uuid4())
        self.claim.upload_blob(json.dumps(dict(job=other)).encode(), overwrite=True)
        self.run_parent()
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["remaining"], "3")
        self.assertEqual(json.loads(self.claim.data)["job"], other)

    def test_conditional_release_and_interrupted_terminal_save_are_replayed_only_for_original_parent(self):
        self.create(selected="4", created="1")
        self.stop()
        with patch.object(self.claim, "delete_blob", side_effect=ResourceModifiedError()), \
                self.assertRaises(ResourceModifiedError):
            self.run_parent()
        self.assertEqual(self.decision()["status"], "completing")
        self.assertTrue(job_worker.should_dispatch(self.blobs, self.container.metadata))
        with self.assertRaises(controls.Conflict):
            controls.decide(self.blobs, self.state, action="archive", actor=OWNER,
                            key=str(uuid4()), revision=self.decision()["revision"])
        self.run_parent()
        self.assertEqual(self.decision()["status"], "stopped")
        self.assertIsNone(self.claim.data)
        self.assertEqual(self.state["created"], "1")
        self.assertEqual(self.state["remaining"], "3")
