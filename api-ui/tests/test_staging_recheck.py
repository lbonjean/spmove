from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4,uuid5,UUID

import staging_recheck
import library_sync
from document_import import ImportFailure,DocumentImport


class RecheckTests(TestCase):
    def setUp(self):
        uid=str(uuid4())
        state=dict(job=uid,site="https://target.sharepoint.com/sites/test",sourcesite="src",destsite="dst",
                   sourcedrive="a",destdrive="b",versionmode="current",submitter="submitter")
        self.job=Mock(job=uid,state=state)
        self.job.optional_item.return_value=None
        self.job.source.return_value.metadata.return_value=dict(id="file",eTag="tag",file={})
        self.row=dict(id="file",workid="5/file",etag="tag",path="folder/a.jpg",versions=[dict(bytes=3)])
        child=str(uuid5(UUID(uid),self.row["workid"]))
        self.record=dict(outcome="failed",reason="UnstableStagingRead",child=child)
        self.record["import"]=dict(state,parent=uid,job=child,sourceitem="file",sourceetag="tag",package="pkg",
                                   phase="failed",error="UnstableStagingRead")
        file_id=str(uuid5(UUID(child),"a.jpg"))
        self.intent=dict(name="a.jpg",target={"fileId":file_id},driveId="b",siteId="dst",folderId="folder")
        self.inventory=dict(itemId="file",driveId="a",siteId="src",revisions=[dict(bytes=3)])
        self.item=dict(id="item",eTag="target",parentReference={"id":"folder"},
                       sharepointIds={"listItemUniqueId":file_id})
        self.job.request.return_value=self.item
        self.job.revalidate.return_value=True
        self.job.saved.return_value=dict(documents=[self.row],outcomes={"file":self.record})
        cursor=dict(mode="current",page=1,failed=1,conflicted=0,created=0,updated=0,skipped=0,
                    writtenbytes=0,deleted=0,warnings=0,folders=0)
        self.progress=dict(sync=cursor,batch=dict(documents=[]),outcomes={},warnings={})

    def test_alias_readback_keeps_original_guid_and_rejects_another_child(self):
        from staging_names import alias
        self.intent["name"]=alias(str(uuid4()),"a.jpg")
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]):
            self.assertEqual(staging_recheck.inspect(self.job,self.row,self.record),"identity")
        self.job.request.assert_not_called()
        self.intent["name"]=alias(self.record["child"],"a.jpg")
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]):
            self.assertEqual(staging_recheck.inspect(self.job,self.row,self.record),"verified")
        self.assertIn(self.intent["name"],self.job.request.call_args.args[1])
        self.job.optional_item.assert_called_with("folder/a.jpg")

    def test_only_exact_verified_staged_identity_can_be_reconsidered(self):
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]),patch.object(DocumentImport,"submit") as submit:
            staging_recheck.backfill(self.job,self.progress)
            staging_recheck.backfill(self.job,self.progress)
            submit.assert_not_called()
        self.job.saved.assert_called_once()
        self.job.revalidate.assert_called_once()
        self.assertEqual(self.record["import"]["destinationetag"],"target")
        self.assertEqual(self.record["import"]["phase"],"verified")
        self.assertNotIn("outcome",self.record)
        self.assertEqual(self.progress["sync"]["failed"],0)
        save=Mock()
        library_sync.report(save,self.progress)
        self.assertEqual(save.call_args.kwargs["failed"],"1")
        self.assertFalse(staging_recheck.revisit(self.job,self.progress))

    def test_existing_destination_or_replacement_never_moves(self):
        self.record.update(outcome="conflicted",reason="DestinationChangedBeforePublish")
        self.record["import"]["phase"]="verified"
        self.job.optional_item.return_value={"id":"someone-else"}
        staging_recheck.revisit(self.job,self.progress,0)
        self.assertEqual(self.record["stagecheck"],"occupied")
        self.job.request.assert_not_called()
        self.job.revalidate.assert_not_called()
        del self.record["stagecheck"]
        self.record["previous"]={"id":"old"}
        self.assertFalse(staging_recheck.eligible(self.row,self.record))

    def test_changing_etag_or_bad_hash_stays_failed(self):
        self.job.request.side_effect=[self.item,dict(self.item,eTag="new")]
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]*2):
            self.assertEqual(staging_recheck.inspect(self.job,self.row,self.record),"unstable")
            self.job.request.side_effect=None
            self.job.revalidate.return_value=False
            self.assertEqual(staging_recheck.inspect(self.job,self.row,self.record),"different")
        self.assertEqual(self.record["import"]["phase"],"failed")

    def test_no_recheck_during_dispatch_and_throttling_propagates(self):
        self.progress["package"]={"ids":["other"]}
        staging_recheck.backfill(self.job,self.progress)
        self.job.saved.assert_not_called()
        del self.progress["package"]
        self.job.optional_item.side_effect=ImportFailure("HTTP429","120")
        with self.assertRaisesRegex(ImportFailure,"HTTP429"):
            staging_recheck.backfill(self.job,self.progress)
        self.assertNotIn("inspected",self.progress["sync"])

    def test_removed_changed_or_notebook_never_reenters_publication(self):
        self.progress["batch"]["removed"]=["file"]
        self.assertFalse(staging_recheck.revisit(self.job,self.progress,0))
        self.job.optional_item.assert_not_called()
        for suffix in (".ONE",".onetoc2",".onetemp"):
            self.assertFalse(staging_recheck.eligible(dict(self.row,path="notes"+suffix),self.record))
        self.progress["batch"]["removed"]=[]
        self.job.source.return_value.metadata.return_value=dict(id="file",eTag="another",file={})
        self.assertFalse(staging_recheck.revisit(self.job,self.progress,0))
        self.assertEqual(self.record["stagecheck"],"changed")
        self.job.request.assert_not_called()
        self.assertEqual(self.progress["sync"]["failed"],1)

    def test_conflict_remains_counted_until_guarded_publication_completes(self):
        self.record.update(outcome="conflicted",reason="DestinationChangedBeforePublish",publishing=True)
        self.record["import"].update(phase="verified")
        self.progress["sync"].update(conflicted=1,failed=0)
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]):
            self.assertTrue(staging_recheck.revisit(self.job,self.progress,0))
        save=Mock()
        library_sync.report(save,self.progress)
        self.assertEqual(save.call_args.kwargs["conflicted"],"1")
        self.assertEqual(save.call_args.kwargs["failed"],"0")
        self.record.update(outcome="created",written=3)
        library_sync.report(save,self.progress)
        self.assertEqual(save.call_args.kwargs["conflicted"],"0")
        self.assertEqual(save.call_args.kwargs["created"],"1")

    def prepare_idle(self):
        self.job.state["sync"]="current"
        self.progress.update(inline=True,pipeline=[dict(ids=["other"])],folders={"folder":{"id":"dest"}})
        self.progress["batch"]["documents"]=[self.row]
        self.progress["outcomes"]={"file":self.record}

    def test_idle_check_persists_verified_member_before_guarded_publication(self):
        self.prepare_idle()
        def publish(row,progress):
            self.job.checkpoint.assert_called_once_with(self.progress)
            self.assertIs(progress,self.progress)
            self.assertEqual(self.record["import"]["phase"],"verified")
            self.assertEqual(self.record["retrying"],"failed")
            self.record["outcome"]="created"
        self.job.process_document.side_effect=publish
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]),patch.object(DocumentImport,"submit") as submit:
            self.assertEqual(staging_recheck.recover_idle(self.job,self.progress),"file")
            self.assertIsNone(staging_recheck.recover_idle(self.job,self.progress))
            submit.assert_not_called()
        self.job.process_document.assert_called_once()
        self.assertEqual(self.record["outcome"],"created")
        self.assertEqual(self.job.checkpoint.call_count,2)

    def test_idle_mismatch_keeps_normal_retry_and_does_not_repeat(self):
        self.prepare_idle()
        self.job.revalidate.return_value=False
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]*2):
            for _ in range(2):
                staging_recheck.recover_idle(self.job,self.progress)
            self.job.revalidate.assert_called_once()
            self.job.process_document.assert_not_called()
            self.assertEqual(self.record["outcome"],"failed")
            self.assertEqual(self.record["earlycheck"],"different")
            self.job.revalidate.return_value=True
            self.assertTrue(staging_recheck.revisit(self.job,self.progress))

    def test_idle_check_avoids_active_paths_and_publication_attempts(self):
        self.prepare_idle()
        self.progress["batch"]["documents"].append(dict(id="other",path="FOLDER/A.JPG"))
        staging_recheck.recover_idle(self.job,self.progress)
        self.progress["batch"]["documents"].pop()
        self.record["publishing"]=True
        staging_recheck.recover_idle(self.job,self.progress)
        self.job.optional_item.assert_not_called()
        self.job.process_document.assert_not_called()

    def test_closed_package_error_rechecks_members_without_resubmitting(self):
        self.prepare_idle()
        state=self.record["import"]
        state.pop("error")
        self.record["reason"]="ImportErrors"
        self.progress["outcomes"]["peer"]=dict(reason="ImportErrors",**{"import":dict(package="pkg")})
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]),patch.object(DocumentImport,"submit") as submit:
            self.assertEqual(staging_recheck.recover_idle(self.job,self.progress),"file")
            submit.assert_not_called()
        self.job.revalidate.assert_called_once()
        self.job.process_document.assert_called_once()
        self.assertFalse(state["lastInPackage"])
        self.assertEqual(state["phase"],"verified")
        self.assertEqual(self.record["priorreason"],"ImportErrors")

    def test_package_failure_recheck_requires_terminal_error_and_exact_evidence(self):
        self.prepare_idle()
        state=self.record["import"]
        state.pop("error")
        self.record["reason"]="ImportErrors"
        for reason in ("FatalError","PackageImportFailed","MissingImportId"):
            self.assertFalse(staging_recheck.eligible(self.row,dict(self.record,reason=reason)))
        for key in ("previous","publishing"):
            self.assertFalse(staging_recheck.eligible(self.row,dict(self.record,**{key:True})))
        for phase in ("submitted","dispatching","verified"):
            state["phase"]=phase
            self.assertFalse(staging_recheck.eligible(self.row,self.record))
        state["phase"]="failed"
        self.job.revalidate.return_value=False
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]):
            staging_recheck.recover_idle(self.job,self.progress)
        self.job.process_document.assert_not_called()
        self.assertEqual(self.record["outcome"],"failed")
        self.assertEqual(self.record["earlycheck"],"different")

    def test_idle_check_prioritises_a_failed_random_draw(self):
        self.prepare_idle()
        self.record["import"]["sampled"]=True
        self.progress["batch"]["documents"].insert(0,dict(self.row,id="earlier"))
        self.progress["outcomes"]["earlier"]=dict(self.record,**{"import":dict(self.record["import"],sampled=False)})
        with patch.object(DocumentImport,"saved",side_effect=[self.intent,self.inventory]):
            self.assertEqual(staging_recheck.recover_idle(self.job,self.progress),"file")
