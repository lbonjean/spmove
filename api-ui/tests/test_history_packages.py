import json
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import uuid4

import history_packages as history
import library_sync as sync
import pipeline_parent as parent
import pipeline_steps as steps
import pipeline_store as store
from library_job import LibraryJob
from library_package import Package
from test_library_copy import Blobs,settings
from document_import import DocumentImport,ImportFailure


class HistoryPackagesTests(TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",phase="preparing",
                   kind="library",sourcetenant="source",desttenant="target",sourcesite="srcsite",
                   destsite="dstsite",sourcedrive="src",destdrive="dst",submitter="test",
                   sync="history",versionmode="history")
        self.job=LibraryJob(state,Blobs(),Mock())
        self.job.guard=Mock()
        self.job.pipeline_enabled=True
        self.job.transfer_limits=dict(download=2,upload=2,trustImport=True)
        self.job.settings=Mock(return_value=settings())
        self.job.optional_item=Mock(side_effect=lambda path: self.targets[path])
        self.job.source=Mock()
        self.job.source.return_value.metadata.return_value={"eTag":"src-tag"}
        self.rows=[]
        self.targets={}
        for i in range(34):
            versions=[dict(label=str(n)+".0",bytes=3,authorId="author",utc="time") for n in (3,2,1)]
            row=dict(id=str(i),path=f"file {i}.docx",workid="0/"+str(i),etag="src-tag",versions=versions)
            self.rows.append(row)
            target={"id":f"old-{i}","eTag":"original"}
            self.targets[row["path"]]=target
            proof=dict(sourceetag="src-tag",destinationid=target["id"],destinationetag="original")
            self.job.baseline_blob(row,"current").upload_blob(json.dumps(proof).encode())
        self.progress=dict(inline=True,sync=sync.start(self.job),outcomes={},warnings={},
                           folders={"":{"id":"root"}},batch=dict(folders=[],removed=[],documents=self.rows))
        self.job.request=Mock()

    def plan(self):
        return history.plan(self.job,self.progress,self.rows,settings())

    def stage(self):
        self.rows[3:]=[]
        self.assertTrue(self.plan())
        group=self.progress["pipeline"][0]
        self.assertEqual(len(group["ids"]),3)
        self.job.transfer_limits["trustImport"]=False
        data=parent.initial(self.job,self.progress,group)
        data["step"]="verify"
        local=data["local"]
        self.assertNotIn("upgrades",local["package"])
        self.assertFalse(any("previous" in o for o in local["outcomes"].values()))
        state=dict(local["outcomes"]["0"]["import"],phase="verified",job=data["key"],
                   importid=str(uuid4()),cleaned="yes")
        local["package"]["import"]=state
        for outcome in local["outcomes"].values():
            child=outcome["import"]
            self.assertTrue(child["trustImport"])
            child.update(phase="verified",destinationetag="staged-tag")
        with patch.object(steps,"publish") as publish:
            self.assertEqual(steps.advance(self.job,data,Mock()),("staged",0))
            publish.assert_not_called()
        data["step"]="staged"
        return data

    def test_two_bounded_groups_respect_closures_conflicts_and_library_limits(self):
        self.progress["outcomes"]["3"]=dict(outcome="failed",reason="PreviouslyClosed")
        self.targets[self.rows[2]["path"]]["eTag"]="edited"
        self.rows[4]["versions"][0]["bytes"]=101_000_000
        self.assertTrue(self.plan())
        groups=self.job.progress()["pipeline"]
        self.assertEqual([len(g["ids"]) for g in groups],[16,15])
        keys={key for g in groups for key in g["ids"]}
        self.assertEqual(keys,{str(n) for n in range(34)}-{"2","3","4"})
        self.job.request.assert_not_called()
        self.assertFalse(parent.refill(self.job,self.progress))

    def test_history_keeps_notebook_proof_and_revisions_in_an_independent_package(self):
        row=self.rows[0]
        old=row["path"]
        row["path"]="first.ONE"
        self.targets[row["path"]]=self.targets.pop(old)
        proof=dict(sourceetag="src-tag",destinationid="old-0",destinationetag="original")
        self.job.baseline_blob(row,"current").upload_blob(json.dumps(proof).encode(),overwrite=True)
        self.assertTrue(self.plan())
        first,second=self.progress["pipeline"]
        self.assertEqual(first["ids"],["0"])
        self.assertEqual(first["upgrades"],{"0":dict(id="old-0",etag="original")})
        self.assertEqual(second["ids"],[str(i) for i in range(1,17)])
        data=parent.initial(self.job,self.progress,first)
        self.assertEqual(data["local"]["batch"]["documents"],[row])
        self.assertTrue(data["local"]["package"]["historyStaging"])

    def test_no_upgrade_without_unchanged_proof_or_outside_full_history(self):
        for state in (dict(sync="changes"),dict(sync="current"),dict(versionmode="current"),dict(limited="quota")):
            with patch.dict(self.job.state,state):
                self.assertFalse(self.plan())
        self.targets[self.rows[0]["path"]]["id"]="new-occupant"
        self.assertFalse(self.plan())
        self.assertNotIn("pipeline",self.progress)

    def singles(self):
        for row in self.rows:
            row["versions"]=row["versions"][:1]
            blob=self.job.baseline_blob(row,"current")
            proof=json.loads(blob.download_blob().readall())
            proof["destinationlabel"]="3.0"
            blob.upload_blob(json.dumps(proof).encode(),overwrite=True)
        self.job.source.return_value.metadata.side_effect=lambda url: dict(
            id=url.split("/items/")[1].split("?")[0],eTag="src-tag")

    def test_skip_matching_singletons_and_queue_only_required_history(self):
        self.singles()
        self.rows[5]["versions"].append(dict(label="2.0",bytes=3,authorId="author",utc="time"))
        self.rows[9]["versions"][0]["label"]="4.0"
        self.assertTrue(self.plan())
        progress=self.job.progress()
        self.assertEqual(progress["pipeline"][0]["ids"],["5","9"])
        self.assertEqual(len(progress["outcomes"]),32)
        self.assertTrue(all(o["outcome"]=="skipped" for o in progress["outcomes"].values()))
        self.assertEqual(self.job.optional_item.call_count,34)
        self.assertEqual(self.job.source.return_value.metadata.call_count,32)
        self.job.request.assert_not_called()

    def test_matching_history_run_checks_each_path_once_and_never_opens_import(self):
        self.singles()
        self.progress["batch"]["end"]="end"
        self.job.checkpoint(self.progress)
        with patch.object(sync,"claim_destination"),patch.object(sync,"promote"),patch.object(
                sync,"apply_folders",return_value=True),patch.object(parent,"plan") as new,patch.object(
                sync.library_package,"start") as start,patch.object(DocumentImport,"submit") as submit:
            sync.run(self.job,Mock())
            new.assert_not_called()
            start.assert_not_called()
            submit.assert_not_called()
        self.assertEqual(self.job.optional_item.call_count,34)
        self.assertEqual(self.job.progress()["sync"]["skipped"],34)

    def test_skip_reuses_live_source_reader_and_rejects_changed_etag(self):
        self.singles()
        source=self.job.source.return_value
        reads=Mock()
        source.pressure=Mock(source_reads=reads)
        reads.metadata.side_effect=[dict(id="0",eTag="src-tag"),dict(id="1",eTag="changed")]
        self.assertFalse(self.plan())
        self.assertEqual(list(self.progress["outcomes"]),["0"])
        self.assertEqual(self.progress["outcomes"]["0"]["outcome"],"skipped")
        self.assertEqual(reads.metadata.call_count,2)
        reads.metadata.assert_called_with(source,"https://graph.microsoft.com/v1.0/drives/src/items/1?$select=id,eTag")
        source.metadata.assert_not_called()

    def test_folder_deadline_continues_history_only_without_a_package(self):
        for active in (False,True):
            with self.subTest(active=active):
                if active:
                    self.progress["package"]=dict(child="busy")
                self.job.checkpoint(self.progress)
                self.job.continue_ready=False
                with patch.object(sync,"claim_destination"),patch.object(
                        sync,"apply_folders",return_value=False),patch.object(parent,"adopt"):
                    sync.run(self.job,Mock())
                self.assertEqual(self.job.continue_ready,not active)

    def test_source_change_after_snapshot_prevents_history_skip(self):
        self.singles()
        self.job.source.return_value.metadata.side_effect=None
        for result in (dict(id="0",eTag="changed"),dict(id="other",eTag="src-tag"),{}):
            self.job.source.return_value.metadata.return_value=result
            self.assertFalse(self.plan())
            self.assertFalse(self.progress["outcomes"])
        from urllib.error import HTTPError
        self.job.source.return_value.metadata.side_effect=HTTPError("url",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            self.plan()
        self.assertFalse(self.progress["outcomes"])

    def test_identity_change_and_missing_staging_evidence_block_handoff(self):
        data=self.stage()
        for change in ("changed-path","unconfirmed","missing-proof","partial","wrong-child","changed-mode"):
            bad=deepcopy(data)
            local=bad["local"]
            state=local["package"]["import"]
            if change=="changed-path":
                local["batch"]["documents"][0]["path"]="other.txt"
            if change=="unconfirmed":
                del state["importid"]
            if change=="missing-proof":
                del local["outcomes"]["0"]["import"]["destinationetag"]
            if change=="partial":
                state["partial"]=True
            if change=="wrong-child":
                local["outcomes"]["2"]["child"]=str(uuid4())
            if change=="changed-mode":
                local["outcomes"]["1"]["import"]["trustImport"]=False
            with self.assertRaises(ImportFailure):
                history.merge(self.job,self.progress,bad)
            self.assertFalse(self.progress["outcomes"])

    def test_parent_rechecks_each_target_and_keeps_intervening_edit(self):
        data=self.stage()
        data["local"]["outcomes"]["2"]["import"]["phase"]="mismatch"
        store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(data))
        save=Mock()
        with patch.object(store,"send"):
            self.assertFalse(parent.reconcile(self.job,self.progress,save))
        self.assertEqual(save.call_args.kwargs["updated"],"0")
        progress=self.job.progress()
        self.assertEqual(progress["outcomes"]["2"]["outcome"],"failed")
        self.assertEqual(progress["outcomes"]["0"]["previous"],dict(id="old-0",etag="original"))
        self.targets[self.rows[0]["path"]]["eTag"]="edited"
        with patch("job_worker.cleanup"),patch.object(DocumentImport,"saved",return_value={
                "target":{"fileId":"staged"},"folderId":"staging","name":"file 0.docx"}),patch.object(
                DocumentImport,"submit") as submit:
            self.job.process_document(self.rows[0],progress)
            submit.assert_not_called()
        self.assertEqual(progress["outcomes"]["0"]["outcome"],"conflicted")
        self.assertEqual(progress["outcomes"]["0"]["reason"],"DestinationChangedBeforePublish")
        self.assertEqual(progress["outcomes"]["0"]["conflictStage"],"previousETag")
        self.job.request.assert_not_called()

    def test_downloaded_history_must_match_all_selected_revisions(self):
        self.rows[2:]=[]
        self.assertTrue(self.plan())
        data=parent.initial(self.job,self.progress,self.progress["pipeline"][0])
        data["step"]="package"
        versions=deepcopy(self.rows[0]["versions"])
        with patch.object(DocumentImport,"prepare_source",return_value=({"revisions":versions},{})),patch.object(
                Package,"submit") as submit:
            versions[1]["utc"]="changed"
            with self.assertRaisesRegex(ImportFailure,"SourceChangedSincePreview"):
                steps.advance(self.job,data,Mock())
            versions[1]["utc"]="time"
            self.assertEqual(steps.advance(self.job,data,Mock()),("prepared",0))
            submit.assert_not_called()

    def test_confirmed_group_publishes_once_per_file_with_distinct_conditions(self):
        data=self.stage()
        history.merge(self.job,self.progress,data)
        row=self.rows[0]
        outcome=self.progress["outcomes"]["0"]
        intent=dict(target=dict(fileId="new-guid"),folderId="stage",name=row["path"])
        staged=dict(id="new",eTag="staged-tag",sharepointIds=dict(listItemUniqueId="new-guid"))
        final=dict(staged,eTag="final-tag")
        self.job.optional_item=Mock(side_effect=[self.targets[row["path"]],final,final])
        self.job.revalidate=Mock(return_value=True)
        calls=[]
        def request(operation,url,body=None,**kwargs):
            calls.append(operation)
            if operation=="read-staged-file":
                return staged
            if operation=="park-verified-copy":
                self.job.revalidate.assert_called_once()
                self.assertEqual(kwargs["etag"],"original")
                return dict(body,id="old-0",eTag="backup")
            if operation=="publish-new-file":
                self.assertIn("conflictBehavior=fail",url)
                self.assertEqual(kwargs["etag"],"staged-tag")
                return final
            self.assertEqual(operation,"recycle-verified-backup")
            self.assertEqual(self.job.revalidate.call_count,2)
            self.assertEqual(kwargs["etag"],"backup")
        self.job.request=Mock(side_effect=request)
        with patch("job_worker.cleanup"),patch.object(DocumentImport,"saved",return_value=intent),patch.object(
                DocumentImport,"submit") as submit:
            self.job.process_document(row,self.progress)
            submit.assert_not_called()
        self.assertEqual(calls,["read-staged-file","park-verified-copy","publish-new-file","recycle-verified-backup"])
        self.assertEqual((outcome["outcome"],outcome["written"]),("updated",9))
        self.assertNotIn("outcome",self.progress["outcomes"]["1"])
        self.assertEqual(self.progress["outcomes"]["1"]["previous"]["id"],"old-1")
