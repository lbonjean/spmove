from threading import Barrier, Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

from pipeline_steps import blob_lanes
from trial_import import SMALL_BLOB, Trial, TrialError, azure_width, prepared_evidence, save_intents, stage_current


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
        self.assertEqual(lanes(),6)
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
        for last,expected in (("2",[8,8,6,6,6,4]),("d",[6,6,6,6,6,4])):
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
            child.stage_content=Trial.stage_content.__get__(child)
            child.saved.side_effect=lambda name,i=i:saved(i,name)
            members.append(child)
        prepared=prepared_evidence(members,workers=workers)
        with patch("trial_import.upload_encrypted",side_effect=upload):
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
        members[3].report.side_effect=TrialError("ManifestCheckpointMismatch")
        with self.assertRaisesRegex(TrialError,"ManifestCheckpointMismatch"):
            save_intents(members,documents,"drive","folder","site",parallel=True,workers=6)
        members[3].saved.side_effect=TrialError("JobEvidenceChanged")
        with self.assertRaisesRegex(TrialError,"JobEvidenceChanged"):
            prepared_evidence(members,workers=6)
