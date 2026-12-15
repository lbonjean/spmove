from threading import Barrier, Event, Lock, get_ident
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

from azure.core.exceptions import ResourceModifiedError
from copy_pressure import Pressure, LocalBackoff
from pipeline_steps import blob_lanes
from document_import import (SMALL_BLOB, DocumentImport, ImportFailure, azure_width, prepared_evidence,
                          save_intents, setup_with_evidence, stage_current)


class ParallelPreparationTests(TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",phase="preparing",
                   sync="current",versionmode="current",trustImport=True)
        package=self.package=DocumentImport(state,Mock(),Mock())
        package.prepared_package=True
        package.guard=Mock(pressure=Pressure())
        package.blob_lanes=6
        package.timing={}
        package.members=[SimpleNamespace(saved=Mock()) for _ in range(228)]

    def test_confirmed_drive_then_parallel_private_reads_then_join_before_provision(self):
        package=self.package
        confirmed=Event()
        barrier=Barrier(7,timeout=4)
        caller=get_ident()
        completed=[]
        def drive():
            confirmed.set()
            return {"id":"site"},"https://graph.microsoft.com/v1.0/drives/d"
        def get_record(i,name):
            self.assertTrue(confirmed.is_set())
            self.assertNotEqual(get_ident(),caller)
            if name=="inventory.json" and i<6:
                barrier.wait()
            if name=="resolutions.json":
                completed.append(i)
            return (i,name)
        def request(operation,*args,**kwargs):
            self.assertEqual(get_ident(),caller)
            if operation=="graph-library":
                barrier.wait()
            if operation=="graph-list":
                return {"id":str(uuid4())}
            if operation=="library-settings":
                return {"EnableVersioning":True}
            if operation=="provision-import-containers":
                self.assertEqual(sorted(completed),list(range(len(package.members))))
                raise ImportFailure("ReachedProvision")
            return {}
        package.destination_drive=drive
        package.request=request
        for i,member in enumerate(package.members):
            member.saved.side_effect=lambda name,i=i:get_record(i,name)
        with patch("document_import.SourceGraph"),patch.dict("os.environ",SOURCE_TENANT_ID="s",
                SOURCE_CLIENT_ID="id",SOURCE_CLIENT_SECRET="unused"),self.assertRaisesRegex(ImportFailure,"ReachedProvision"):
            package.submit(Mock())
        self.assertTrue(0<package.timing["evidenceoverlap"]<=package.timing["evidence"])
        self.assertTrue(all(m.saved.call_count==2 for m in package.members))

    def prepare(self,setup):
        return setup_with_evidence(self.package,self.package.members,setup,self.package.timing)

    def test_immutable_records_in_member_order_and_serial_fallback(self):
        p=self.package
        for i,member in enumerate(p.members):
            member.saved.side_effect=[i,-i]
        for obj,change in ((vars(p),dict(blob_lanes=4)),(vars(p),dict(prepared_package=False)),
                (vars(p),dict(members=p.members[:227])),(p.state,dict(sync="history")),
                (p.state,dict(phase="dispatching")),(p.state,dict(importid="sent")),
                (p.state,dict(trustImport=False)),(vars(p.guard.pressure),dict(low=True)),
                (vars(p.guard.pressure),dict(status=429))):
            with self.subTest(change=list(change)),patch.dict(obj,change):
                self.assertEqual(self.prepare(lambda:"ready"),("ready",None))
        self.assertFalse(any(m.saved.called for m in p.members))
        self.assertEqual(self.prepare(lambda:"ready"),("ready",[(i,-i) for i in range(len(p.members))]))

    def test_lost_lease_failed_read_or_backoff_prevents_provision(self):
        p=self.package
        p.guard.side_effect=ResourceModifiedError("lost")
        with self.assertRaises(ResourceModifiedError):
            self.prepare(lambda:self.fail("lost lease"))
        p.guard.side_effect=None
        p.members[0].saved.side_effect=ValueError("incomplete")
        with self.assertRaisesRegex(ValueError,"incomplete"):
            self.prepare(lambda:"ready")
        p.members[0].saved.side_effect=None
        with self.assertRaises(LocalBackoff):
            self.prepare(lambda:p.guard.pressure.observe(503,{"Retry-After":"60"},"destination-info"))
        self.assertEqual(p.guard.pressure.delay,60)
        p.blobs.assert_not_called()
        self.assertNotIn("evidenceoverlap",p.timing)

    def test_invalid_destination_cancel_pending_and_drain_started_reads(self):
        started=Event()
        release=Event()
        done=Event()
        def get(name):
            started.set()
            self.assertTrue(release.wait(4))
            done.set()
        for member in self.package.members:
            member.saved.side_effect=get
        def fail():
            self.assertTrue(started.wait(4))
            release.set()
            raise ImportFailure("VersioningDisabled")
        with self.assertRaisesRegex(ImportFailure,"VersioningDisabled"):
            self.prepare(fail)
        self.assertTrue(done.is_set())
        self.assertNotIn("evidence",self.package.timing)


class BlobLaneTests(TestCase):
    def setUp(self):
        self.job=SimpleNamespace(state=dict(sync="current"))
        self.data=dict(protectNumbers=True,stagingOpened=True,admitted=2)
        self.state=dict(sync="current",versionmode="current",trustImport=True)
        self.rows=[dict(id=str(n),path=f"m/{n}.eml",etag="tag",versions=[dict(bytes=1024)]) for n in range(249)]
        self.work={"child":"00000000-0000-5000-8000-000000000001","ids":[r["id"] for r in self.rows],
                   "singleRevisionBlobs":True,"import":self.state}
        self.local=dict(package=self.work,batch=dict(documents=self.rows))

    def test_only_intact_small_fresh_mail_groups_with_spare_capacity(self):
        def lanes():
            return blob_lanes(self.job,self.data,self.local)
        self.rows[0]["versions"][0]["bytes"]=SMALL_BLOB
        self.assertEqual(lanes(),8)
        with patch.dict(self.work,child=self.work["child"][:-1]+"2"):
            self.assertEqual(lanes(),8)
        for obj,change in ((self.job.state,dict(sync="history")),(self.job.state,dict(limited="quota")),
                           (self.data,dict(attempts=1)),(self.data,dict(admitted=6)),(self.data,dict(admitted=0)),
                           (self.data,dict(admitted=True)),(self.data,dict(admitted=5.0)),
                           (self.data,dict(stagingOpened=False)),(self.data,dict(protectNumbers=False)),
                           (self.data,dict(pressurestage="import")),(self.data,dict(downloadFault="HTTP429")),
                           (self.state,dict(trustImport=False)),(self.state,dict(versionmode="history")),
                           (self.work,dict(child="")),(self.work,dict(firstNumber=1)),
                           (self.work,dict(ids=self.work["ids"][:-1])),(self.work,dict(singleRevisionBlobs=False)),
                           (self.work,dict(historyStaging=True)),(self.work,dict(deferred={"old":"x"})),
                           (self.rows[0]["versions"][0],dict(bytes=SMALL_BLOB+1)),
                           (self.rows[0],dict(etag="")),(self.rows[0],dict(versions=[dict(bytes=1)]*2))):
            with self.subTest(change=next(iter(change))),patch.dict(obj,change):
                self.assertEqual(lanes(),4)
        for row in self.rows[:50]:
            row["path"]+=".txt"
        self.assertEqual(lanes(),4)

    def test_first_five_azure_transfers_use_stable_groups_without_increasing_graph_capacity(self):
        expected=[8,8,6,6,6,4]
        for last in ("2","d"):
            with patch.dict(self.work,child=self.work["child"][:-1]+last):
                for position,desired in enumerate(expected,1):
                    with patch.dict(self.data,admitted=position):
                        self.assertEqual(blob_lanes(self.job,self.data,self.local),desired)
                        with patch.dict(self.data,attempts=1):
                            self.assertEqual(blob_lanes(self.job,self.data,self.local),4)
                        with patch.dict(self.job.state,limited="quota"):
                            self.assertEqual(blob_lanes(self.job,self.data,self.local),4)
                        with patch.dict(self.data,pressurestage="download"):
                            self.assertEqual(blob_lanes(self.job,self.data,self.local),4)
                        with patch.dict(self.work,pausedReads=True):
                            self.assertEqual(blob_lanes(self.job,self.data,self.local),4)

    def test_revision_and_live_pressure_rechecked_before_snapshot_transfers(self):
        for workers in (6,8):
            with self.subTest(workers=workers):
                self.check_pressure(workers)

    def check_pressure(self,workers):
        pressure=SimpleNamespace(status=0,low=False)
        package=SimpleNamespace(blob_lanes=workers,state=self.state)
        revision=dict(bytes=SMALL_BLOB,trustImport=True)
        row=dict(revisions=[revision])
        evidence=[(row,None)]
        self.assertEqual(azure_width(package,pressure),workers)
        self.assertEqual(azure_width(package,pressure,evidence),workers)
        self.assertEqual(azure_width(package,None),4)
        for obj,change in ((vars(pressure),dict(low=True)),(vars(pressure),dict(status=429)),
                           (vars(package),dict(blob_lanes=9)),(vars(package),dict(blob_lanes=8.0)),
                           (self.state,dict(trustImport=False)),
                           (revision,dict(trustImport=False)),(revision,dict(bytes=SMALL_BLOB+1)),
                           (row,dict(revisions=[])),(row,dict(revisions=[revision]*2))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertEqual(azure_width(package,pressure,evidence),4)

    def test_wider_azure_transfers_share_four_private_recheck_slots_and_keep_manifest_order(self):
        for workers in (6,8):
            with self.subTest(workers=workers):
                self.check_order(workers)

    def check_order(self,workers):
        small=Barrier(4,timeout=5)
        transfers=Barrier(workers,timeout=5)
        reading=Barrier(workers,timeout=5)
        source=Mock()
        guard=Lock()
        current=peak=starts=0
        members=[]
        def private(*args):
            nonlocal current,peak,starts
            with guard:
                current+=1
                starts+=1
                peak=max(current,peak)
                early=starts<=4
            if early:
                small.wait()
            with guard:
                current-=1
        def upload(container,name,chunks,key,digest,*,size):
            self.assertEqual(size,1)
            self.assertIsNone(digest)
            transfers.wait()
            return 0
        def saved(index,name):
            if name=="resolutions.json":
                return index
            self.assertEqual(name,"inventory.json")
            reading.wait()
            return dict(siteId="site",itemId=str(index),driveId="src",
                        revisions=[dict(label="1.0",bytes=1,trustImport=True)])
        for i in range(workers):
            child=Mock(state=dict(self.state,package="p",sourceetag="before"),job=str(i),timing={},cipher_ns=0)
            blob=child.blobs.get_blob_client.return_value
            blob.create_snapshot.return_value=dict(snapshot=str(i))
            blob.download_blob.return_value.size=1
            child.stage_private.side_effect=private
            child.stage_content=DocumentImport.stage_content.__get__(child)
            child.saved.side_effect=lambda name,i=i:saved(i,name)
            members.append(child)
        prepared=prepared_evidence(members,workers=workers)
        with patch("document_import.upload_encrypted",side_effect=upload):
            result=stage_current(Mock(job="p"),members,prepared,source,Mock(),b"",dict(id="dst"),workers=workers)
        self.assertEqual((peak,starts,current),(4,workers,0))
        self.assertEqual([r[2] for r in result],list(range(workers)))
        self.assertEqual([r[1]["1.0"]["snapshot"] for r in result],[str(i) for i in range(workers)])
        source.open.assert_not_called()
        source.independent_reader.return_value.open.assert_not_called()
        for member in members:
            member.guard.assert_called_once()
            member.stage_private.assert_called_once()

    def test_changed_immutable_evidence_still_blocks_six_lane_submission(self):
        members=[Mock(job=str(i)) for i in range(12)]
        documents=[(dict(name=c.job),) for c in members]
        members[3].report.side_effect=ImportFailure("ManifestCheckpointMismatch")
        with self.assertRaisesRegex(ImportFailure,"ManifestCheckpointMismatch"):
            save_intents(members,documents,"drive","folder","site",parallel=True,workers=6)
        members[3].saved.side_effect=ImportFailure("JobEvidenceChanged")
        with self.assertRaisesRegex(ImportFailure,"JobEvidenceChanged"):
            prepared_evidence(members,workers=6)
