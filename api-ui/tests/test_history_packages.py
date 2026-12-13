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
from trial_import import Trial,TrialError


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

    def test_no_upgrade_without_unchanged_proof_or_outside_full_history(self):
        for state in (dict(sync="changes"),dict(sync="current"),dict(versionmode="current"),dict(limited="quota")):
            with patch.dict(self.job.state,state):
                self.assertFalse(self.plan())
        self.targets[self.rows[0]["path"]]["id"]="new-occupant"
        self.assertFalse(self.plan())
        self.assertNotIn("pipeline",self.progress)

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
            with self.assertRaises(TrialError):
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
        with patch("job_worker.cleanup"),patch.object(Trial,"saved",return_value={
                "target":{"fileId":"staged"},"folderId":"staging","name":"file 0.docx"}),patch.object(
                Trial,"submit") as submit:
            self.job.process_document(self.rows[0],progress)
            submit.assert_not_called()
        self.assertEqual(progress["outcomes"]["0"]["outcome"],"conflicted")
        self.assertEqual(progress["outcomes"]["0"]["reason"],"DestinationChangedBeforePublish")
        self.job.request.assert_not_called()

    def test_downloaded_history_must_match_all_selected_revisions(self):
        self.rows[2:]=[]
        self.assertTrue(self.plan())
        data=parent.initial(self.job,self.progress,self.progress["pipeline"][0])
        data["step"]="package"
        versions=deepcopy(self.rows[0]["versions"])
        with patch.object(Trial,"prepare_source",return_value=({"revisions":versions},{})),patch.object(
                Package,"submit") as submit:
            versions[1]["utc"]="changed"
            with self.assertRaisesRegex(TrialError,"SourceChangedSincePreview"):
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
        with patch("job_worker.cleanup"),patch.object(Trial,"saved",return_value=intent),patch.object(
                Trial,"submit") as submit:
            self.job.process_document(row,self.progress)
            submit.assert_not_called()
        self.assertEqual(calls,["read-staged-file","park-verified-copy","publish-new-file","recycle-verified-backup"])
        self.assertEqual((outcome["outcome"],outcome["written"]),("updated",9))
        self.assertNotIn("outcome",self.progress["outcomes"]["1"])
        self.assertEqual(self.progress["outcomes"]["1"]["previous"]["id"],"old-1")
