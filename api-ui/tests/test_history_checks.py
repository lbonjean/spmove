import json
from threading import Barrier, Lock, get_ident
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4, uuid5

from copy_pressure import Pressure
from history_checks import candidates, skip_prefix
import test_history_packages as fixtures
from trial_import import Trial, TrialError


class HistoryReadTests(TestCase):
    def setUp(self):
        test = self.case = fixtures.HistoryPackagesTests()
        test.setUp()
        self.job = test.job
        self.source = test.job.source.return_value
        self.rows = test.rows
        self.progress = test.progress
        self.pressure = self.source.pressure = test.job.guard.pressure = Pressure()
        self.pressure.destination_reads = Mock()
        self.pressure.source_reads = Mock()
        self.read = self.pressure.source_reads.metadata
        test.singles()
        self.read.side_effect = lambda src, url: self.source.metadata.side_effect(url)
        for row in self.rows:
            row["versions"][0]["label"] = "1.0"
            test.targets[row["path"]].update(
                name=row["path"], file={}, size=3, parentReference=dict(id="root", driveId="dst"))
            self.save_proof(row, destinationlabel="1.0")

    def save_proof(self, row, **fields):
        blob = self.job.baseline_blob(row, "current")
        proof = json.loads(blob.download_blob().readall())
        proof.update(fields)
        blob.upload_blob(json.dumps(proof).encode(), overwrite=True)

    def check(self, deadline=None):
        return skip_prefix(self.job, self.progress, self.rows,
                           self.job.settings(), self.source, deadline or monotonic()+20)

    def test_owner_checks_first_then_three_parallel_readers_without_writes(self):
        barrier = Barrier(3, timeout=5)
        threads = set()
        lock = Lock()

        def lookup(path):
            if path in {row["path"] for row in self.rows[1:4]}:
                with lock:
                    threads.add(get_ident())
                barrier.wait()
            return self.case.targets[path]

        self.job.optional_item.side_effect = lookup
        with patch.object(Trial, "submit") as submit, patch("replacement.park") as park:
            self.assertFalse(self.case.plan())
            self.assertEqual(len(threads), 3)
            self.assertEqual(list(self.progress["outcomes"]), [row["id"] for row in self.rows])
            self.assertTrue(all(o == dict(outcome="skipped", reason="") for o in self.progress["outcomes"].values()))
            self.assertEqual(self.job.optional_item.call_count, 34)
            self.assertEqual(self.read.call_count, 34)
            self.assertNotIn("pipeline", self.progress)
            self.source.metadata.assert_not_called()
            self.job.request.assert_not_called()
            submit.assert_not_called()
            park.assert_not_called()

    def test_live_version_proof_and_independent_path_read_remain_required(self):
        for row in self.rows[:3]:
            child = uuid4()
            self.save_proof(row, metadataChild=str(child), trustImport=True)
            uid = str(uuid5(child, row["path"]))
            self.case.targets[row["path"]]["sharepointIds"] = {"listItemUniqueId":uid}
        self.rows[3]["serial"] = True
        expected = [dict(label="1.0", bytes=3, utc="2026-01-01T00:00:00+00:00", trustImport=True)]
        evidence = {"inventory.json": dict(revisions=expected),
                    "resolutions.json": {"1.0": dict(destinationAuthorId="dest")}}

        def versions(operation, url):
            self.assertEqual(operation,"published-revisions")
            return dict(value=[dict(id="1.0", size=3, lastModifiedDateTime="2026-01-01T00:00:00Z",
                                    lastModifiedBy=dict(user=dict(id="other" if "old-1/" in url else "dest")))])

        with patch.object(Trial, "saved", side_effect=evidence.__getitem__), patch.object(
                Trial, "request", side_effect=versions) as verify:
            self.assertTrue(self.check())
            self.assertEqual(verify.call_count, 3)
            self.assertEqual(self.job.optional_item.call_count, 6)
            self.assertEqual(list(self.progress["outcomes"]), ["0"])
            self.assertEqual(self.read.call_count, 2)

    def test_stop_before_source_change_missing_destination_and_replacement(self):
        first = self.rows[1]
        target = self.case.targets[first["path"]]
        for change in (dict(id="other"),dict(eTag="new"),dict(size=4),dict(remoteItem={}),
                       dict(parentReference=dict(id="root",driveId="other")),dict(name="changed")):
            self.progress["outcomes"].clear()
            with patch.dict(target, change):
                self.assertTrue(self.check())
                self.assertEqual(list(self.progress["outcomes"]), ["0"])
        self.progress["outcomes"].clear()
        original = self.read.side_effect
        self.read.side_effect = lambda src, url: ({"id":"1","eTag":"new"} if "/1?" in url else original(src,url))
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]), ["0"])
        self.progress["outcomes"].clear()
        self.read.side_effect = original
        self.save_proof(first,sourceetag="earlier")
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]), ["0"])
        self.assertNotIn("pipeline", self.progress)

    def test_never_race_a_closed_duplicate_or_special_file(self):
        row = self.rows[3]
        def eligible():
            return list(candidates(self.progress, self.rows, self.job.settings()))
        for change in (dict(workid="1/3"),dict(serial=True),dict(omission="issue"),
                       dict(path="file 0.DOCX"),dict(path="notes.one"),dict(deltaparent="parent"),
                       dict(versions=row["versions"]*2),dict(etag="")):
            with patch.dict(row,change):
                self.assertEqual(eligible(),self.rows[:3])
        for key in ("outcomes","closedIds","exclusions"):
            mapping=self.progress if key=="outcomes" else self.progress["sync"]
            values={"3":"failed"}
            with patch.dict(mapping,{key:dict(items=values) if key=="exclusions" else values}):
                self.assertEqual(eligible(), self.rows[:3])
        self.job.optional_item.assert_not_called()

    def test_stop_on_quota_or_lease_loss_and_never_promote_partial_wave(self):
        for error in (HTTPError("private",429,"wait",{},None), TrialError("HTTP503")):
            self.read.side_effect = error
            with self.assertRaises(type(error)):
                self.check()
            self.assertFalse(self.progress["outcomes"])
        self.read.side_effect = lambda src, url: self.source.metadata.side_effect(url)
        self.job.guard.side_effect=[None,TrialError("Lost")]
        with self.assertRaises(TrialError):
            self.check()
        self.assertFalse(self.progress["outcomes"])

    def test_no_read_ahead_without_trust_or_with_expired_deadline_or_pressure(self):
        self.assertFalse(self.check(monotonic()-1))
        for state in (dict(sync="current"),dict(versionmode="current"),dict(limited="quota")):
            with patch.dict(self.job.state,state):
                self.assertFalse(self.check())
        with patch.dict(self.job.transfer_limits,trustImport=False):
            self.assertFalse(self.check())
        self.pressure.low = True
        self.assertFalse(self.check())
        self.job.optional_item.assert_not_called()
        self.read.assert_not_called()
