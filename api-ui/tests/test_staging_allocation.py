import unittest
from unittest.mock import Mock, patch
from uuid import uuid4,uuid5,UUID

from library_job import LibraryJob
from pipeline_buffer import release
import pipeline_parent as parent
import pipeline_store as store
from pipeline_steps import advance
from staging_allocation import Admission, validate_folder, waiting_for_numbers
from test_library_copy import Blobs
from trial_import import Trial, TrialError


@patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
class AllocationTests(unittest.TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",sync="current",
                   versionmode="current",sourcetenant="a",desttenant="b",sourcedrive="src",destdrive="dst",
                   sourcesite="srcsite",destsite="dstsite",submitter="test",phase="preparing",kind="library")
        self.job=LibraryJob(state,Blobs(),Mock())
        self.job.guard=Mock()
        self.job.destination_drive=Mock()
        self.job.settings=Mock(return_value=dict(EnableVersioning=True))
        self.job.transfer_limits=dict(download=2,upload=10,trustImport=True)

    def assigned(self,count=64):
        rows=[dict(id=str(uuid4()),path=f"folder/file-{i}.txt",etag="v1",versions=[dict(bytes=1024)])
              for i in range(count)]
        for item in rows:
            item["workid"]="0/"+item["id"]
        progress=dict(batch=dict(documents=rows),sync=dict(mode="current"),folders={"folder":{"id":"final"}})
        key=str(uuid5(UUID(self.job.job),"package/"+rows[0]["workid"]))
        data=parent.initial(self.job,progress,dict(child=key,ids=[r["id"] for r in rows]))
        data["step"]="package"
        with patch("pipeline_steps.prepare"):
            self.assertEqual(advance(self.job,data,Mock()),("prepared",0))
        data["step"]="prepared"
        store.record(self.job.blobs,self.job.job,key).upload_blob(store.encoded(data))
        return data

    def test_open_every_admitted_folder_before_notifying_a_dense_batch(self):
        dense,small,waiting=self.assigned(),self.assigned(1),self.assigned(3)
        calls=[]
        def create(op,url,body):
            self.assertEqual(op,"create-trial-folder")
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            self.assertTrue(url.endswith("/drives/dst/root/children"))
            calls.append(body["name"])
            return dict(id=str(uuid4()),webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(Trial,"request",side_effect=create),patch.object(store,"send") as send:
            release(self.job,[dense,small,waiting],2)
            send.assert_not_called()
            self.assertEqual(calls,["spmove-"+d["key"] for d in (dense,small)])
            for record in (dense,small):
                self.assertEqual(record["step"],"import")
                self.assertTrue(record["stagingOpened"])
                self.assertTrue(record["local"]["package"]["folderReady"])
                owner=Trial(record["local"]["package"]["import"],self.job.blobs,self.job.credential)
                self.assertEqual(owner.staging_folder("dst",create=False),owner.saved("folder.json"))
            release(self.job,[dense,small,waiting],3)
            self.assertEqual(len(calls),2)
            self.assertEqual(waiting["step"],"prepared")
            self.assertTrue(self.job.defer_folders)
        self.job.destination_drive.assert_called_once()

    def test_no_new_allocation_until_the_highest_pending_range_is_behind_the_list(self):
        first,second,small=self.assigned(64),self.assigned(90),self.assigned(1)
        for start,data in ((10,first),(100,second)):
            data.update(step="status",stagingOpened=True)
            work=data["local"]["package"]
            work.update(firstNumber=start,folderReady=True)
            work["import"].update(phase="submitted",importid=str(uuid4()))
        self.job.request=Mock(side_effect=[dict(id=str(uuid4())),dict(value=[dict(Id=188)])])
        pending=[first,second,small]
        release(self.job,pending,4)
        self.assertTrue(self.job.defer_folders)
        self.assertEqual(small["step"],"prepared")
        self.assertTrue(waiting_for_numbers(self.job,[first,second]))
        self.assertEqual(self.job.request.call_count,2)
        self.job.observed_list_id=189
        release(self.job,pending,4)
        self.assertFalse(self.job.defer_folders)
        self.assertEqual(small["step"],"import")
        self.assertNotIn("stagingOpened",small)

    def test_lower_list_read_never_reuses_an_observed_staging_number(self):
        self.assertEqual(store.reserve(self.job,31,64,folder_id="35"),36)
        self.assertEqual(store.reserve(self.job,36,64,folder_id="34"),100)

    def test_ordinary_small_admission_keeps_its_original_folder_timing(self):
        data=self.assigned(63)
        self.assertNotIn("protectNumbers",data)
        release(self.job,[data],2)
        self.assertEqual(data["step"],"import")
        self.job.destination_drive.assert_not_called()
        self.assertFalse(self.job.defer_folders)

    def test_no_early_creation_during_legacy_upload_pressure_or_invalid_ownership(self):
        dense,legacy=self.assigned(),self.assigned(1)
        legacy["step"]="import"
        release(self.job,[dense,legacy],3)
        self.assertEqual(dense["step"],"prepared")
        self.job.destination_paused=True
        release(self.job,[dense],2)
        self.assertEqual(dense["step"],"prepared")
        self.job.destination_paused=False
        wave=Admission(self.job,[dense])
        for changes in (dict(parent=str(uuid4())),dict(key=str(uuid4())),dict(step="import")):
            with self.assertRaisesRegex(TrialError,"PackageIdentityMismatch"):
                wave.open(dict(dense,**changes),Mock())
        self.job.destination_drive.assert_not_called()
        self.job.settings.return_value=dict(EnableVersioning=False)
        with self.assertRaisesRegex(TrialError,"VersioningDisabled"):
            wave.open(dense,Mock())
        owner=Trial(dense["local"]["package"]["import"],self.job.blobs,self.job.credential)
        with self.assertRaisesRegex(TrialError,"MissingStagingFolder"):
            owner.staging_folder("dst",create=False)

    def test_initial_folder_requires_unchanged_root_name_item_drive_and_no_children(self):
        key=str(uuid4())
        name="spmove-"+key
        root=dict(id="dst",webUrl=self.job.site+"/Shared%20Documents")
        proof=dict(id="temp",webUrl=self.job.site+"/Shared Documents/"+name)
        item=dict(proof,name=name,folder=dict(childCount=0),parentReference=dict(driveId="dst"))
        validate_folder(key,root,proof,item)
        for changes in (dict(id="other"),dict(name="other"),dict(webUrl="other"),dict(remoteItem={}),
                        dict(folder={}),dict(folder=dict(childCount=1)),dict(parentReference=dict(driveId="src"))):
            with self.assertRaisesRegex(TrialError,"StagedIdentityMismatch"):
                validate_folder(key,root,proof,dict(item,**changes))
        for path in (root["webUrl"]+"/other/"+name,"https://other.invalid/Shared Documents/"+name):
            with self.assertRaisesRegex(TrialError,"StagedIdentityMismatch"):
                validate_folder(key,root,dict(proof,webUrl=path),dict(item,webUrl=path))
