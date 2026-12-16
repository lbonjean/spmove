import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceModifiedError

import job_control as controls
from control_fixture import enroll
from library_job import claim_destination, release_destination
from test_library_copy import Blobs


class ControlTests(TestCase):
    def setUp(self):
        self.blobs = Blobs()
        self.parent = dict(job=str(uuid4()), submitter=str(uuid4()), desttenant="target", instance="test",
                           destdrive="drive", kind="library", phase="preparing")
        self.key = str(uuid4())
        self.admin = str(uuid4())

    def create(self, **changes):
        self.parent.update(changes)
        self.job = self.parent["job"]
        self.container = self.blobs.get_container_client("spmove-job-" + self.job)
        self.container.metadata = self.parent.copy()
        self.record = self.blobs.get_blob_client("jobs", controls.CONTROL_PREFIX + self.job + ".json")
        return enroll(self, self.blobs, self.parent)

    def decide(self, action="stop", *, revision=0, key=None, actor=None):
        return controls.decide(self.blobs, self.parent, actor=actor or self.admin, action=action,
                               key=key or self.key, revision=revision)

    def events(self):
        return [json.loads(b.data) for (_, name), b in self.blobs.blobs.items()
                if name.startswith("job-control-history/") and b.data]

    def test_enrollment_preserves_original_and_validates_binding_and_schema(self):
        first = self.create()
        self.assertEqual((first["revision"], first["status"], first["archived"]), (0, "open", False))
        self.assertEqual(controls.initialize(self.blobs, self.parent), first)
        self.assertEqual(self.record.etag, 1)
        self.assertEqual(self.container.metadata, self.parent)
        for change in (dict(submitter="new"), dict(instance="elsewhere"), dict(desttenant="other"),
                       dict(parent=str(uuid4())), dict(kind="library-document")):
            with self.subTest(change=change), self.assertRaises(controls.Unavailable):
                controls.load(self.blobs, dict(self.parent, **change))
        for change in (dict(version=True), dict(version=2), dict(archived=1), dict(pending=[]),
                       dict(status="stopping"), dict(stop={}), dict(audit={}), dict(revision=False),
                       dict(confirmed=True), dict(result=None), dict(status="completing", result={}),
                       dict(status="completing", result=dict(phase="completed", promote=False,
                                                              changes={"Submitter": self.admin})),
                       dict(status="completing", result=dict(phase="preparing", promote=False, changes={})),
                       dict(status="completing", result=dict(phase="failed", promote=True, changes={}))):
            self.record.data = json.dumps(dict(first, **change)).encode()
            with self.subTest(change=change), self.assertRaises(controls.Unavailable):
                controls.initialize(self.blobs, self.parent)
        self.record.data = b"invalid"
        with self.assertRaises(controls.Unavailable):
            self.decide()
        self.record.data = None
        with self.assertRaises(controls.Unavailable):
            controls.initialize(self.blobs, self.parent)
        self.assertIsNone(self.record.data)

    def test_stop_is_durable_when_both_viewers_race_and_an_etag_changes(self):
        self.create()
        upload = self.record.upload_blob
        competitor = []

        def race(data, **options):
            self.assertEqual(options["match_condition"], MatchConditions.IfNotModified)
            if not competitor:
                competitor.append(True)
                self.decide(key=str(uuid4()), actor=self.parent["submitter"])
            return upload(data, **options)

        with patch.object(self.record, "upload_blob", side_effect=race):
            first = self.decide()
        self.assertEqual(first["stop"]["actor"], self.parent["submitter"])
        self.assertEqual(first["revision"], 1)
        self.assertEqual(first["status"], "stopping")
        self.assertEqual(controls.initialize(self.blobs, self.parent), first)
        self.assertEqual(self.decide(), first)
        self.assertEqual(self.events(), [first["stop"]])
        self.assertTrue(first["stop"]["at"])
        self.assertEqual(controls.phase(self.parent, first), "stopping")
        self.assertFalse(controls.can_archive(self.parent, first))

    def test_decision_replay_that_overtakes_the_current_read_returns_the_winning_record(self):
        self.create()
        history = controls._history(self.blobs, self.job, self.key)
        read = history.download_blob
        competing = []

        def race():
            if not competing:
                competing.append(True)
                self.decide()
            return read()

        with patch.object(history, "download_blob", side_effect=race):
            response = self.decide()
        self.assertEqual(response["status"], "stopping")
        self.assertEqual(response["revision"], 1)
        self.assertEqual(self.events(), [response["stop"]])
        history.data = json.dumps(dict(response["stop"], key=str(uuid4()))).encode()
        with self.assertRaises(controls.Unavailable):
            self.decide()

    def test_legacy_completion_between_initialization_and_cutover_wins_once(self):
        self.create()
        self.parent["phase"] = "completed"
        self.container.metadata = self.parent.copy()
        final = controls.initialize(self.blobs, self.parent)
        self.assertEqual(final["status"], "final")
        self.assertEqual(self.decide(), final)
        self.assertEqual(controls.initialize(self.blobs, self.parent), final)
        self.assertEqual(self.container.metadata, self.parent)
        self.assertEqual(self.record.etag, 2)
        self.assertFalse(self.events())

    def test_lost_decision_response_and_lost_audit_response_remain_one_event(self):
        self.create(phase="completed")
        upload = self.record.upload_blob

        def lose_decision(data, **options):
            upload(data, **options)
            self.assertEqual(options["metadata"]["audit"], "pending")
            raise TimeoutError

        with patch.object(self.record, "upload_blob", side_effect=lose_decision), self.assertRaises(TimeoutError):
            self.decide("archive")
        first = controls.load(self.blobs, self.parent)
        self.assertTrue(first["archived"])
        self.assertEqual(self.events(), [])
        self.assertEqual(first["audit"]["key"], self.key)
        history = controls._history(self.blobs, self.job, self.key)
        persist = history.upload_blob

        def lose_flush(data, **options):
            persist(data, **options)
            raise TimeoutError

        with patch.object(history, "upload_blob", side_effect=lose_flush), self.assertRaises(TimeoutError):
            controls.flush(self.blobs, self.parent)
        self.assertEqual(self.events(), [first["audit"]])
        replay = self.decide("archive")
        self.assertEqual(replay, dict(first, audit=None))
        self.assertEqual(controls.flush(self.blobs, self.parent), replay)
        self.assertEqual(self.events(), [first["audit"]])
        self.assertEqual(history.etag, 1)
        self.assertEqual(self.container.metadata, self.parent)

    def test_stale_inverse_and_reused_keys_do_not_restore_a_previous_decision(self):
        self.create(phase="failed")
        archived = self.decide("archive")
        self.assertTrue(archived["archived"])
        self.assertEqual(self.decide("archive"), archived)
        with self.assertRaises(controls.Conflict):
            self.decide("unarchive", revision=1)
        with self.assertRaises(controls.Conflict):
            self.decide("unarchive", key=str(uuid4()))
        restored = self.decide("unarchive", key=str(uuid4()), revision=1)
        self.assertFalse(restored["archived"])
        with self.assertRaises(controls.Conflict):
            self.decide("archive")
        self.assertEqual(len(self.events()), 2)
        self.assertEqual(self.decide(key=str(uuid4())), restored)

    def test_partial_or_uncertain_work_is_never_archivable(self):
        for changes in (dict(phase="preparing"), dict(phase="preview", importactive="1"), dict(phase="indeterminate"),
                        dict(phase="failed", parserrestore="pending"), dict(phase="failed", importactive="1"),
                        dict(phase="failed", importid=str(uuid4())), dict(phase="failed", pipelinestages="prepared"),
                        dict(phase="failed", packagephase="preparing"),
                        dict(phase="failed", pipelinestages="uncertain,prepared"),
                        dict(phase="completed", withheldslots="1"), dict(phase="failed", unconfirmed="1")):
            self.parent = dict(job=str(uuid4()), submitter=str(uuid4()), kind="library")
            control = self.create(**changes)
            with self.subTest(changes=changes), self.assertRaises(controls.Conflict):
                self.assertFalse(controls.can_archive(self.parent, control))
                self.decide("archive")
        self.assertEqual(self.events(), [])

    def test_closed_inventory_failure_can_be_archived_without_automatic_reprocessing(self):
        value = self.create(phase="failed", operation="source-revisions", error="IncompleteRevisionInventory")
        self.assertEqual(value["status"],"final")
        self.assertTrue(controls.can_archive(self.parent, value))
        self.assertTrue(self.decide("archive")["archived"])

    def test_destination_claim_is_rechecked_before_archiving_a_settled_failure(self):
        self.create(phase="failed")
        claim_destination(self.blobs, self.parent)
        with self.assertRaises(controls.Conflict):
            self.decide("archive")
        release_destination(self.blobs, self.parent)
        self.assertTrue(self.decide("archive")["archived"])

    def test_preview_confirmation_and_close_have_only_one_winner(self):
        self.create(phase="preview", versionmode="history")
        self.assertEqual(self.decide()["status"], "cancelled")
        with self.assertRaises(controls.Conflict):
            controls.confirm(self.blobs, self.parent)
        self.assertTrue(self.decide("archive", key=str(uuid4()), revision=1)["archived"])
        self.create(job=str(uuid4()))
        self.assertEqual(controls.confirm(self.blobs, self.parent)["revision"], 1)
        with self.assertRaises(controls.Conflict):
            self.decide()
        with self.assertRaises(controls.Conflict):
            controls.confirm(self.blobs, dict(self.parent, versionmode="current"))
        self.assertEqual(self.decide(revision=1)["status"], "stopping")

    def test_inventory_action_requires_matching_owner_and_active_inventory(self):
        self.create(phase="inventorying")
        with self.assertRaises(PermissionError):
            self.decide("cancel")
        stop = self.decide("cancel", actor=self.parent["submitter"])
        self.assertEqual(stop["status"], "stopping")
        self.assertEqual(self.decide(key=str(uuid4())), stop)
        self.assertEqual(len(self.events()), 1)

    def test_disabled_or_mixed_consumers_cannot_enable_actions(self):
        self.create()
        for flag in ("", "yes", "True", "1", "false"):
            with patch.dict("os.environ", SPMOVE_JOB_ACTIONS=flag), self.assertRaises(controls.Unavailable):
                self.decide()
        with patch.object(self.container, "set_container_metadata", side_effect=ResourceModifiedError()):
            with self.assertRaises(controls.Conflict):
                self.decide()
        self.assertEqual(self.events(), [])
        self.assertEqual(controls.load(self.blobs, self.parent)["status"], "open")
        self.decide()
        self.assertNotIn(self.container.metadata["phase"], controls.ACTIVE)
        self.assertEqual(controls.control_state(self.container.metadata)["phase"], "preparing")
        for change in (dict(phase="preparing"), dict(controlformat="2"), dict(phase="control-v1/unknown")):
            with self.subTest(change=change), self.assertRaises(controls.Unavailable):
                controls.control_state(dict(self.container.metadata, **change))
