"""Lease races, independent writes, mixed versions and retained import evidence."""
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID, uuid4, uuid5

from azure.core.exceptions import HttpResponseError, ResourceModifiedError

from checkpoint import stage_revision
import job_control as controls
import job_gate
import job_worker
import library_sync as sync
from library_job import LibraryJob
import library_package
from library_package import Package
import pipeline_steps
import pipeline_store as store
from source_inventory import SourceGraph
from test_library_copy import settings
from trial_import import Trial, TrialError
from worker_stop_fixture import DELTA, WorkerStopFixture


class RecoveryTests(WorkerStopFixture):
    def legacy_child(self, phase):
        self.create(legacy=True, selected="1")
        controls.initialize(self.blobs, self.state)
        row = dict(id="item", etag="source-tag", path="test.txt", versions=[dict(bytes=3)])
        self.child = str(uuid5(UUID(self.uid), row["id"]))
        service = dict(self.state, job=self.child, kind="library-document", parent=self.uid, phase=phase,
                       sourceitem=row["id"], sourceetag=row["etag"], file=row["path"])
        if phase == "submitted":
            service["importid"] = str(uuid4())
        name = "spmove-job-" + self.child
        self.blobs.create_container(name, service)
        self.document = self.blobs.get_container_client(name)
        self.job.report("library-inventory.json", dict(documents=[row]))
        self.job.checkpoint(dict(folders={"": {"id": "root"}}, warnings={},
                                 outcomes={"item": dict(child=self.child)}))

    def test_unprotected_legacy_child_must_yield_before_a_stop_can_be_accepted(self):
        self.legacy_child("requested")
        with patch.object(self.document, "set_container_metadata", side_effect=ResourceModifiedError()), \
                self.assertRaises(controls.Conflict):
            self.stop()
        self.assertIsNone(self.decision()["stop"])
        self.stop()
        self.assertNotIn(self.container.metadata["phase"], controls.ACTIVE)
        self.assertNotIn(self.document.metadata["phase"], controls.ACTIVE)
        self.assertFalse(job_worker.should_dispatch(self.blobs, self.document.metadata))
        with patch.object(Trial, "submit") as submit, patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
            job_worker.run_job(self.child)
            self.run_parent()
            job_worker.run_job(self.child)
            self.run_parent()
            submit.assert_not_called()
        self.assertEqual(self.document.metadata["phase"], "stopped")
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["remaining"], "1")
        self.assertIsNone(self.claim.data)

    def test_still_leased_legacy_dispatch_waits_before_abandoned_journal_goes_to_review(self):
        self.legacy_child("dispatching")
        self.stop()
        busy = HttpResponseError()
        busy.error_code = "LeaseAlreadyPresent"
        with patch.object(self.document, "acquire_lease", side_effect=busy):
            self.run_parent()
        self.assertEqual(self.decision()["status"], "stopping")
        self.assert_reserved()
        with patch.object(Trial, "submit") as submit, patch.object(Trial, "read_back") as recover:
            job_worker.run_job(self.child)
            self.run_parent()
            submit.assert_not_called()
            recover.assert_not_called()
        self.assertEqual(self.decision()["status"], "review")
        self.assert_reserved()

    def test_only_the_assigned_submitted_legacy_child_can_receive_polls(self):
        self.legacy_child("submitted")
        self.stop()
        imported = self.document.metadata["importid"]
        forged = str(uuid4())
        self.blobs.create_container("spmove-job-" + forged, dict(self.document.metadata, job=forged))
        self.run_parent()
        self.assert_reserved()
        self.assertTrue(job_worker.should_dispatch(self.blobs, self.document.metadata))
        reply = dict(Logs=[dict(JobId=imported, Event="JobEnd", TotalErrors=1)])
        with patch.object(Trial, "request", return_value=reply) as poll, patch.object(Trial, "submit") as submit:
            for key in (forged, self.child, self.child):
                job_worker.run_job(key)
            self.run_parent()
        poll.assert_called_once()
        submit.assert_not_called()
        self.assertEqual(self.document.metadata["phase"], "failed")
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["failed"], "1")
        self.assertEqual(self.state["remaining"], "0")
        self.assertIsNone(self.claim.data)

    def test_independent_destination_write_requires_open_decision_after_token_acquisition(self):
        self.create(sync="current")
        self.job.guard.job_gate = job_gate.Gate(self.blobs, self.state)
        self.job.http = MagicMock()

        def late_stop(*args):
            self.stop()
            return Mock(token="fixture")

        self.credential.get_token.side_effect = late_stop
        with self.assertRaises(controls.Stopping):
            self.job.request("create-library-folder", "https://graph.microsoft.com/v1.0/drives/test/root/children",
                             {"name": "new"})
        self.job.http.open.assert_not_called()
        self.run_parent()
        self.assertEqual(self.decision()["status"], "stopped")
        self.assertFalse(self.decision()["pending"])

    def test_an_unanswered_independent_write_keeps_its_private_reservation(self):
        self.create(sync="current")
        self.job.guard.job_gate = job_gate.Gate(self.blobs, self.state)
        self.job.http = MagicMock()

        def interrupted(*args, **kwargs):
            self.stop()
            raise TimeoutError

        self.job.http.open.side_effect = interrupted
        with self.assertRaises(TimeoutError):
            self.job.request("folder-field-write", "https://graph.microsoft.com/v1.0/drives/test/items/1",
                             {"field": "private-value"}, method="PATCH", etag="matching")
        self.run_parent()
        self.assertEqual(self.state["phase"], "review")
        self.assertEqual(list(self.decision()["pending"].values()), ["write"])
        self.assertNotIn("private-value", json.dumps(self.decision()))
        self.assert_reserved()

    def test_queue_crash_before_the_dispatch_journal_is_proven_unsent_on_its_own_lease(self):
        self.create(sync="current")
        self.assign("import")
        key = self.progress["pipeline"][0]["child"]
        job_gate.Gate(self.blobs, self.state, pipeline=True).reserve(key, "pipeline")
        self.stop()
        self.run_parent()
        self.assertEqual(self.state["phase"], "stopped")
        self.assertFalse(self.decision()["pending"])
        self.assertEqual(self.state["remaining"], "1")
        self.assertIsNone(self.claim.data)
        self.send.assert_not_called()

    def test_queue_waits_for_a_live_sender_and_recovers_the_ack_before_the_next_stage(self):
        self.create(sync="current")
        self.assign("uncertain")
        data = self.update_stage(step="import")
        job_gate.Gate(self.blobs, self.state, pipeline=True).reserve(data["key"], "pipeline")
        self.stop()
        with patch.object(store, "locked", return_value=MagicMock(__enter__=Mock(return_value=None))):
            self.run_parent()
        self.assertEqual(self.decision()["status"], "stopping")
        self.assert_reserved()
        imported = str(uuid4())
        data["local"]["package"]["import"].update(phase="submitted", importid=imported)
        self.update_stage(local=data["local"])
        with patch.object(Package, "submit") as submit:
            self.run_parent()
            self.assertEqual(store.read(self.packages[0])["step"], "status")
            self.deliver("import")
            with patch.object(Trial, "request", return_value=dict(Logs=[
                    dict(JobId=imported, Event="JobEnd", TotalErrors=1)])):
                self.deliver("status")
            self.run_parent()
            submit.assert_not_called()
        self.assertFalse(self.decision()["pending"])
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["failed"], "1")
        self.assertIsNone(self.claim.data)

    def test_stale_or_mismatched_import_cannot_be_polled_or_published(self):
        for stage in ("status", "verify"):
            for changed in ("assignment", "identity", "acknowledgement"):
                with self.subTest(stage=stage, changed=changed):
                    self.create(sync="current")
                    self.assign(stage)
                    self.stop()
                    data = store.read(self.packages[0])
                    service = data["local"]["package"]["import"]
                    if changed == "assignment":
                        self.progress["batch"]["documents"][0]["etag"] = "changed"
                        self.job.checkpoint(self.progress)
                    elif changed == "identity":
                        service["submitter"] = str(uuid4())
                    else:
                        del service["importid"]
                    self.update_stage(local=data["local"])
                    with patch.object(pipeline_steps, "advance") as work:
                        self.deliver(stage)
                        self.run_parent()
                        work.assert_not_called()
                    self.assertEqual(self.decision()["status"], "review")
                    self.assert_reserved()

    def test_interrupted_checkpoint_with_another_owner_is_retained_and_never_promoted_by_retry(self):
        self.create(sync="current")
        self.job.checkpoint(dict(sync=dict(sync.start(self.job), end=DELTA + "?complete"), inline=True,
                                 outcomes={}, folders={"": {"id": "root"}}, warnings={}))
        prior = dict(job=str(uuid4()), link=DELTA + "?other", mode="current")
        upload = self.cursor.upload_blob

        def conflict(data, **options):
            upload(json.dumps(prior).encode())
            raise ResourceModifiedError()

        with patch.object(LibraryJob, "settings", return_value=settings()), \
                patch.object(self.cursor, "upload_blob", side_effect=conflict) as attempt:
            self.run_parent()
            self.run_parent()
            attempt.assert_called_once()
        self.assertEqual(self.decision()["status"], "final")
        self.assertEqual(self.state["phase"], "failed")
        self.assertEqual(self.state["error"], "DeltaCheckpointChanged")
        self.assertEqual(self.state["checkpoint"], "retained")
        self.assertEqual(json.loads(self.cursor.data), prior)
        self.assertIsNone(self.claim.data)

    def test_legacy_parser_restoration_makes_a_completed_job_archivable_once_safe(self):
        self.create(phase="completed", parserrestore="pending")
        self.assertEqual(self.decision()["status"], "review")
        self.assert_reserved()
        with patch("parser_trial.parser") as restore, patch("library_document.cleanup_retained"):
            self.run_parent()
            restore.assert_called_once()
            self.assertIs(restore.call_args.args[1], False)
        self.assertEqual(self.state["parserrestore"], "done")
        self.assertEqual(self.decision()["status"], "final")
        self.assertTrue(controls.can_archive(self.state, self.decision()))
        self.assertIsNone(self.claim.data)

    def test_completed_legacy_label_does_not_override_an_unresolved_claim(self):
        self.create(legacy=True, phase="completed")
        controls.initialize(self.blobs, self.state)
        self.assertEqual(self.decision()["status"], "review")
        self.assert_reserved()

    def test_unmatched_destination_or_missing_record_never_releases_the_original_claim(self):
        self.create(sync="current")
        self.assign("status")
        key = self.progress["pipeline"][0]["child"]
        self.progress["notified"] = {key: {"stage": "status", "at": 1}}
        self.job.checkpoint(self.progress)
        self.stop()
        self.packages[0].data = None
        self.run_parent()
        self.assertEqual(self.state["phase"], "review")
        self.assertEqual(self.state["remaining"], "unknown")
        self.assert_reserved()

    def test_control_reads_are_bounded_by_elapsed_time_and_never_by_document_count(self):
        self.create(sync="current")
        with patch.object(job_gate, "monotonic", return_value=10) as clock:
            self.job.guard.job_gate = job_gate.Gate(self.blobs, self.state)
            self.blobs.cost.clear()
            for _ in range(5000):
                job_gate.check(self.job)
                job_gate.release(self.job, self.uid)
            self.assertFalse(self.blobs.cost)
            clock.return_value += 2
            for _ in range(5000):
                job_gate.check(self.job)
            self.assertEqual(self.blobs.cost, {"read": 1})
            job_gate.check(self.job, force=True)
            self.assertEqual(self.blobs.cost, {"read": 2})

    def test_long_read_and_staging_stop_at_the_existing_stream_boundaries(self):
        self.create(sync="history")
        with patch.object(job_gate, "monotonic", return_value=10) as clock:
            gate = job_gate.Gate(self.blobs, self.state)
            self.job.guard.job_gate = gate
            source = SourceGraph.__new__(SourceGraph)
            source.token = "fixture"
            source.read_boundary = gate.check
            reader = source.independent_reader()
            reader.http = MagicMock()
            chunks = job_gate.guarded_chunks(self.job, [b"first", b"second"])
            self.assertEqual(next(chunks), b"first")
            source.open = Mock(return_value=BytesIO(b"abcdefgh"))
            blob = Mock()
            blob.get_blob_properties.return_value = None
            blob.get_block_list.return_value = [], []

            def stop_after_first_block(**kwargs):
                self.stop()
                clock.return_value += 3

            blob.stage_block.side_effect = stop_after_first_block
            with patch("checkpoint.BLOCK", 4), self.assertRaises(controls.Stopping):
                stage_revision(blob, source, "fixture", dict(bytes=8, trustImport=True), {})
            blob.stage_block.assert_called_once()
            blob.commit_block_list.assert_not_called()
            with self.assertRaises(controls.Stopping):
                next(chunks)
            with self.assertRaises(controls.Stopping):
                reader.open("https://graph.microsoft.com/v1.0/drives/source/items/item/content")
            reader.http.open.assert_not_called()

    def test_legacy_inline_import_is_polled_once_per_delivery_and_never_resubmitted(self):
        self.create(selected="4")
        row = dict(id="item", etag="source-tag", path="test.txt", versions=[dict(bytes=3)])
        self.job.report("library-inventory.json", dict(documents=[row]))
        progress = dict(inline=True, outcomes={}, warnings={}, folders={"": {"id": "root"}})
        library_package.initialize(self.job, progress, [row])
        work = progress["package"]
        service = dict(progress["outcomes"]["item"]["import"], phase="submitted",
                       job=work["child"], importid=str(uuid4()))
        work["import"] = service
        self.job.checkpoint(progress)
        job_gate.Gate(self.blobs, self.state).reserve(work["child"], "inline")
        self.stop()
        replies = [dict(Logs=[], NextToken=37), dict(Logs=[
            dict(JobId=service["importid"], Event="JobEnd", TotalErrors=1)])]
        with patch.object(Trial, "request", side_effect=replies) as polls, \
                patch.object(Trial, "submit") as submit, patch("next_reads.read_ahead") as reads:
            self.run_parent()
            self.assert_reserved()
            self.assertEqual(self.decision()["status"], "stopping")
            self.run_parent()
            self.run_parent()
            reads.assert_not_called()
            submit.assert_not_called()
        self.assertEqual(polls.call_count, 2)
        self.assertIn("nextToken=37", polls.call_args.args[1])
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["failed"], "1")
        self.assertEqual(self.state["remaining"], "3")
        self.assertFalse(self.decision()["pending"])
        self.assertIsNone(self.claim.data)

    def test_unavailable_status_requires_review_and_keeps_evidence_without_polling_again(self):
        self.create(sync="current")
        self.assign("status")
        self.stop()
        with patch.object(Trial, "request", side_effect=TrialError("HTTP500")) as poll:
            self.deliver("status")
            journal = self.packages[0].data
            self.run_parent()
            self.deliver("status")
            self.run_parent()
        poll.assert_called_once()
        self.assertEqual(self.packages[0].data, journal)
        self.assertEqual(self.decision()["status"], "review")
        self.assert_reserved()

    def test_staged_history_still_requires_the_original_destination_etag(self):
        self.create(sync="history", versionmode="history")
        self.assign("verify")
        group = self.progress["pipeline"][0]
        group.update(upgrades={"0": dict(id="previous", etag="unchanged")}, trustImport=True)
        self.job.checkpoint(self.progress)
        local = store.read(self.packages[0])["local"]
        local["package"]["historyStaging"] = True
        local["package"]["import"].update(phase="verified", cleaned="yes")
        service = local["outcomes"]["0"]["import"]
        service.update(phase="verified", destinationetag="verified")
        Trial(service, self.blobs, self.credential).report("intent.json", dict(target=dict(fileId=str(uuid4()))))
        self.update_stage(step="staged", local=local)
        self.stop()
        source = Mock(pressure=None)
        source.metadata.return_value = {"eTag": "source-tag"}
        with patch.object(LibraryJob, "source", return_value=source), \
                patch.object(LibraryJob, "optional_item", return_value=dict(id="previous", eTag="edited")), \
                patch.object(Trial, "request") as mutation:
            self.run_parent()
            self.run_parent()
            mutation.assert_not_called()
        self.assertEqual(self.state["phase"], "stopped")
        self.assertEqual(self.state["conflicted"], "1")
        self.assertEqual(self.state["updated"], "0")
        self.assertEqual(self.state["remaining"], "0")
        self.assertEqual(self.job.progress()["outcomes"]["0"]["reason"], "DestinationChangedBeforePublish")
        self.assertIsNone(self.claim.data)

    def test_protected_history_restoration_never_overwrites_a_competing_item(self):
        for occupied in (False, True):
            with self.subTest(occupied=occupied):
                self.create(sync="history", versionmode="history")
                self.assign("verify")
                self.progress.pop("pipeline")
                outcome = store.read(self.packages[0])["local"]["outcomes"]["0"]
                outcome["import"].update(phase="verified", cleaned="yes", destinationetag="verified")
                outcome.update(outcome="failed", previous=dict(id="old", moving=True, parked="parked-etag"))
                self.progress["outcomes"]["0"] = outcome
                self.job.checkpoint(self.progress)
                self.stop()
                with patch.object(LibraryJob, "optional_item", return_value={"id": "other"} if occupied else None), \
                        patch.object(Trial, "request") as move:
                    self.run_parent()
                    self.run_parent()
                if occupied:
                    move.assert_not_called()
                    self.assertEqual(self.state["phase"], "review")
                    self.assert_reserved()
                else:
                    move.assert_called_once()
                    self.assertEqual(move.call_args.args[0], "restore-verified-copy")
                    self.assertIn("/items/old?@microsoft.graph.conflictBehavior=fail", move.call_args.args[1])
                    self.assertEqual(move.call_args.kwargs, {"method": "PATCH", "etag": "parked-etag"})
                    self.assertEqual(self.state["phase"], "stopped")
                    self.assertIsNone(self.claim.data)

    def test_archiving_preserves_the_original_cleanup_delay_and_all_unsettled_evidence(self):
        self.create(sync="current")
        self.assign("prepared")
        data = store.read(self.packages[0])
        self.stop()
        self.run_parent()
        self.assertEqual(self.action(self.owner, "archive", archived=True)[0], 200)
        jobs = self.blobs.get_container_client("jobs")
        listing = jobs.list_blobs

        def retained(*, name_starts_with):
            return listing(name_starts_with=name_starts_with, include=["metadata"], results_per_page=100)

        expired = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        with patch.object(job_worker, "cleanup") as cleanup, patch.object(jobs, "list_blobs", side_effect=retained):
            self.run_parent()
            cleanup.assert_not_called()
            self.container.metadata["ended"] = expired
            self.run_parent()
            self.run_parent()
            paths = [call.args[1] for call in cleanup.call_args_list]
            self.assertCountEqual(paths, [self.uid, data["key"], data["local"]["outcomes"]["0"]["child"]])
            self.assertTrue(self.decision()["archived"])
            self.assertEqual(self.state["cleaned"], "yes")
            self.assertEqual(self.state["phase"], "stopped")
            cleanup.reset_mock()
            self.create(phase="failed", ended=expired, pipelinestages="uncertain")
            self.assertEqual(self.decision()["status"], "review")
            self.assertFalse(job_worker.should_dispatch(self.blobs, self.container.metadata))
            self.run_parent()
            cleanup.assert_not_called()
            self.assert_reserved()
