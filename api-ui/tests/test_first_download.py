import json
import os
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from azure.core.exceptions import ResourceModifiedError
from buffered_content import BufferedReader
from copy_pressure import Pressure
import pipeline_parent
import pipeline_steps
import pipeline_worker
import test_mail_observations
from library_package import Package
from document_import import DocumentImport, ImportFailure, verify_before_dispatch


class FirstDownloadTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SOURCE_TENANT_ID="tenant"))
        f = self.fixture = test_mail_observations.MailObservationTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.warm()
        self.job = f.owner
        self.data = self.assignment()
        self.saves = []
        self.probes = []
        original = DocumentImport.saved

        def observe(child, name):
            if name == "inventory.json":
                self.probes.append(child.state["sourceitem"])
            return original(child, name)
        self.enterContext(patch.object(DocumentImport, "saved", observe))

    def assignment(self, count=249):
        progress = self.fixture.package(228, count).progress
        progress["folders"] = {"dir": {"id": "p"}}
        data = pipeline_parent.initial(self.job, progress, progress["package"])
        self.assertTrue(pipeline_worker.bound(self.job, data, data["key"]))
        return data

    def save(self, data):
        self.assertFalse(self.fixture.bodies)
        self.assertFalse(self.probes)
        self.assertNotIn("newDownload", data)
        self.saves.append(deepcopy(data))

    def run_download(self):
        self.assertEqual(pipeline_steps.advance(self.job, self.data, self.save), ("package", 0))
        return self.data["local"]["package"]

    def test_only_new_buffered_members_skip_the_lookups_after_three_controls(self):
        f = self.fixture
        self.assertTrue(self.data["newDownload"])
        work = self.run_download()
        self.assertEqual(len(self.saves), 1)
        self.assertCountEqual(self.probes, ["228", "352", "476"])
        self.assertCountEqual(f.versions, [228, 352, 476])
        self.assertEqual(sorted(f.bodies), list(range(228, 477)))
        self.assertEqual(work["inventoryProbesAvoided"], 246)
        self.assertEqual(work["downloadcheck"], dict(requests=2, matched=249))
        local = self.data["local"]
        package = Package(work["import"], self.job, local)
        for child in package.members:
            inventory = f.blobs.get_blob_client("jobs", child.job + "/inventory.json")
            self.assertEqual(json.loads(inventory.data)["itemId"], child.state["sourceitem"])
        verify_before_dispatch(self.job._source, package.members, local)
        self.assertEqual(work["sourcecheck"], dict(requests=2, matched=249))
        for value in ("synthetic-bearer", "signed-location", "example-author"):
            self.assertNotIn(value, json.dumps(self.saves))

    def test_redelivery_after_lost_final_save_reuses_every_private_inventory(self):
        self.run_download()
        self.data, = self.saves
        self.probes.clear()
        self.fixture.bodies.clear()
        with patch.object(DocumentImport, "stage_private") as stage:
            work = self.run_download()
        self.assertNotIn("inventoryProbesAvoided", work)
        self.assertEqual(stage.call_count, 249)
        self.assertEqual(len(self.probes), 249)
        self.assertFalse(self.fixture.bodies)

    def test_inventory_collision_still_compares_the_entire_record(self):
        key = self.data["local"]["outcomes"]["301"]["child"]
        blob = self.fixture.blobs.get_blob_client("jobs", key + "/inventory.json")
        before = b'{"itemId":"another"}'
        blob.upload_blob(before)
        with self.assertRaises(ImportFailure) as error:
            self.run_download()
        self.assertEqual(error.exception.code, "JobEvidenceChanged")
        self.assertEqual(blob.data, before)
        self.assertIn("301", self.probes)
        self.assertEqual(self.data["step"], "download")

    def test_conflicting_private_payload_cannot_be_overwritten(self):
        key = self.data["local"]["outcomes"]["301"]["child"]
        blob = self.fixture.blobs.get_blob_client("content", key + "/" + key + "-revision-0.dat")
        blob.upload_blob(b"old")
        blob.get_blob_properties = Mock(return_value=SimpleNamespace(size=3, metadata={}))
        with self.assertRaisesRegex(ValueError, "Committed staging evidence differs"):
            self.run_download()
        self.assertEqual(blob.data, b"old")
        self.assertIsNone(self.fixture.blobs.get_blob_client("jobs", key + "/inventory.json").data)

    def test_lost_lease_precedes_all_downloads(self):
        with self.assertRaises(ResourceModifiedError):
            pipeline_steps.advance(self.job, self.data, Mock(side_effect=ResourceModifiedError("lease")))
        self.assertFalse(self.probes)
        self.assertFalse(self.fixture.bodies)
        self.assertFalse(self.fixture.reads)

    def test_legacy_record_has_no_fast_path(self):
        self.data.pop("newDownload")
        work = self.run_download()
        self.assertFalse(self.saves)
        self.assertNotIn("inventoryProbesAvoided", work)
        self.assertEqual(len(self.probes), 249)

    def test_mismatched_control_uses_normal_lookups(self):
        f = self.fixture
        f.direct[352] = dict(f.revision, lastModifiedBy=dict(user=dict(id="changed")))
        work = self.run_download()
        self.assertNotIn("inventoryProbesAvoided", work)
        self.assertEqual(len(self.probes), 249)

    def test_quota_pause_counts_only_the_members_already_read(self):
        f = self.fixture
        self.data["bufferLanes"] = 1
        pressure = self.job.guard.pressure = Pressure()
        pressure.advisory_until = 0
        pressure.downloading = True
        def partial(host, path, size):
            body = f.receive(host, path, size)
            if len(f.bodies) == 23:
                pressure.advisory_until = 1050
            return body
        with (patch.object(BufferedReader, "receive", side_effect=partial),
              patch("pipeline_steps.time", return_value=1000), patch("mail_pause.time", return_value=1000)):
            self.assertEqual(pipeline_steps.advance(self.job, self.data, self.save), ("download", 50))
        self.assertEqual(len(self.probes), 3)
        self.assertEqual(len(f.bodies), 23)
        self.assertEqual(self.data["local"]["package"]["inventoryProbesAvoided"], 20)
        self.assertNotIn("newDownload", self.data)

    def test_changed_source_still_requires_individual_read_and_is_withheld(self):
        f = self.fixture
        f.items[317]["eTag"] = "changed"
        child = self.data["local"]["outcomes"]["317"]["child"]
        work = self.run_download()
        self.assertNotIn("317", self.probes)
        self.assertIn(317, f.versions)
        self.assertIn(317, f.singles)
        self.assertEqual(work["deferred"], {"317": "RevisionChanged"})
        self.assertIsNone(f.blobs.get_blob_client("jobs", child + "/inventory.json").data)
        self.assertIsNone(f.blobs.get_blob_client("content", child + "/" + child + "-revision-0.dat").data)

    def test_peer_outside_the_mail_projection_keeps_an_inventory_probe(self):
        self.data["local"]["batch"]["documents"][12].pop("deltaparent")
        peer = self.data["local"]["outcomes"]["240"]
        inventory = dict(siteId="source.sharepoint.com,group,site", driveId="src", itemId="240",
                         revisions=[dict(label="1.0", bytes=3, trustImport=True)])
        self.fixture.blobs.get_blob_client("jobs", peer["child"] + "/inventory.json").upload_blob(
            json.dumps(inventory).encode())
        with patch.object(DocumentImport, "stage_private"):
            work = self.run_download()
        self.assertIn("240", self.probes)
        self.assertEqual(len(self.probes), 4)
        self.assertNotIn(240, self.fixture.bodies)
        self.assertEqual(work["inventoryProbesAvoided"], 245)

    def test_later_or_uncertain_delivery_keeps_all_probes(self):
        for change in (dict(attempts=1), dict(downloadFault="HTTP429"), dict(limited="quota"),
                       dict(downloadPauses=1), dict(error="SharedBackoff"), dict(newDownload=1)):
            data = deepcopy(self.data)
            data.update(change)
            with self.subTest(change=change), patch.object(pipeline_steps, "download", return_value=0) as read:
                pipeline_steps.advance(self.job, data, self.save)
                self.assertFalse(self.saves)
                self.assertNotIn("first_download", vars(read.call_args.args[0]))
        self.assertNotIn("newDownload", self.assignment(227))
        self.job.transfer_limits["trustImport"] = False
        self.assertNotIn("newDownload", self.assignment())
