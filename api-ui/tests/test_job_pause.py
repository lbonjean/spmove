"""Owner decisions across parent, package and legacy document deliveries."""
import json
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

import job_control as controls
import job_gate
import job_worker
from library_job import LibraryJob
import library_sync as sync
import pipeline_steps
import pipeline_store as store
from test_library_copy import settings
from document_import import DocumentImport
from worker_stop_fixture import DELTA, WorkerStopFixture


class WorkerPauseTests(WorkerStopFixture):
    def decide(self, action="pause", **options):
        request = dict(action=action, actor=self.state["submitter"], key=str(uuid4()),
                       revision=self.decision()["revision"])
        request.update(options)
        return controls.decide(self.blobs, self.state, **request)

    def assert_status(self, status):
        value = self.decision()
        self.assertEqual(value["status"], status)
        self.assertEqual(controls.phase(self.state, value), self.state["phase"] if status == "open" else status)
        self.assertEqual(controls.can_resume(self.state, value), status == "paused")
        self.assertEqual(controls.can_pause(self.state, value), status == "open")
        self.assertEqual(controls.can_stop(self.state, value), status in ("open", "pausing", "paused"))
        self.assertEqual(job_worker.should_dispatch(self.blobs, self.container.metadata),
                         status in ("open", "pausing", "stopping"))

    def test_only_owner_can_pause_or_resume_an_active_library_copy(self):
        for kind, phase in (("document", "requested"), ("library", "inventory-requested"),
                            ("library", "inventorying"), ("library", "preview"), ("library", "completed")):
            with self.subTest(kind=kind, phase=phase):
                self.create(kind=kind, phase=phase)
                self.assertFalse(controls.can_pause(self.state, self.decision()))
                with self.assertRaises(PermissionError if kind == "document" else controls.Conflict):
                    self.decide()
        self.create()
        with self.assertRaises(PermissionError):
            self.decide(actor=self.admin_id)
        self.decide()
        with self.assertRaises(controls.Conflict):
            self.decide("resume")
        self.run_parent()
        self.assert_status("paused")
        with self.assertRaises(PermissionError):
            self.decide("resume", actor=self.admin_id)
        with self.assertRaises(controls.Conflict):
            self.decide("archive")
        self.assert_reserved()

    def test_decisions_are_idempotent_only_while_their_effect_is_current(self):
        self.create()
        pause_key, resume_key = str(uuid4()), str(uuid4())
        first = self.decide(key=pause_key)
        self.assertEqual(first["revision"], 1)
        self.assertEqual(self.decide(key=pause_key, revision=0), first)
        self.run_parent()
        self.assertEqual(self.decide(key=pause_key, revision=0)["revision"], 2)
        with self.assertRaises(controls.Conflict):
            self.decide("resume", revision=1)
        resumed = self.decide("resume", key=resume_key)
        self.assertEqual(resumed["revision"], 3)
        self.assertEqual(self.decide("resume", key=resume_key, revision=2), resumed)
        with self.assertRaises(controls.Conflict):
            self.decide(key=pause_key, revision=0)
        self.decide()
        self.run_parent()
        with self.assertRaises(controls.Conflict):
            self.decide("resume", key=resume_key, revision=2)
        self.assert_status("paused")
        prefix = "job-control-history/v1/" + self.uid + "/"
        events = [json.loads(b.data) for (_, name), b in self.blobs.blobs.items()
                  if name.startswith(prefix) and b.data]
        self.assertEqual([(e["action"], e["revision"]) for e in events],
                         [("pause", 1), ("resume", 3), ("pause", 4)])

    def test_queued_pause_needs_no_claim_and_disabled_controls_still_honor_it(self):
        self.create(phase="requested", claim=False, sync="current")
        self.assert_status("open")
        self.assertTrue(self.decide()["pause"]["queued"])
        self.assert_status("pausing")
        with patch.object(LibraryJob, "step") as copy, patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
            self.run_parent()
            self.assert_status("paused")
            self.run_parent()
            with self.assertRaises(controls.Unavailable):
                self.decide("resume")
            copy.assert_not_called()
        self.assertEqual(self.container.metadata["phase"], "control-v1/requested")
        self.assertNotIn("ended", self.state)
        self.assertIsNone(self.claim.data)
        self.assertIsNone(self.cursor.data)
        reads = self.blobs.cost["read"]
        self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata, decision={"status": "paused"}))
        self.assertEqual(self.blobs.cost["read"], reads)
        self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata, decision={"status": "open"}))
        self.decide("resume")
        self.assert_status("open")
        with patch.object(LibraryJob, "step") as copy:
            self.run_parent()
            copy.assert_called_once()

    def test_paused_queue_deliveries_cannot_download_stage_or_import(self):
        for mode in ("current", "history", "changes"):
            with self.subTest(mode=mode):
                self.create(sync=mode, versionmode="history" if mode == "history" else "current",
                            checkpoint="prior", retryafter="2099-12-01T01:02:03+00:00")
                previous = dict(job=str(uuid4()), link=DELTA + "?previous", mode="current")
                self.cursor.upload_blob(json.dumps(previous).encode())
                stages = ("download", "package", "prepared", "import")
                self.assign(*stages)
                self.progress["sync"].update(created=2, failed=1, writtenbytes=12)
                self.job.checkpoint(self.progress)
                original = [blob.data for blob in self.packages]
                self.decide()
                with patch.object(pipeline_steps, "advance") as work, patch.object(LibraryJob, "step") as copy:
                    for _ in range(2):
                        for n, stage in enumerate(stages):
                            self.deliver(stage, n)
                        self.run_parent()
                    work.assert_not_called()
                    copy.assert_not_called()
                self.assert_status("paused")
                self.assert_reserved()
                self.send.assert_not_called()
                self.assertEqual(self.state["created"], "2")
                self.assertEqual(self.state["writtenbytes"], "12")
                self.assertEqual(self.state["retryafter"], "2099-12-01T01:02:03+00:00")
                self.assertEqual(self.state["checkpoint"], "prior")
                self.assertEqual(self.job.progress(), self.progress)
                self.assertEqual([blob.data for blob in self.packages], original)
                self.assertEqual(json.loads(self.cursor.data), previous)
                self.assertEqual(self.cursor.etag, 1)
                self.decide("resume")
                self.assert_status("open")
                self.assert_reserved()
                with patch.object(pipeline_steps, "advance", return_value=("package", 0)) as work:
                    self.deliver("download")
                    self.deliver("download")
                    work.assert_called_once()
                self.assertEqual(store.read(self.packages[0])["step"], "package")
                self.send.reset_mock()

    def test_clean_unsent_journal_resumes_once_after_pause_immediately_before_transport(self):
        self.create(sync="current")
        self.assign("import")
        with self.transport(before=self.decide):
            self.deliver("import")
            self.deliver("import")
            self.run_parent()
        self.http.open.assert_not_called()
        self.assertEqual(store.read(self.packages[0])["local"]["package"]["import"]["unsent"], "yes")
        self.assertFalse(self.decision()["pending"])
        self.assert_status("paused")
        self.decide("resume")
        with self.transport():
            self.deliver("import")
            self.deliver("import")
        self.http.open.assert_called_once()
        self.assertEqual(store.read(self.packages[0])["step"], "status")
        self.assert_reserved()

    def test_pause_during_send_settles_original_receipt_once_before_resume(self):
        self.create(sync="current")
        self.assign("import", "prepared")
        unsent = self.packages[1].data

        def while_sending():
            self.assertEqual(list(self.decision()["pending"].values()), ["pipeline"])
            self.decide()

        with self.transport(send=while_sending):
            self.deliver("import")
            self.deliver("import")
        self.http.open.assert_called_once()
        with patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
            self.run_parent()
            self.assert_status("pausing")
            self.assert_reserved()
            self.poll("JobProgress")
            self.poll("JobEnd", TotalErrors=0)
            self.run_parent()
            self.assert_status("pausing")
            self.verify_publication()
            self.run_parent()
        self.assert_status("paused")
        self.assert_reserved()
        self.assertFalse(self.decision()["pending"])
        self.assertEqual(self.state["created"], "1")
        self.assertEqual(self.state["writtenbytes"], "3")
        self.assertEqual(self.packages[1].data, unsent)
        settled = self.packages[0].data
        self.decide("resume")
        with patch.object(pipeline_steps, "advance") as work:
            for stage in ("import", "status", "verify"):
                self.deliver(stage)
            work.assert_not_called()
        self.assertEqual(self.packages[0].data, settled)
        self.assert_reserved()

        def coordinate():
            with patch.object(LibraryJob, "settings", return_value=settings()), \
                    patch.object(LibraryJob, "source") as source, patch.object(DocumentImport, "request") as service, \
                    patch.object(DocumentImport, "submit") as submit:
                self.run_parent()
                source.assert_not_called()
                service.assert_not_called()
                submit.assert_not_called()

        coordinate()
        self.assertEqual(self.state["created"], "1")
        self.assertEqual(store.read(self.packages[1])["step"], "import")
        with self.transport():
            self.deliver("import", 1)
            self.deliver("import", 1)
        self.http.open.assert_called_once()
        self.poll("JobEnd", n=1, TotalErrors=0)
        coordinate()
        self.verify_publication(1)
        coordinate()
        self.assertEqual(self.packages[0].data, settled)
        self.assertEqual(self.state["phase"], "completed")
        self.assertEqual(self.state["created"], "2")
        self.assertEqual(self.state["writtenbytes"], "6")
        self.assertEqual(self.cursor.etag, 1)
        self.assertIsNone(self.claim.data)

    def test_lost_receipt_makes_resume_unsafe_and_keeps_the_claim(self):
        self.create(sync="current")
        self.assign("import")

        def lose_response():
            self.decide()
            raise TimeoutError

        with self.transport(send=lose_response):
            self.deliver("import")
            self.run_parent()
            self.run_parent()
            self.deliver("import")
        self.http.open.assert_called_once()
        self.assert_status("review")
        self.assertEqual(len(self.decision()["pending"]), 1)
        self.assert_reserved()
        with self.assertRaises(controls.Conflict):
            self.decide("resume")

    def test_stop_overrides_both_pause_states_and_cannot_be_undone(self):
        for drain in (False, True):
            with self.subTest(drain=drain):
                self.create(sync="current")
                self.assign("prepared")
                self.decide()
                if drain:
                    self.run_parent()
                self.assert_status("paused" if drain else "pausing")
                self.stop()
                self.assert_status("stopping")
                self.run_parent()
                self.assert_status("stopped")
                self.assertEqual(self.state["remaining"], "1")
                self.assertIsNone(self.claim.data)
                self.assertTrue(controls.can_archive(self.state, self.decision()))
                with self.assertRaises(controls.Conflict):
                    self.decide("resume")

    def test_selected_job_retains_scope_and_owner_resume_obeys_the_installation_pause(self):
        import selection_scope
        from selection_rules import Rules
        from test_selection_rules import choice

        self.create(legacy=True, sync="current", phase="requested", sourcedrive="src", sourceclient="reader")
        self.job.state.update(selection_scope.freeze(self.job, Rules("src", [choice("projects")])))
        controls.initialize(self.blobs, self.job.state)
        self.container.set_container_metadata(controls.control_record(self.job.state))
        scope = self.decision()["scope"]
        self.assertEqual(self.container.metadata["phase"], "selected-v1/control-v1/requested")
        self.decide()
        installation = self.blobs.get_container_client("spmove-ui")
        installation.set_container_metadata(dict(policy=json.dumps(dict(self.policy, selection="paused"))))
        with patch.object(LibraryJob, "step") as copy:
            self.run_parent()
            self.assert_status("paused")
            self.decide("resume")
            self.assertEqual(self.decision()["scope"], scope)
            self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata))
            self.run_parent()
            copy.assert_not_called()
            self.assertEqual(self.container.metadata["phase"], "selected-v1/control-v1/requested")
            installation.set_container_metadata(dict(policy=json.dumps(dict(self.policy, selection="direct"))))
            self.assert_status("open")
            self.run_parent()
            copy.assert_called_once()

    def test_legacy_unsent_child_is_held_with_its_parent_and_reusable_after_resume(self):
        self.legacy_child("requested")
        self.decide()
        self.assertEqual(self.document.metadata["phase"], "control-v1/requested")
        with patch.object(DocumentImport, "submit") as submit:
            for _ in range(2):
                self.assertFalse(job_worker.should_dispatch(self.blobs, self.document.metadata))
                job_worker.run_job(self.child)
                self.run_parent()
            submit.assert_not_called()
            self.assert_status("paused")
            self.assert_reserved()
            self.assertEqual(self.document.metadata["phase"], "control-v1/requested")
            self.decide("resume")
            self.assertTrue(job_worker.should_dispatch(self.blobs, self.document.metadata))
            job_worker.run_job(self.child)
            submit.assert_called_once()

    def test_busy_package_lease_delays_pause_even_before_dispatch(self):
        self.create(sync="current")
        self.assign("download")
        self.decide()
        with patch.object(store, "locked", return_value=MagicMock(__enter__=Mock(return_value=None))):
            self.run_parent()
            self.assert_status("pausing")
            with self.assertRaises(controls.Conflict):
                self.decide("resume")
        self.run_parent()
        self.assert_status("paused")
        self.assert_reserved()

    def test_terminal_stop_wins_race_with_quiet_parent_save(self):
        self.create(sync="current")
        self.assign("prepared")
        self.decide()
        write = self.container.set_container_metadata

        def stop_after_write(metadata, **kwargs):
            write(metadata, **kwargs)
            self.stop()

        with patch.object(self.container, "set_container_metadata", side_effect=stop_after_write):
            self.run_parent()
        self.assert_status("stopping")
        self.assert_reserved()
        self.run_parent()
        self.assert_status("stopped")
        self.assertIsNone(self.claim.data)

    def test_pause_wins_race_with_promotion_then_resume_advances_the_delta_exactly_once(self):
        self.create(sync="current")
        progress = dict(sync=dict(sync.start(self.job), end=DELTA + "?complete"), inline=True, outcomes={},
                        folders={"": {"id": "root"}}, warnings={})
        self.job.checkpoint(progress)
        control = self.blobs.get_blob_client("jobs", controls.CONTROL_PREFIX + self.uid + ".json")
        write = control.upload_blob

        def pause_before_completion(data, **options):
            if json.loads(data)["status"] == "completing":
                self.decide()
            write(data, **options)

        with patch.object(LibraryJob, "settings", return_value=settings()):
            with patch.object(control, "upload_blob", side_effect=pause_before_completion):
                self.run_parent()
            self.assert_status("paused")
            self.assert_reserved()
            self.assertIsNone(self.cursor.data)
            self.run_parent()
            self.assertIsNone(self.cursor.data)
            self.decide("resume")
            self.run_parent()
            with patch("library_document.cleanup_retained"):
                self.run_parent()
        self.assertEqual(self.decision()["status"], "final")
        self.assertEqual(self.state["phase"], "completed")
        self.assertEqual(json.loads(self.cursor.data)["link"], DELTA + "?complete")
        self.assertEqual(self.cursor.etag, 1)
        self.assertIsNone(self.claim.data)

    def test_existing_temporary_parser_setting_is_restored_before_pause_becomes_visible(self):
        self.create(sync="current", parserrestore="pending")
        self.decide()
        with patch("destination_settings.restore_parser") as restore:
            self.run_parent()
            self.run_parent()
        restore.assert_called_once()
        self.assertEqual(restore.call_args.args[0].job, self.uid)
        self.assertEqual(self.state["parserrestore"], "done")
        self.assert_status("paused")
        self.assert_reserved()

    def test_lost_or_foreign_claim_cannot_be_replaced_during_pause_or_resume(self):
        for settled in (True, False):
            for foreign in (True, False):
                with self.subTest(settled=settled, foreign=foreign):
                    self.create(sync="current")
                    self.assign("prepared")
                    self.decide()
                    if settled:
                        self.run_parent()
                        self.assert_status("paused")
                    other = json.dumps(dict(job=str(uuid4()))).encode() if foreign else None
                    self.claim.data = other
                    self.run_parent()
                    self.assert_status("paused" if settled else "review")
                    with self.assertRaises(controls.Conflict):
                        self.decide("resume")
                    self.assertEqual(self.claim.data, other)
                    if settled:
                        self.stop()
                        self.run_parent()
                        self.assertEqual(self.claim.data, other)

    def test_preexisting_write_reservation_keeps_its_evidence_and_blocks_new_writes(self):
        self.create()
        gate = job_gate.Gate(self.blobs, self.state)
        with self.assertRaises(TimeoutError), gate.write(self.uid, "add", "target", b"fixture"):
            self.decide()
            raise TimeoutError
        with self.assertRaises(controls.Stopping), gate.write(self.uid, "add", "other", b"work"):
            self.fail("A new destination write was admitted after pause")
        self.run_parent()
        self.assert_status("review")
        self.assertEqual(list(self.decision()["pending"].values()), ["write"])
        self.assert_reserved()

    def test_queue_that_acquired_its_first_claim_must_still_own_it_to_resume(self):
        from library_job import claim_destination
        self.create(phase="requested", claim=False, sync="current")
        self.assertTrue(self.decide()["pause"]["queued"])
        claim_destination(self.blobs, self.state)
        self.run_parent()
        self.assert_status("paused")
        self.assertFalse(self.decision()["pause"]["queued"])
        self.assert_reserved()
        self.claim.data = None
        with self.assertRaises(controls.Conflict):
            self.decide("resume")

    def test_corrupted_pause_or_claimless_progress_cannot_be_resumed(self):
        self.create(phase="requested", sync="current", claim=False)
        self.job.checkpoint(dict(sync=sync.start(self.job), inline=True, outcomes={}))
        self.decide()
        self.run_parent()
        self.assert_status("review")
        self.create(sync="current")
        self.decide()
        self.run_parent()
        original = self.decision()
        control = self.blobs.get_blob_client("jobs", controls.CONTROL_PREFIX + self.uid + ".json")
        forged = dict(original["pause"]["event"], actor=self.admin_id)
        for override in (dict(pause=None), dict(pause=dict(original["pause"], queued="true")),
                         dict(pause=dict(original["pause"], event=forged)),
                         dict(pending={str(uuid4()): "pipeline"}), dict(revision=0)):
            with self.subTest(field=next(iter(override))):
                control.data = json.dumps(dict(original, **override)).encode()
                with self.assertRaises(controls.Unavailable):
                    self.decide("resume")
                with patch.object(LibraryJob, "step") as copy, self.assertLogs(level="WARNING"):
                    self.run_parent()
                    copy.assert_not_called()

    def test_lost_pause_acknowledgement_and_restart_replay_one_event_without_new_work(self):
        self.create(sync="current")
        self.assign("prepared")
        control = self.blobs.get_blob_client("jobs", controls.CONTROL_PREFIX + self.uid + ".json")
        write = control.upload_blob
        key = str(uuid4())

        def lose_response(data, **options):
            write(data, **options)
            raise TimeoutError

        with patch.object(control, "upload_blob", side_effect=lose_response), self.assertRaises(TimeoutError):
            self.decide(key=key)
        self.assert_status("pausing")
        self.assertEqual(self.decision()["audit"]["key"], key)
        with patch.object(LibraryJob, "step") as copy:
            self.run_parent()
            self.assert_status("paused")
            stable = self.decide(key=key, revision=0)
            self.run_parent()
            copy.assert_not_called()
        self.assertIsNone(stable["audit"])
        self.assertEqual(stable["revision"], 2)
        self.assertEqual(stable, self.decision())
        self.assert_reserved()
        self.send.assert_not_called()

    def test_restart_finishes_pause_after_metadata_delivery_is_interrupted(self):
        self.create(sync="current")
        self.assign("prepared")
        self.decide()
        with patch.object(job_gate.Gate, "pause_ready", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.run_parent()
        self.assert_status("pausing")
        self.assert_reserved()
        with self.assertRaises(controls.Conflict):
            self.decide("resume")
        self.run_parent()
        self.assert_status("paused")
        self.decide("resume")
        self.assert_status("open")
        self.assert_reserved()

    def test_decision_winning_the_error_handler_cannot_be_overwritten_by_failure(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                self.create(sync="current")
                decide = self.stop if stop else self.decide

                def fail_after_decision(_):
                    decide()
                    raise ValueError("InvalidLibraryPath")

                with patch.object(LibraryJob, "step", side_effect=fail_after_decision):
                    self.run_parent()
                self.assert_status("stopping" if stop else "pausing")
                self.assert_reserved()
                self.run_parent()
                self.assert_status("stopped" if stop else "paused")

    def test_lost_quiet_state_response_leaves_one_metadata_write_and_no_spurious_retry(self):
        self.create(sync="current")
        self.decide()
        before = self.container.etag
        control = self.blobs.get_blob_client("jobs", controls.CONTROL_PREFIX + self.uid + ".json")
        write = control.upload_blob

        def lose_response(data, **options):
            write(data, **options)
            raise TimeoutError

        with patch.object(control, "upload_blob", side_effect=lose_response):
            self.run_parent()
        self.assert_status("paused")
        self.assertEqual(self.container.etag, before + 1)
        self.assertNotIn("stopchecks", self.state)
        self.assert_reserved()
