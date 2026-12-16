"""An archived review may release only its own destination, exactly once."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from azure.core.exceptions import ResourceModifiedError, ServiceResponseError

import job_control
import job_gate
import job_index
import job_overview
from library_job import claim_destination, claim_key
from overview_fixture import OWNER, Store, configure, ended_review, login, request
from pipeline_store import encoded, record


class ReviewRelease(TestCase):
    def setUp(self):
        self.policy = configure(self)
        self.store = Store(self.policy)
        self.owner = login(self.store)
        self.other = login(self.store, str(uuid4()))
        self.admin = login(self.store, str(uuid4()), "Administrator")
        self.parent, self.state, self.control, self.package = ended_review(self.store, self.policy)
        self.job = self.state["job"]
        self.claim = self.store.get_blob_client("jobs", claim_key(self.state))
        self.blob = record(self.store, self.job, self.package["key"])
        self.progress = self.store.get_blob_client("jobs", self.job + "/library-progress.json")
        self.key = str(uuid4())
        self.index()

    def index(self):
        return job_overview.reconcile(self.store, self.store.list_containers())

    def row(self, admin=False):
        code, result = request(self.store, self.admin if admin else self.owner,
                               "all-jobs" if admin else "jobs", archived="true")
        self.assertEqual(code, 200)
        return result["jobs"][0]

    def archive(self, archived=True, revision=0):
        data = dict(job=self.job, key=str(uuid4()), revision=revision, archived=archived)
        self.assertEqual(request(self.store, self.owner, "archive", data)[0], 200)

    def release(self, user=None, viewer=OWNER, revision=1, **extra):
        data = dict(job=self.job, revision=revision, key=self.key, **extra)
        return request(self.store, user or self.owner, "release", data, viewer=viewer)[0]

    def test_owner_releases_only_after_archiving_and_retry_never_touches_new_job(self):
        before = deepcopy(self.parent.metadata), self.blob.data, self.progress.data
        self.assertNotIn("canRelease", self.row())
        self.assertEqual(self.release(revision=0), 409)
        self.archive()
        self.assertTrue(self.row()["canRelease"])
        self.assertNotIn("canRelease", self.row(admin=True))
        self.assertIsNotNone(self.claim.data)
        with patch("document_import.DocumentImport.request", side_effect=AssertionError), \
                patch("pipeline_store.send", side_effect=AssertionError):
            self.assertEqual(self.release(), 200)
            self.assertIsNone(self.claim.data)
            for view in self.row(), self.row(admin=True):
                self.assertTrue(view["released"] and view["archived"])
                self.assertNotIn("canRelease", view)
                self.assertEqual(view["phase"], "review")
                self.assertNotIn(self.key, str(view))
            new_job = dict(self.state, job=str(uuid4()), phase="requested")
            claim_destination(self.store, new_job)
            self.assertEqual(self.release(), 200)
            self.assertTrue(job_control._claimed(self.store, new_job))
            current = job_control.load(self.store, self.state)
            self.assertEqual(current["release"]["actor"], OWNER)
            self.assertEqual(current["release"]["revision"], 2)
            self.assertEqual(current["pending"], self.control["pending"])
            self.assertEqual(json.loads(job_control._history(self.store,self.job,self.key).data),current["release"])
            self.archive(False, 2)
            self.assertTrue(self.row()["released"])
            self.assertEqual(self.release(revision=3), 409)
            with self.assertRaises(job_control.Conflict):
                job_control.resume(self.store, self.state)
            with self.assertRaises(job_control.Stopping):
                job_gate.Gate(self.store, self.state).reserve(str(uuid4()), "pipeline")
            self.archive(True, 3)
            self.assertTrue(job_control._claimed(self.store, new_job))
        self.assertEqual((self.parent.metadata, self.blob.data, self.progress.data), before)

    def test_requires_exact_owner_viewer_revision_and_payload(self):
        self.archive()
        self.assertEqual(self.release(viewer=None), 403)
        self.assertEqual(self.release(viewer=str(uuid4())), 403)
        for viewer in self.other, self.admin:
            self.assertEqual(self.release(viewer, viewer=viewer["userId"].removeprefix("site-")), 403)
        self.assertEqual(self.release(revision=0), 409)
        self.assertEqual(self.release(destdrive="new"), 400)
        with patch.dict("os.environ", SPMOVE_JOB_ACTIONS="false"):
            self.assertNotIn("canRelease", self.row())
            self.assertEqual(self.release(), 503)
        self.assertTrue(job_control._claimed(self.store, self.state))

    def test_before_release_recheck_current_claim_checkpoint_and_placements(self):
        self.archive()
        earlier = deepcopy(self.parent.metadata)
        for field, value in (("parserrestore","pending"),("withheldslots","1"),("importwaiting","1"),
                             ("unconfirmed","1"),("phase","control-copy-v1/control-v1/preparing")):
            self.parent.metadata = dict(earlier, **{field:value})
            self.assertEqual(self.release(), 409, field)
        self.parent.metadata = earlier
        for reason in "missing", "poll", "ended", "busy", "published", "destination", "assignment":
            with self.subTest(reason=reason):
                data = deepcopy(self.package)
                local = data["local"]
                if reason == "poll":
                    data["pollFault"] = "HTTP500"
                if reason == "ended":
                    del data["serviceClock"]["JobEnd"]
                if reason == "busy":
                    data["step"] = "verify"
                if reason == "published":
                    local["outcomes"]["0"]["publishing"] = True
                if reason == "destination":
                    local["outcomes"]["0"]["import"]["destdrive"] = "other"
                if reason == "assignment":
                    local["package"]["ids"].pop()
                self.blob.data = None if reason == "missing" else encoded(data)
                self.assertEqual(self.release(), 409)
        self.blob.data = encoded(self.package)
        with patch.object(self.progress, "data", None):
            self.assertEqual(self.release(), 409)
        self.assertTrue(job_control._claimed(self.store, self.state))
        self.claim.data = json.dumps(dict(job=str(uuid4()))).encode()
        self.assertEqual(self.release(), 409)
        self.assertIsNotNone(self.claim.data)
        self.assertNotIn("release", job_control.load(self.store, self.state))

    def test_interrupted_release_finishes_from_audit_without_another_decision(self):
        self.archive()
        with patch.object(self.claim, "delete_blob", side_effect=ServiceResponseError("interrupted")):
            self.assertEqual(self.release(), 503)
        self.assertTrue(job_control._claimed(self.store, self.state))
        self.assertIsNotNone(job_control.load(self.store, self.state)["audit"])
        self.index()
        self.assertIsNone(self.claim.data)
        self.assertTrue(self.row()["released"])
        self.assertEqual(self.release(), 200)
        self.assertEqual(self.row()["revision"], 2)

    def test_lost_response_and_racing_owner_preserve_later_reservation(self):
        self.archive()
        new_id = str(uuid4())
        def race(**kwargs):
            self.assertEqual(kwargs["etag"], self.claim.etag)
            self.claim.upload_blob(json.dumps({"job":new_id}).encode(), overwrite=True)
            raise ResourceModifiedError("concurrent change")
        with patch.object(self.claim, "delete_blob", side_effect=race) as remove:
            self.assertEqual(self.release(), 200)
            remove.assert_called_once()
        self.assertEqual(job_control._claim_owner(self.store, self.state), new_id)
        self.assertTrue(self.row()["released"])

    def test_old_archive_projections_pick_up_the_new_action_once(self):
        self.archive()
        blob = self.store.get_blob_client("jobs", job_index.path(self.policy, OWNER, self.job))
        blob.metadata["archivepolicy"] = "3"
        self.assertEqual(self.index()["repaired"], 1)
        with patch.object(self.progress, "download_blob", side_effect=AssertionError):
            self.assertEqual(self.index()["repaired"], 0)
            self.assertTrue(self.row()["canRelease"])
