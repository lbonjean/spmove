from contextlib import contextmanager
import unittest
from unittest.mock import patch, Mock
from uuid import uuid4

from inventory_cancel import request_stop, requested
from job_worker import run_job
from control_fixture import enroll
from test_library_copy import Blobs, LibraryJob


class CancellationTests(unittest.TestCase):
    def setUp(self):
        self.blobs = Blobs()
        self.owner = dict(id=str(uuid4()))
        self.data = dict(job=str(uuid4()))
        self.state = dict(self.data, submitter=self.owner["id"], kind="library", phase="inventorying",
                          site="https://target.sharepoint.com/sites/test", sourcetenant="source",
                          desttenant="target", sourcedrive="src", destdrive="dst")
        self.control = self.blobs.get_container_client("spmove-job-"+self.data["job"])
        enroll(self, self.blobs, self.state)
        self.control.metadata = self.state

    @contextmanager
    def clients(self):
        yield self.blobs, Mock()

    def test_owner_stop_is_idempotent_and_skips_retry_delay_and_graph(self):
        self.state["retryafter"] = "2099-01-01T00:00:00+00:00"
        for _ in range(2):
            request_stop(self.blobs,self.owner,self.data)
        with patch("job_worker.clients",self.clients), patch.object(LibraryJob,"step") as step:
            run_job(self.data["job"])
            run_job(self.data["job"])
            step.assert_not_called()
        self.assertEqual(self.control.metadata["phase"], "cancelled")
        request_stop(self.blobs,self.owner,self.data)

    def test_wrong_owner_copy_single_file_and_finished_preview_cannot_be_cancelled(self):
        with self.assertRaises(PermissionError):
            request_stop(self.blobs,{"id":"other"},self.data)
        for phase in ("preview","requested","preparing","completed","failed"):
            self.state["phase"] = phase
            with self.assertRaises(ValueError):
                request_stop(self.blobs,self.owner,self.data)
        self.state.update(kind="file",phase="inventorying")
        with self.assertRaises(PermissionError):
            request_stop(self.blobs,self.owner,self.data)
        self.assertFalse(requested(self.blobs,self.data["job"]))

    def test_stop_wins_before_preview_save_while_worker_owns_lease(self):
        def final_page(job,save):
            request_stop(self.blobs,self.owner,self.data)
            save("preview",compatible="yes")
        with patch("job_worker.clients",self.clients),patch.object(LibraryJob,"preview",final_page):
            run_job(self.data["job"])
        self.assertEqual(self.control.metadata["phase"], "cancelled")
        self.assertNotIn("compatible", self.control.metadata)


class AdministrativeCancellationTests(unittest.TestCase):
    def test_inventory_accepts_owner_cancel_and_administrator_stop_without_foreign_access(self):
        from overview_fixture import Store, configure, login, request
        import job_overview
        store = Store(configure(self))
        owner, other = login(store), login(store, str(uuid4()), label="other@example.test")
        administrator = login(store, str(uuid4()), "Administrator", label="admin@example.test")
        first = store.add(phase="inventorying")
        second = store.add(phase="inventory-requested")
        job_overview.reconcile(store, store.list_containers())
        first_id = dict(job=first.metadata["job"])
        self.assertEqual(request(store, other, "cancel", first_id)[0], 403)
        for _ in range(2):
            self.assertEqual(request(store, owner, "cancel", first_id)[0], 202)
        second_id = dict(job=second.metadata["job"], revision=0, key=str(uuid4()))
        self.assertEqual(request(store, administrator, "stop", second_id)[0], 202)
        self.assertEqual({row["phase"] for row in request(store, owner)[1]["jobs"]}, {"stopping"})
