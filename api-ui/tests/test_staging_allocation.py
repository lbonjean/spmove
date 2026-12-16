import unittest
from contextlib import nullcontext
from time import time
from unittest.mock import Mock, patch
from uuid import uuid4,uuid5,UUID

from library_job import LibraryJob
from pipeline_buffer import release
import pipeline_parent as parent
import pipeline_store as store
from pipeline_steps import advance
from staging_allocation import (Admission, large_parent, next_parent, resume_parents, staged_peer,
                                validate_folder, waiting_for_numbers)
from test_library_copy import Blobs
from document_import import DocumentImport, ImportFailure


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
            self.assertEqual(op,"create-staging-folder")
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            self.assertTrue(url.endswith("/drives/dst/root/children"))
            calls.append(body["name"])
            return dict(id=str(uuid4()),webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(DocumentImport,"request",side_effect=create),patch.object(store,"send") as send:
            release(self.job,[dense,small,waiting],2)
            send.assert_not_called()
            self.assertEqual(calls,["spmove-"+d["key"] for d in (dense,small)])
            for record in (dense,small):
                self.assertEqual(record["step"],"import")
                self.assertTrue(record["stagingOpened"])
                self.assertTrue(record["local"]["package"]["folderReady"])
                owner=DocumentImport(record["local"]["package"]["import"],self.job.blobs,self.job.credential)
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

    def persist(self,data):
        blob=store.record(self.job.blobs,self.job.job,data["key"])
        blob.upload_blob(store.encoded(data),overwrite=True)
        return blob

    def staged(self,stage="package"):
        peer=self.assigned()
        peer.pop("protectNumbers")
        peer["step"]=stage
        if stage=="download":
            work=peer["local"]["package"]
            work["downloaded"]={work["ids"][0]:"staged"}
        self.persist(peer)
        return peer

    def open_pair(self,stage="package"):
        leader,peer=self.assigned(),self.staged(stage)
        folders=[]
        def create(op,url,body=None):
            if op=="resolve-staging-folder":
                self.assertIsNone(body)
                self.assertTrue(url.endswith("/drives/dst/items/f2?$select=id,sharepointIds"))
                return dict(id="f2",sharepointIds=dict(listItemId="32"))
            self.assertEqual(op,"create-staging-folder")
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            folders.append(body["name"])
            return dict(id="f"+str(len(folders)),webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(DocumentImport,"request",side_effect=create),patch.object(store,"send") as send:
            release(self.job,[leader,peer],2)
            send.assert_not_called()
        self.assertEqual(folders,["spmove-"+v["key"] for v in (leader,peer)])
        self.assertEqual(leader["step"],"import")
        self.assertEqual(peer["step"],stage)
        for data in (leader,peer):
            self.assertEqual(store.read(store.record(self.job.blobs,self.job.job,data["key"])),data)
        self.assertEqual(leader["reservedPeer"],peer["key"])
        self.assertEqual(peer["reservedFor"],leader["key"])
        self.assertEqual(peer["reservedFolder"],"f2")
        self.assertTrue(peer["local"]["package"]["folderReady"])
        self.assertTrue(self.job.defer_folders)
        self.job.observed_list_id=30
        leader["step"]="status"
        work=leader["local"]["package"]
        work["firstNumber"]=store.reserve(self.job,31,64,folder_id="31")
        self.assertEqual(work["firstNumber"],33)
        work["import"].update(phase="submitted",importid=str(uuid4()))
        self.persist(leader)
        peer["local"]["package"].pop("downloaded",None)
        peer.update(step="package")
        with patch("pipeline_steps.prepare"):
            self.assertEqual(advance(self.job,peer,Mock()),("prepared",0))
        peer.update(step="prepared")
        self.persist(peer)
        return leader,peer

    def test_only_the_sealed_peer_can_use_its_own_folder_while_the_leader_waits(self):
        first,peer=self.open_pair("download")
        waiting=self.assigned()
        pending=[first,waiting,peer]
        with patch.object(DocumentImport,"request") as request:
            release(self.job,pending,1)
            self.assertEqual(peer["step"],"prepared")
            self.job.destination_paused=True
            release(self.job,pending,3)
            self.assertEqual(peer["step"],"prepared")
            self.job.destination_paused=False
            release(self.job,pending,3)
            self.assertEqual(peer["step"],"import")
            self.assertEqual(peer["admitted"],2)
            self.assertEqual(waiting["step"],"prepared")
            self.assertTrue(self.job.defer_folders)
            self.assertEqual(store.reserve(self.job,31,64,folder_id="32"),97)
            release(self.job,pending,3)
            self.assertEqual(waiting["step"],"prepared")
            request.assert_not_called()

    def test_peer_requires_the_numbered_acknowledgement_and_unchanged_folder_evidence(self):
        first,peer=self.open_pair()
        pending=[first,peer]
        work=first["local"]["package"]
        with patch.object(DocumentImport,"request") as request:
            for other in (dict(first,step="import"),dict(first,reservedPeer="other"),
                          dict(first,pollFault="HTTP500"),dict(first,limited="quota"),
                          dict(first,serviceClock={"ambiguous":True}),dict(first,serviceClock={"issue":True})):
                release(self.job,[other,peer],3)
                self.assertEqual(peer["step"],"prepared")
            release(self.job,[first,dict(step="status",local={}),peer],3)
            self.assertEqual(peer["step"],"prepared")
            self.job.transfer_limits["trustImport"]=False
            release(self.job,pending,3)
            self.assertEqual(peer["step"],"prepared")
            self.job.transfer_limits["trustImport"]=True
            for number in (None,32,0):
                work["firstNumber"]=number
                release(self.job,pending,3)
                self.assertEqual(peer["step"],"prepared")
            work["firstNumber"]=33
            state=work["import"]
            state["partial"]=True
            release(self.job,pending,3)
            self.assertEqual(peer["step"],"prepared")
            del state["partial"]
            peer["reservedFolder"]="other"
            self.persist(peer)
            with self.assertRaisesRegex(ImportFailure,"StagedIdentityMismatch"):
                release(self.job,pending,3)
            with patch.object(DocumentImport,"saved",side_effect=store.ResourceNotFoundError()):
                with self.assertRaisesRegex(ImportFailure,"MissingStagingFolder"):
                    release(self.job,pending,3)
            request.assert_not_called()

    def test_only_clean_assigned_current_groups_with_saved_payloads_can_pair(self):
        peer=self.staged("download")
        work=peer["local"]["package"]
        self.assertTrue(staged_peer(peer))
        original=dict(work)
        for change in (dict(historyStaging=True),dict(deferred={"a":"error"}),dict(downloaded={}),
                       dict(downloaded={"other":"staged"}),dict(downloaded={work["ids"][0]:"paused"}),
                       dict(folderReady=True),dict(pausedReads={"a":{}}),dict(ids=work["ids"][:-1])):
            work.update(change)
            self.assertFalse(staged_peer(peer))
            work.clear()
            work.update(original)
        for change in (dict(limited="quota"),dict(step="status"),dict(error="StageError"),dict(attempts=1)):
            self.assertFalse(staged_peer(dict(peer,**change)))
        self.assertFalse(staged_peer(dict(step="download",local={})))
        work["import"]["trustImport"]=False
        self.assertFalse(staged_peer(peer))

    def test_no_reservation_when_peer_is_leased_or_changes_stage(self):
        peer=self.staged()
        leader=self.assigned()
        lock=store.locked
        record=store.record(self.job.blobs,self.job.job,peer["key"])
        def busy(blob):
            return nullcontext(None) if blob is record else lock(blob)
        with patch.object(store,"locked",side_effect=busy),patch.object(DocumentImport,"staging_folder") as create:
            release(self.job,[leader,peer],3)
            create.assert_called_once_with("dst")
            self.assertNotIn("reservedPeer",leader)
        leader=self.assigned()
        self.persist(dict(peer,step="fallback"))
        with patch.object(DocumentImport,"staging_folder") as create:
            release(self.job,[leader,peer],2)
            create.assert_called_once_with("dst")
            self.assertNotIn("reservedFor",peer)
            self.assertEqual(store.read(record)["step"],"fallback")

    def test_full_wave_binds_at_most_one_extra_ready_group_without_delaying_admission(self):
        first,leader,small,peer,other=self.assigned(1),self.assigned(200),self.assigned(46),self.assigned(199),self.assigned(64)
        pending=[first,leader,small,peer,other]
        self.assertTrue(staged_peer(peer,ready=True))
        self.assertFalse(staged_peer(peer))
        folders=[]
        def create(op,url,body=None):
            if op=="resolve-staging-folder":
                self.assertTrue(url.endswith("/drives/dst/items/f3?$select=id,sharepointIds"))
                return dict(id="f3",sharepointIds=dict(listItemId="32"))
            self.assertEqual(op,"create-staging-folder")
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            folders.append(body["name"])
            return dict(id="f"+str(len(folders)),webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(DocumentImport,"request",side_effect=create):
            release(self.job,pending,2)
        self.assertEqual(folders,["spmove-"+v["key"] for v in (first,leader,peer)])
        self.assertEqual([d["step"] for d in pending],["import","import","prepared","prepared","prepared"])
        self.assertEqual(leader["reservedPeer"],peer["key"])
        self.assertEqual(peer["reservedFor"],leader["key"])
        self.assertEqual(peer["reservedNumber"],32)
        self.assertNotIn("reservedFor",other)
        self.assertEqual(store.reserve(self.job,31,1,folder_id="30"),33)
        leader.update(step="status")
        work=leader["local"]["package"]
        work.update(firstNumber=store.reserve(self.job,32,200,folder_id="31"))
        work["import"].update(phase="submitted",importid=str(uuid4()))
        self.persist(leader)
        self.job.observed_list_id=42
        with patch.object(DocumentImport,"request") as request:
            release(self.job,pending,4)
            self.assertEqual(peer["step"],"prepared")
            release(self.job,pending[1:],2)
            self.assertEqual(peer["step"],"import")
            self.assertEqual(peer["admitted"],2)
            self.assertTrue(self.job.defer_folders)
            self.assertEqual(store.reserve(self.job,43,199,folder_id="32"),234)
            self.assertEqual(small["step"],"prepared")
            self.assertEqual(other["step"],"prepared")
            request.assert_not_called()

    def test_ready_reservation_respects_window_and_prior_folders(self):
        for field in ("protectNumbers","preparedAt"):
            peer=self.assigned()
            peer.pop(field)
            self.assertFalse(staged_peer(peer,ready=True))
        self.job.download_paused=True
        with patch.object(DocumentImport,"staging_folder") as create:
            leader,other,waiting=self.assigned(),self.assigned(),self.assigned()
            release(self.job,[leader,other,waiting],2)
            self.assertEqual(create.call_count,2)
            self.assertNotIn("reservedFor",waiting)
            self.job.download_paused=False
            create.reset_mock()
            release(self.job,[self.assigned(),self.assigned(),waiting],1)
            create.assert_called_once_with("dst")
            self.assertNotIn("reservedFor",waiting)

    def mail_wave(self):
        wave=[self.assigned(228) for _ in range(3)]
        for i,data in enumerate(wave):
            for j,row in enumerate(data["local"]["batch"]["documents"]):
                row["path"]=f"folder/{i}-{j}.eml"
            self.persist(data)
        prior=wave[0]
        prior.update(step="status",stagingOpened=True,admitted=1,submittedAt=time()-55)
        work=prior["local"]["package"]
        work.update(folderReady=True,firstNumber=100)
        work["import"].update(phase="submitted",importid=str(uuid4()))
        self.persist(prior)
        self.job.observed_list_id=327
        return wave

    def test_fill_last_slot_after_prior_number_range_without_admitting_a_third_import(self):
        prior,leader,peer=self.mail_wave()
        original=store.encoded(prior)
        with patch.object(DocumentImport,"staging_folder",side_effect=[{"id":"one"},{"id":"two"}]) as create, \
                patch.object(DocumentImport,"request",return_value=dict(id="two",sharepointIds=dict(listItemId="329"))), \
                patch.object(store,"send") as send:
            self.job.observed_list_id=326
            release(self.job,[prior,leader,peer],2)
            create.assert_not_called()
            self.job.observed_list_id=327
            release(self.job,[prior,leader,peer],2)
            self.assertEqual(create.call_count,2)
            self.assertEqual([d["step"] for d in (prior,leader,peer)],["status","import","prepared"])
            self.assertEqual(leader["admitted"],2)
            self.assertTrue(leader["precedingRangeReady"])
            self.assertEqual(leader["reservedPeer"],peer["key"])
            self.assertEqual(peer["reservedFor"],leader["key"])
            self.assertEqual(peer["reservedNumber"],329)
            self.assertEqual(store.read(store.record(self.job.blobs,self.job.job,peer["key"])),peer)
            self.assertEqual(store.encoded(prior),original)
            send.assert_not_called()
        leader.update(step="status")
        work=leader["local"]["package"]
        work["firstNumber"]=store.reserve(self.job,328,228,folder_id="328")
        self.assertEqual(work["firstNumber"],330)
        work["import"].update(phase="submitted",importid=str(uuid4()))
        self.persist(leader)
        with patch.object(DocumentImport,"staging_folder",return_value={"id":"two"}) as folder:
            release(self.job,[prior,leader,peer],2)
            release(self.job,[leader,peer],1)
            folder.assert_not_called()
            release(self.job,[leader,peer],2)
            folder.assert_called_once_with("dst",create=False)
            self.assertEqual(peer["step"],"import")
            self.assertEqual(store.reserve(self.job,328,228,folder_id="329"),558)

    def test_rolling_folder_requires_one_clean_unpolled_numbered_mail_import(self):
        prior,leader,peer=self.mail_wave()
        wave=[prior,leader,peer]
        check=Admission(self.job,wave).numbered_predecessor
        self.assertTrue(check(leader,wave))
        with patch.dict(prior,admitted=2):
            self.assertTrue(check(leader,wave))
        self.assertFalse(Admission(self.job,wave+[dict(prior)]).numbered_predecessor(leader,wave))
        for change in (dict(polls=1),dict(attempts=1),dict(limited="HTTP503"),dict(error="SharedBackoff"),
                       dict(admitted=11),dict(parent="other"),dict(stagingOpened=False),dict(reservedPeer="older"),
                       dict(serviceClock={"ambiguous":True}),dict(submittedAt=None)):
            with self.subTest(change=change),patch.dict(prior,change):
                self.assertFalse(check(leader,wave))
        for field in ("orderTrial","preferredOrder","spacedOrder","highestFirst"):
            with patch.dict(prior["local"]["package"],{field:True}):
                self.assertFalse(check(leader,wave))
        for stage in ("uncertain","import","fallback"):
            with self.subTest(stage=stage):
                self.assertFalse(check(leader,wave+[dict(step=stage)]))
        self.job.observed_list_id=326
        self.assertFalse(check(leader,wave))

    def test_rolling_folder_does_not_bind_an_earlier_folder_or_nonmail_peer(self):
        for mail in (False,True):
            prior,leader,peer=self.mail_wave()
            if not mail:
                peer=self.assigned(228)
            with patch.object(DocumentImport,"staging_folder",return_value={"id":"spare"}) as folder, \
                    patch.object(DocumentImport,"request",return_value=dict(id="spare",sharepointIds=dict(listItemId="327"))):
                release(self.job,[prior,leader,peer],2)
                self.assertEqual(folder.call_count,2 if mail else 1)
                self.assertEqual(leader["step"],"import")
                self.assertNotIn("reservedPeer",leader)
                self.assertNotIn("reservedFor",peer)
                self.assertEqual(peer["step"],"prepared")

    def test_generic_notice_requires_recent_repeated_evidence_before_a_reserved_admission(self):
        first,peer=self.open_pair()
        report=dict(event="JobProgress",received=time()-950,stamp="t",created=34)
        first.update(serviceClock=dict(JobQueued="queued",JobStart="started",issue=True,notices={"warning+none":1}),
                     submittedAt=time()-1000,polls=15,lastPollAt=time()-10,serviceReport=report)
        first["local"]["package"]["import"]["lastevent"]="JobProgress"
        with patch.object(DocumentImport,"request") as request:
            for change in (dict(polls=14),dict(statusReview="changed"),dict(lastPollAt=time()-100),
                           dict(serviceReport={"retries":1}),dict(serviceReport={"sqlWaitMs":1})):
                release(self.job,[dict(first,**change),peer],2)
                self.assertEqual(peer["step"],"prepared")
            for change in (dict(ambiguous=True),dict(notices={"warning+none":2}),dict(notices={"error+other":1})):
                with patch.dict(first["serviceClock"],change):
                    release(self.job,[first,peer],2)
                    self.assertEqual(peer["step"],"prepared")
            release(self.job,[first,peer],2)
            self.assertEqual(peer["step"],"import")
            request.assert_not_called()

    def test_no_reservation_without_spare_capacity_or_with_two_prepared_imports(self):
        peer=self.staged()
        with patch.object(DocumentImport,"staging_folder") as create:
            release(self.job,[self.assigned(),peer],1)
            self.assertEqual(create.call_count,1)
            release(self.job,[self.assigned(),peer,self.assigned()],3)
            self.assertEqual(create.call_count,3)
            self.assertNotIn("reservedFor",peer)

    def test_bad_number_or_wrong_identity_cannot_authorize_either_upload(self):
        for item in (dict(id="f2",sharepointIds=dict(listItemId="0")),dict(id="f2"),
                     dict(id="different",sharepointIds=dict(listItemId="35"))):
            first,peer=self.assigned(),self.staged()
            with patch.object(DocumentImport,"staging_folder",return_value=dict(id="f2")), \
                    patch.object(DocumentImport,"request",return_value=item), \
                    self.assertRaisesRegex(ImportFailure,"StagedIdentityMismatch"):
                release(self.job,[first,peer],2)
            self.assertEqual(first["step"],"prepared")
            self.assertNotIn("reservedPeer",first)
            self.assertNotIn("reservedFor",peer)

    def test_wrong_owner_and_changed_peer_identity_stop_before_the_second_folder(self):
        first,peer=self.assigned(),self.staged()
        blob=self.persist(peer)
        for changes in (dict(parent=str(uuid4())),dict(key=str(uuid4()))):
            blob.upload_blob(store.encoded(dict(peer,**changes)),overwrite=True)
            with patch.object(DocumentImport,"staging_folder") as create,self.assertRaisesRegex(ImportFailure,"PackageIdentityMismatch"):
                release(self.job,[first,peer],2)
            create.assert_called_once_with("dst")
            self.assertEqual(first["step"],"prepared")
            self.assertNotIn("reservedPeer",first)

    def upcoming(self):
        names=["new/a","other/b","new/c","missing/deep/d","existing/e","existing/f","existing/g"]
        rows=[dict(id=str(n),path=name,versions=[dict(bytes=3)]) for n,name in enumerate(names)]
        rows[6]["serial"]=True
        return dict(pipeline=[dict(ids=["4"])],folders={"":{"id":"root"},"existing":{"id":"ready"}},
                    outcomes={"5":{"outcome":"failed"}},batch=dict(documents=rows),sync={},warnings={})

    def test_select_one_direct_parent_only_when_all_downloads_are_waiting(self):
        progress=self.upcoming()
        self.assertEqual(next_parent(progress),"new")
        progress["folders"]["new"]={"blocked":True}
        self.assertEqual(next_parent(progress),"other")
        progress["folders"]["other"]={"blocked":True}
        self.assertIsNone(next_parent(progress))
        del progress["folders"]["new"]
        progress["batch"]["documents"][6].pop("serial")
        self.assertIsNone(next_parent(progress))

    def test_first_admission_prepares_one_parent_before_opening_staging(self):
        first,second=self.assigned(),self.assigned()
        progress=self.upcoming()
        self.job.checkpoint=Mock()
        self.job.optional_item=Mock(return_value=None)
        calls=[]
        def create(op,url,body):
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            calls.append((op,body["name"]))
            return dict(id=str(uuid4()),name=body["name"],webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(DocumentImport,"request",side_effect=create):
            release(self.job,[first,second],2,progress=progress)
        self.assertEqual(calls,[("create-library-folder","new"),
            ("create-staging-folder","spmove-"+first["key"]),("create-staging-folder","spmove-"+second["key"])])
        self.assertTrue(progress["folders"]["new"]["created"])
        self.job.checkpoint.assert_called_once_with(progress)
        self.assertTrue(self.job.defer_folders)
        self.assertFalse(resume_parents(self.job,[first,second]))

    def test_parent_defers_on_pressure_and_while_downloads_are_busy(self):
        progress=self.upcoming()
        first=self.assigned()
        def pause(*_):
            self.job.destination_paused=True
        with patch("library_sync.ensure_folder",side_effect=pause) as ensure,patch.object(DocumentImport,"staging_folder") as open_:
            release(self.job,[first],1,progress=progress)
            self.assertEqual(first["step"],"prepared")
            open_.assert_not_called()
            self.job.destination_paused=False
            release(self.job,[first,dict(step="download",local={})],1,progress=progress)
            self.assertEqual(first["step"],"import")
            ensure.assert_called_once()

    def upcoming_video(self):
        progress=self.upcoming()
        progress["sync"].update(page=2,mode="current",largesuccess=2)
        progress["batch"]["documents"].append(dict(id="video",etag="original",workid="1/video",
            path="media/file.mp4",deltaparent="source",versions=[dict(bytes=1_463_000_000)]))
        return progress

    def test_idle_readers_get_a_direct_media_parent_before_any_staging_folders(self):
        progress=self.upcoming_video()
        first=self.assigned()
        self.job.checkpoint=Mock()
        self.job.optional_item=Mock(return_value=None)
        calls=[]
        def create(op,url,body):
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            calls.append(body["name"])
            return dict(name=body["name"],id=str(uuid4()),webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(DocumentImport,"request",side_effect=create):
            release(self.job,[first],2,progress=progress)
        self.assertEqual(calls,["new","media","spmove-"+first["key"]])
        self.assertEqual(self.job.checkpoint.call_count,2)
        self.assertTrue(first["largeParentReady"])
        self.assertEqual(progress["pipeline"],[dict(ids=["4"])])

    def test_large_parent_does_not_assign_or_revisit_ambiguous_work(self):
        progress=self.upcoming_video()
        row=progress["batch"]["documents"][-1]
        self.assertEqual(large_parent(progress,"new"),"media")
        for change in (dict(serial=True),dict(omission=True),dict(pendingLength=True),dict(etag=""),
                       dict(path="sub/media/movie.mp4"),dict(path="new/movie.mp4"),dict(path="media/book.one"),
                       dict(workid="1/video/individual"),dict(workid="3/video"),dict(versions=[dict(bytes=98)])):
            with self.subTest(change=change),patch.dict(row,change):
                self.assertIsNone(large_parent(progress,"new"))
        with patch.dict(progress["sync"],closedIds={"video":"failed"}):
            self.assertIsNone(large_parent(progress,"new"))
        with patch.dict(progress["outcomes"],video={"outcome":"failed"}):
            self.assertIsNone(large_parent(progress,"new"))
        progress["batch"]["documents"].append(dict(row,id="other",path="MEDIA/FILE.MP4"))
        self.assertIsNone(large_parent(progress,"new"))

    def waiting_video(self):
        progress=self.upcoming_video()
        progress["sync"]["page"]=3
        # A regular path is already usable. It can keep smaller packages
        # eligible while the large file never gets a chance to start.
        progress["batch"]["documents"][6].pop("serial")
        self.assertIsNone(next_parent(progress))
        return progress

    def test_prepare_one_waiting_parent_when_smaller_work_remains_available(self):
        first=self.assigned()
        progress=self.waiting_video()
        self.job.checkpoint=Mock()
        self.job.optional_item=Mock(return_value=None)
        calls=[]
        def create(op,url,body):
            self.assertEqual(body["@microsoft.graph.conflictBehavior"],"fail")
            calls.append(body["name"])
            return dict(name=body["name"],id=str(uuid4()),webUrl=self.job.site+"/library/"+body["name"])
        with patch.object(DocumentImport,"request",side_effect=create):
            release(self.job,[first],2,progress=progress)
        self.assertEqual(calls,["media","spmove-"+first["key"]])
        self.assertTrue(first["waitingParentReady"])
        self.assertTrue(progress["folders"]["media"]["created"])
        self.job.checkpoint.assert_called_once_with(progress)
        self.assertEqual(progress["pipeline"],[dict(ids=["4"])])
        self.assertNotIn("video",progress["outcomes"])

    def waiting_chain(self):
        progress=self.waiting_video()
        progress["batch"]["folders"]=[
            dict(path="media",id="first",etag="original"),
            dict(path="media/day",id="second",etag="day"),
            dict(path="media/day/take",id="source",etag="take")]
        progress["batch"]["documents"][-1].update(path="media/day/take/file.mp4",
                                                 versions=[dict(bytes=396_400_000)])
        return progress

    def test_prepare_only_one_proven_step_towards_an_older_ranged_file(self):
        progress=self.waiting_chain()
        self.assertIsNone(large_parent(progress,"other"))
        first=self.assigned()
        self.job.checkpoint=Mock()
        self.job.optional_item=Mock(return_value=None)
        with patch.object(DocumentImport,"staging_folder"),patch.object(DocumentImport,"request",return_value={
                "id":"new","name":"media"}) as create:
            release(self.job,[first,dict(step="download",local={})],2,progress=progress)
        create.assert_called_once()
        self.assertEqual(create.call_args.args[2],{"name":"media","folder":{},
                                                  "@microsoft.graph.conflictBehavior":"fail"})
        self.assertTrue(first["waitingParentReady"])
        self.assertEqual(progress["folders"]["media"]["id"],"new")
        self.assertNotIn("media/day",progress["folders"])
        self.job.checkpoint.assert_called_once_with(progress)
        self.assertEqual(large_parent(progress,None,waiting=True),"media/day")
        progress["folders"]["media/day"]={"id":"existing"}
        self.assertEqual(large_parent(progress,None,waiting=True),"media/day/take")
        progress["folders"]["media/day/take"]={"id":"last"}
        self.assertIsNone(large_parent(progress,None,waiting=True))

    def test_waiting_ranged_file_needs_complete_unique_source_path_and_unchanged_parent(self):
        for condition in ("small","case","duplicate","unseen","wrong-parent","unconfirmed","blocked",
                          "renamed","recent","active","closed","prior","notebook"):
            progress=self.waiting_chain()
            folders=progress["batch"]["folders"]
            row=progress["batch"]["documents"][-1]
            if condition=="small":
                row["versions"][0]["bytes"]=96*1024*1024-1
            if condition=="case":
                progress["folders"]["MEDIA"]={"id":"different"}
            if condition=="duplicate":
                folders.append(dict(folders[1],path="media/DAY"))
            if condition=="unseen":
                del folders[1]
            if condition=="wrong-parent":
                row["deltaparent"]="different"
            if condition=="unconfirmed":
                del folders[1]["etag"]
            if condition=="blocked":
                progress["folders"]["media"]={"id":"new","blocked":True}
            if condition=="renamed":
                progress["folders"]["media"]={"id":"new","nameverified":False}
            if condition=="recent":
                progress["sync"]["page"]=2
            if condition=="active":
                progress["pipeline"].append(dict(ids=["video"]))
            if condition=="closed":
                progress["sync"]["closedIds"]={"video":"failed"}
            if condition=="prior":
                progress["outcomes"]["video"]={"outcome":"failed"}
            if condition=="notebook":
                row["path"]="media/day/take/section.one"
            with self.subTest(condition=condition):
                self.assertIsNone(large_parent(progress,None,waiting=True))

    def test_one_reader_may_be_busy_only_after_the_previous_range_is_filled(self):
        first=self.assigned()
        prior=self.assigned()
        prior.update(step="status",stagingOpened=True)
        work=prior["local"]["package"]
        work["firstNumber"]=100
        work["import"].update(phase="submitted",importid=str(uuid4()))
        last=100+len(work["ids"])-1
        self.job.observed_list_id=last-1
        progress=self.waiting_video()
        pending=[first,prior,dict(step="download",local={})]
        self.job.checkpoint=Mock()
        self.job.optional_item=Mock(return_value=dict(id="existing",name="media",folder={}))
        with patch.object(DocumentImport,"staging_folder") as create:
            release(self.job,pending,2,progress=progress)
            self.job.optional_item.assert_not_called()
            create.assert_not_called()
            self.assertEqual(first["step"],"prepared")
            self.job.observed_list_id=last
            release(self.job,pending,2,progress=progress)
            create.assert_called_once()
        self.assertTrue(first["waitingParentReady"])
        self.assertFalse(progress["folders"]["media"]["created"])
        self.assertEqual(progress["folders"]["media"]["id"],"existing")
        self.job.checkpoint.assert_not_called()

    def test_waiting_parent_needs_age_clear_ownership_and_an_available_reader(self):
        for condition in ("too-new","both-busy","prior","unprotected","untrusted","one","quota","fresh",
                          "occupied","closed","duplicate","active","ambiguous","fewer-successes"):
            first=self.assigned()
            progress=self.waiting_video()
            pending=[first,dict(step="download",local={})]
            row=progress["batch"]["documents"][-1]
            if condition=="too-new":
                progress["sync"]["page"]=2
            if condition=="both-busy":
                pending.append(dict(step="download",local={}))
            if condition=="prior":
                pending.append(dict(step="verify",error="fault",local=dict(package={})))
            if condition=="unprotected":
                pending.append(dict(step="status",local={}))
            if condition=="fresh":
                row["workid"]="3/video"
            if condition=="occupied":
                pending.append(dict(step="import",stagingOpened=True,local={}))
            if condition=="closed":
                progress["sync"]["closedIds"]={"video":"failed"}
            if condition=="duplicate":
                progress["batch"]["documents"].append(dict(row,id="another",path="MEDIA/FILE.mp4"))
            if condition=="active":
                progress["pipeline"].append(dict(ids=["video"]))
            if condition=="ambiguous":
                pending.append(dict(step="verify",local=dict(package={"import":{"phase":"dispatching"}})))
            if condition=="fewer-successes":
                progress["sync"]["largesuccess"]=1
            with self.subTest(condition=condition),patch.object(DocumentImport,"staging_folder"), \
                    patch("library_sync.ensure_folder") as ensure, \
                    patch.object(self.job,"download_paused",condition=="quota",create=True), \
                    patch.dict(self.job.transfer_limits,download=1 if condition=="one" else 2,
                               trustImport=condition!="untrusted"):
                release(self.job,pending,3,progress=progress)
                ensure.assert_not_called()
                self.assertNotIn("waitingParentReady",first)

    def test_no_second_parent_after_pressure_slow_setup_or_occupied_import(self):
        for condition in ("pressure","slow","active","one","untrusted"):
            first=self.assigned()
            progress=self.upcoming_video()
            pending=[first]
            if condition=="active":
                pending.append(dict(step="status",local=dict(package={"import":{"phase":"submitted"}})))
            def ensure(job,progress,path):
                progress["folders"][path]=dict(id="confirmed")
                if condition=="pressure":
                    job.destination_paused=True
            with self.subTest(condition=condition),patch.object(DocumentImport,"staging_folder"), \
                    patch("library_sync.ensure_folder",side_effect=ensure) as prepare, \
                    patch("staging_allocation.monotonic",side_effect=[50,52 if condition=="slow" else 50]), \
                    patch.object(self.job,"destination_paused",False,create=True), \
                    patch.dict(self.job.transfer_limits,download=1 if condition=="one" else 2,
                               trustImport=condition!="untrusted"):
                release(self.job,pending,2,progress=progress)
                prepare.assert_called_once_with(self.job,progress,"new")
                self.assertNotIn("largeParentReady",first)

    def test_refill_requires_all_active_ranges_to_be_safe_even_without_a_prepared_upload(self):
        progress=self.upcoming()
        data=self.assigned()
        data["step"]="status"
        work=data["local"]["package"]
        work["firstNumber"]=100
        work["import"].update(phase="submitted",importid=str(uuid4()))
        release(self.job,[data],2,progress=progress)
        self.assertTrue(self.job.defer_folders)
        self.job.observed_list_id=162
        with patch("library_sync.ensure_folder") as ensure:
            self.assertFalse(parent.refill(self.job,progress,pending=[data]))
            ensure.assert_not_called()
            self.assertTrue(self.job.defer_folders)
            self.job.observed_list_id=163
            self.job.download_paused=True
            self.assertFalse(resume_parents(self.job,[data]))
            self.job.download_paused=False
            self.assertFalse(resume_parents(self.job,[]))
            self.assertTrue(self.job.defer_folders)
            self.assertFalse(parent.refill(self.job,progress,pending=[data]))
            self.assertFalse(self.job.defer_folders)
            ensure.assert_any_call(self.job,progress,"new")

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
            with self.assertRaisesRegex(ImportFailure,"PackageIdentityMismatch"):
                wave.open(dict(dense,**changes),Mock())
        self.job.destination_drive.assert_not_called()
        self.job.settings.return_value=dict(EnableVersioning=False)
        with self.assertRaisesRegex(ImportFailure,"VersioningDisabled"):
            wave.open(dense,Mock())
        owner=DocumentImport(dense["local"]["package"]["import"],self.job.blobs,self.job.credential)
        with self.assertRaisesRegex(ImportFailure,"MissingStagingFolder"):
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
            with self.assertRaisesRegex(ImportFailure,"StagedIdentityMismatch"):
                validate_folder(key,root,proof,dict(item,**changes))
        for path in (root["webUrl"]+"/other/"+name,"https://other.invalid/Shared Documents/"+name):
            with self.assertRaisesRegex(ImportFailure,"StagedIdentityMismatch"):
                validate_folder(key,root,dict(proof,webUrl=path),dict(item,webUrl=path))
