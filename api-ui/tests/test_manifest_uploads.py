"""Use in-memory containers to exercise the real XML encryption and snapshot barrier."""
import base64
import hashlib
from threading import Barrier, Lock, get_ident
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID

from azure.core.exceptions import ResourceExistsError, ResourceModifiedError
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from copy_pressure import LocalBackoff, Pressure
from job_control import Stopping
from trial_import import TrialError, manifest_trial, stage_manifests


class XmlUploads(TestCase):
    def setUp(self):
        self.lock=Lock()
        self.pressure=Pressure()
        job=str(UUID(int=16))
        self.state=dict(phase="preparing",versionmode="current",sync="current",trustImport=True)
        self.work=dict(child=job,snapshotMatches=249,snapshotReadsSaved=246)
        self.package=SimpleNamespace(job=job,state=self.state,blob_lanes=6,guard=Mock(pressure=self.pressure),
                                     blobs=self,progress=dict(package=self.work))
        self.files={f"{i}.xml":b"content"*i for i in range(1,9)}
        self.stage={}
        self.remote={}
        self.local_snapshots=set()
        self.encrypted_snapshots=set()
        self.threads=set()
        self.stats={}
        self.barrier=None
        self.key=bytes(range(32))

    def get_blob_client(self,*path):
        if len(path)==2:
            self.assertEqual(path[0],"manifest")
            job,name=path[1].split("/")
            self.assertEqual(job,self.package.job)
            def save(xml,*,overwrite):
                self.assertFalse(overwrite)
                with self.lock:
                    self.threads.add(get_ident())
                if self.barrier:
                    self.barrier.wait()
                if name in self.stage:
                    raise ResourceExistsError("existing")
                self.stage[name]=xml
            def snap():
                self.assertEqual(self.files[name],self.stage[name])
                with self.lock:
                    self.local_snapshots.add(name)
            return SimpleNamespace(upload_blob=save,create_snapshot=snap,
                                   download_blob=lambda:SimpleNamespace(readall=lambda:self.stage[name]))
        name,=path
        def encrypted(data,*,overwrite,metadata,content_settings):
            self.assertIn(name,self.local_snapshots)
            self.assertFalse(overwrite)
            self.assertNotIn(name,self.remote)
            self.assertEqual(content_settings.content_md5,hashlib.md5(data,usedforsecurity=False).digest())
            iv=base64.b64decode(metadata["IV"],validate=True)
            decoder=Cipher(algorithms.AES(self.key),modes.CBC(iv)).decryptor()
            pad=padding.PKCS7(128).unpadder()
            self.remote[name]=pad.update(decoder.update(data)+decoder.finalize())+pad.finalize()
        def snap():
            self.assertEqual(self.remote[name],self.files[name])
            with self.lock:
                self.encrypted_snapshots.add(name)
        return SimpleNamespace(upload_blob=encrypted,create_snapshot=snap)

    def stage_files(self,compare=True):
        stage_manifests(self.package,self.files,self,self.key,self.stats,compare=compare)

    def test_require_matched_first_upload_and_eight_small_manifests(self):
        def eligible(count=249):
            return manifest_trial(self.package,self.pressure,count,self.files)
        self.assertTrue(eligible())
        self.assertFalse(eligible(250))
        self.assertFalse(manifest_trial(self.package,Pressure(),249,self.files))
        for obj,change in ((self.state,dict(sync="history")),(self.state,dict(versionmode="history")),
                           (self.state,dict(phase="submitted")),(self.state,dict(importid="present")),
                           (self.state,dict(trustImport=False)),(self.work,dict(child="other")),
                           (self.work,dict(snapshotMatches=248)),(self.work,dict(snapshotReadsSaved=245)),
                           (vars(self.pressure),dict(low=True)),(vars(self.pressure),dict(status=429)),
                           (vars(self.package),dict(blob_lanes=4)),(self.files,{"extra.xml":b"more"}),
                           (self.files,{"1.xml":b"x"*(4*1024*1024+1)})):
            with self.subTest(field=next(iter(change))),patch.dict(obj,change):
                self.assertFalse(eligible())

    def test_four_parallel_transfers_each_keep_both_snapshots_and_encryption(self):
        self.stage["5.xml"]=self.files["5.xml"]
        self.barrier=Barrier(4,timeout=4)
        self.stage_files()
        self.assertEqual(self.remote,self.files)
        self.assertEqual(self.stage,self.files)
        self.assertEqual(self.local_snapshots,self.files.keys())
        self.assertEqual(self.encrypted_snapshots,self.files.keys())
        self.assertEqual(len(self.threads),4)
        self.assertGreater(self.stats["xmlparallel"],0)
        self.assertGreater(self.stats["crypto"],0)
        self.assertNotIn("xmlserial",self.stats)

    def test_control_uses_sequential_execution_independent_of_transfer_width_bit(self):
        self.package.job=str(UUID(int=1))
        self.work["child"]=self.package.job
        self.stage_files()
        self.assertEqual(self.threads,{get_ident()})
        self.assertGreater(self.stats["xmlserial"],0)
        self.assertEqual(self.remote,self.files)

    def test_ineligible_upload_keeps_original_path_without_experiment_metrics(self):
        self.stage_files(False)
        self.assertEqual(self.threads,{get_ident()})
        self.assertEqual(self.encrypted_snapshots,self.files.keys())
        self.assertEqual(set(self.stats),{"crypto"})

    def test_foreign_checkpoint_cannot_be_encrypted(self):
        self.stage["2.xml"]=b"different"
        with self.assertRaisesRegex(TrialError,"ManifestCheckpointMismatch"):
            self.stage_files()
        self.assertNotIn("2.xml",self.remote)
        self.assertEqual(self.stage["2.xml"],b"different")

    def test_lease_failure_prevents_writes(self):
        self.package.guard.side_effect=ResourceModifiedError("lost")
        with self.assertRaises(ResourceModifiedError):
            self.stage_files()
        self.assertFalse(self.stage)
        self.assertFalse(self.remote)

    def test_shared_pressure_at_join_is_not_ignored(self):
        def check():
            if self.encrypted_snapshots==self.files.keys():
                self.pressure.status=503
        self.package.guard.side_effect=check
        with self.assertRaises(LocalBackoff):
            self.stage_files()
        self.assertEqual(self.encrypted_snapshots,self.files.keys())

    def test_pressure_after_eligibility_check_blocks_new_uploads(self):
        self.pressure.status=429
        with self.assertRaises(LocalBackoff):
            self.stage_files()
        self.assertFalse(self.stage)
        self.assertFalse(self.remote)

    def test_operator_stop_blocks_new_transfers_in_both_schedules(self):
        self.package.guard.job_gate=SimpleNamespace(check=Mock(side_effect=Stopping))
        for compare in (True,False):
            with self.subTest(compare=compare),self.assertRaises(Stopping):
                self.stage_files(compare)
        self.assertFalse(self.stage)
        self.assertFalse(self.remote)

    def test_stop_after_private_snapshot_never_uploads_ciphertext(self):
        def check(*args):
            if self.local_snapshots:
                raise Stopping
        self.package.guard.job_gate=SimpleNamespace(check=check)
        with self.assertRaises(Stopping):
            self.stage_files()
        self.assertTrue(self.local_snapshots)
        self.assertFalse(self.remote)
