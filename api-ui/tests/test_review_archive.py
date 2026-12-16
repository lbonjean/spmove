"""An ended import can require review without being active. Archiving only changes visibility."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import job_control
import job_index
import job_overview
from overview_fixture import OWNER, Store, configure, ended_review, login, request
from pipeline_store import encoded, record


class ReviewArchive(TestCase):
    def setUp(self):
        self.policy = configure(self)
        self.store = Store(self.policy)
        self.owner = login(self.store)
        self.other = login(self.store, str(uuid4()))
        self.admin = login(self.store, str(uuid4()), "Administrator")
        self.parent, self.state, self.control, self.package = ended_review(self.store, self.policy)
        self.job, self.key = self.state["job"], self.package["key"]
        self.blob = record(self.store, self.job, self.key)
        self.projection = self.store.get_blob_client("jobs", job_index.path(self.policy, OWNER, self.job))

    def persist_control(self):
        blob = job_control._record(self.store, self.job)
        job_control._save(blob, self.control, etag=blob.etag)

    def index(self):
        return job_overview.reconcile(self.store, self.store.list_containers())

    def listing(self, user, archived=False):
        action = "all-jobs" if user is self.admin else "jobs"
        code, result = request(self.store, user, action, archived="true" if archived else "false")
        self.assertEqual(code, 200)
        return result["jobs"]

    def decide(self, user, archived=True, revision=0, key=None):
        data = dict(job=self.job, key=key or str(uuid4()), revision=revision, archived=archived)
        return request(self.store, user, "archive", data)[0]

    def test_owner_or_admin_can_hide_ended_import_without_settling_or_resubmitting(self):
        with patch("document_import.DocumentImport.request", side_effect=AssertionError), \
                patch("pipeline_store.send", side_effect=AssertionError):
            self.index()
            before = deepcopy(self.parent.metadata), self.blob.data
            for viewer in self.owner, self.admin:
                row, = self.listing(viewer)
                self.assertEqual(row["phase"], "review")
                self.assertTrue(row["canArchive"])
                self.assertFalse(row["canStop"])
            self.assertEqual(self.decide(self.other), 403)
            attempt = str(uuid4())
            for _ in range(2):
                self.assertEqual(self.decide(self.owner, key=attempt), 200)
            for viewer in self.owner, self.admin:
                self.assertEqual(self.listing(viewer), [])
                row, = self.listing(viewer, True)
                self.assertTrue(row["archived"] and row["canArchive"])
                self.assertEqual(row["phase"], "review")
                self.assertNotIn(self.key, str(row))
            current = job_control.load(self.store, self.state)
            self.assertEqual(current["pending"], self.control["pending"])
            self.assertEqual(current["status"], "review")
            self.assertEqual(current["revision"], 1)
            with self.assertRaises(job_control.Conflict):
                job_control.resume(self.store, self.state)
            self.assertEqual(self.decide(self.admin, False), 409)
            self.assertEqual(self.decide(self.admin, False, 1), 200)
            self.assertEqual(self.listing(self.owner)[0]["phase"], "review")
            self.assertEqual((self.parent.metadata, self.blob.data), before)
            self.assertTrue(job_control._claimed(self.store, self.state))
            self.assertEqual(job_control.load(self.store, self.state)["pending"], self.control["pending"])

    def test_repair_earlier_projection_once_without_reading_packages_per_viewer(self):
        self.index()
        row = job_index.decode(self.projection, self.policy)
        self.projection.metadata.update(archivepolicy="2", payload=job_index._encode(dict(row, canArchive=False)))
        self.assertEqual(self.index()["repaired"], 1)
        with patch.object(self.blob, "download_blob", side_effect=AssertionError):
            self.assertEqual(self.index()["repaired"], 0)
            self.assertTrue(self.listing(self.admin)[0]["canArchive"])
            self.assertTrue(self.listing(self.owner)[0]["canArchive"])

    def test_recheck_each_reservation_against_private_evidence_even_with_stale_summary(self):
        self.index()
        valid = self.package
        service = valid["local"]["package"]["import"]
        def imported(**fields):
            work = dict(valid["local"]["package"], **{"import": dict(service, **fields)})
            return dict(valid, local=dict(package=work))
        for bad in (dict(valid, step="status"), dict(valid, parent=str(uuid4())), dict(valid, key=str(uuid4())),
                    dict(valid, serviceClock={}), dict(valid, serviceReport={"event": "JobStart"}),
                    dict(valid, pollFault="HTTP500"), dict(valid, serviceClock=dict(valid["serviceClock"], ambiguous=True)),
                    imported(phase="submitted"), imported(importid=""), imported(parent=str(uuid4())),
                    imported(site="https://other.sharepoint.com"), imported(destdrive="another"),
                    imported(submitter=str(uuid4()))):
            self.blob.data = encoded(bad)
            self.assertEqual(self.decide(self.admin), 409)
        for missing in (None, b"broken"):
            self.blob.data = missing
            self.assertEqual(self.decide(self.owner), 409)
        self.blob.data = encoded(valid)
        self.control["pending"][str(uuid4())] = "write"
        self.persist_control()
        self.assertEqual(self.decide(self.owner), 409)
        self.assertFalse(job_control.load(self.store, self.state)["archived"])

    def test_all_held_packages_need_distinct_ended_imports(self):
        second = str(uuid4())
        self.state.update(pipelinestages="uncertain,uncertain", importactive="2")
        self.parent.metadata = job_control.control_record(self.state)
        self.control["pending"][second] = "pipeline"
        self.persist_control()
        self.assertEqual(self.decide(self.admin), 409)
        other = deepcopy(self.package)
        other["key"] = second
        work = other["local"]["package"]
        work["child"] = work["import"]["job"] = second
        blob = record(self.store, self.job, second)
        blob.upload_blob(encoded(other))
        self.assertEqual(self.decide(self.admin), 409)
        work["import"]["importid"] = str(uuid4())
        blob.upload_blob(encoded(other), overwrite=True)
        self.assertEqual(self.receipt(self.admin)[0], 409)
        self.assertEqual(self.decide(self.admin), 200)
        self.assertEqual(job_control.load(self.store, self.state)["pending"], self.control["pending"])

    def test_restoration_still_works_after_evidence_expires(self):
        self.index()
        self.assertEqual(self.decide(self.admin), 200)
        self.blob.data = None
        self.assertEqual(self.decide(self.owner, False, 1), 200)
        self.assertFalse(self.listing(self.owner)[0]["canArchive"])
        self.assertTrue(job_control._claimed(self.store, self.state))

    def test_recovery_active_stage_or_unconfirmed_obligation_stays_visible(self):
        for changes in (dict(parserrestore="pending"), dict(ended=""), dict(pipelinestages="uncertain,status"),
                        dict(importwaiting="1"), dict(packagephase="dispatching"), dict(importactive="2")):
            with self.subTest(changes=changes):
                self.parent.metadata = job_control.control_record(dict(self.state, **changes))
                self.assertEqual(self.decide(self.owner), 409)

    def receipt(self, user, **extra):
        data = dict(job=self.job, revision=0)
        data.update(extra)
        return request(self.store, user, "import-receipt", data)

    def test_only_one_progress_get_for_older_ended_package_with_no_end_counts(self):
        import json
        self.index()
        current = self.package["local"]["package"]["import"]
        end = dict(Event="JobEnd", Time="01/01/2026 10:00:00.000", JobId=current["importid"],
                   FilesCreated="36", FilesCreatedIrrespectiveOfVersions="8", TotalErrors="0", TotalWarnings="1",
                   Message="private", Url="private", CorrelationId="private")
        reply = dict(GetMigrationJobProgress=dict(Logs=dict(results=[json.dumps(end)])))
        writes = self.store.cost["write"]
        with patch("document_import.DocumentImport.request", return_value=reply) as get:
            for user in (self.owner, self.admin):
                self.assertTrue(self.listing(user)[0]["canReadReceipt"])
            self.assertEqual(self.receipt(self.other)[0], 403)
            self.assertEqual(self.receipt(self.owner, site="https://elsewhere.test")[0], 400)
            self.assertEqual(self.receipt(self.owner, revision=1)[0], 409)
            get.assert_not_called()
            code, result = self.receipt(self.owner)
            self.assertEqual(code, 200, result)
            get.assert_called_once_with("migration-progress", self.state["site"] +
                       f"/_api/site/GetMigrationJobProgress(jobId='{current['importid']}',nextToken=123)")
        self.assertEqual(result, dict(job=self.job, documents=8, creations=36, errors=0, warnings=1))
        self.assertEqual(self.store.cost["write"], writes)
        self.assertEqual(job_control.load(self.store, self.state), self.control)

    def test_import_reads_are_scoped_to_the_current_viewer_and_destination_tenant(self):
        self.index()
        data = dict(job=self.job, revision=0)
        with patch("document_import.DocumentImport.request") as get:
            self.assertEqual(request(self.store, self.admin, "import-receipt", data, viewer=OWNER)[0], 403)
            self.assertEqual(request(self.store, self.owner, "import-receipt", data, origin="https://other.test")[0], 403)
            self.assertEqual(self.receipt(self.owner, revision=False)[0], 400)
            self.parent.metadata["site"] = "https://foreign.sharepoint.com/sites/test"
            self.package["local"]["package"]["import"]["site"] = self.parent.metadata["site"]
            self.blob.data = encoded(self.package)
            self.assertEqual(self.receipt(self.owner)[0], 409)
            get.assert_not_called()

    def test_stored_counts_are_preferred_and_only_numbers_can_leave_the_worker(self):
        self.package["serviceReport"]["endCounts"] = dict(FilesCreated=36, FilesCreatedIrrespectiveOfVersions=8,
            TotalErrors=1, TotalWarnings="private", Url="private", JobId=self.key)
        self.blob.data = encoded(self.package)
        self.index()
        with patch("document_import.DocumentImport.request", side_effect=AssertionError):
            result = self.receipt(self.admin)
        self.assertEqual(result, (200, dict(job=self.job, documents=8, creations=36, errors=1, warnings=None)))

    def test_receipt_rejects_stale_incomplete_or_unbound_service_data(self):
        self.index()
        current = self.package["local"]["package"]["import"]
        end = dict(Event="JobEnd", Time="01/01/2026 10:00:00.000", JobId=current["importid"], TotalErrors="0")
        for rows in ([dict(end, JobId=str(uuid4()))], [end, end], [dict(end, Time="01/01/2026 10:01:00.000")],
                     [dict(end, Event="JobStart")], ["private"], [dict(end, JobId=None)]):
            with patch("document_import.DocumentImport.request", return_value=dict(Logs=rows)) as get:
                code, result = self.receipt(self.owner)
                self.assertEqual(code, 409, result)
                self.assertNotIn("private", str(result))
                get.assert_called_once()
        with patch("document_import.DocumentImport.request") as get:
            current["cursor"] = "private"
            self.blob.data = encoded(self.package)
            self.assertEqual(self.receipt(self.owner)[0], 409)
            self.blob.data = None
            self.assertEqual(self.receipt(self.owner)[0], 409)
            get.assert_not_called()
