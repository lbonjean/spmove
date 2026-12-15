import json
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import UUID, uuid4, uuid5

import library_sync as sync
import replacement
from library_job import LibraryJob
from test_library_copy import Blobs, settings
from trial_import import TrialError
from selection_fixtures import direct_job


class SelectedSyncTests(TestCase):
    def test_selected_destination_protection_preserves_unrelated_and_changed_files(self):
        for destination,expected in ((dict(id="external",eTag="own"),"conflicted"),
                                     (dict(id="mine",eTag="modified"),"conflicted"),
                                     (dict(id="mine",eTag="same"),"skipped")):
            with self.subTest(destination=destination):
                job=direct_job([("doc",True)])
                job.optional_item=Mock(side_effect=lambda path:destination if path.endswith(".md") else {"id":"root","folder":{}})
                row=dict(id="doc",path="Projects/Read  me.md")
                job.baseline_blob(row).upload_blob(json.dumps(dict(sourceetag="tag-doc",destinationid="mine",
                                                                     destinationetag="same")).encode())
                with patch("folder_metadata.schema",return_value={}),patch("library_document.advance") as submit, \
                        patch.object(job,"publish") as publish:
                    job.step(Mock())
                self.assertEqual(job.progress()["sync"][expected],1)
                submit.assert_not_called()
                publish.assert_not_called()

    def test_selected_stream_starts_on_first_page_and_prunes_before_versions(self):
        for mode in ("current","history"):
            with self.subTest(mode=mode):
                job=direct_job([("projects",True),("archive",False),("keep",True)],sync=mode)
                graph=job.source()
                first,second=graph.projects_pages()
                rows=[]
                def process(row,progress):
                    if row["id"]=="doc":
                        self.assertIn(first,graph.reads)
                        self.assertNotIn(second,graph.reads)
                    rows.append(row)
                    progress["outcomes"][row["id"]]=dict(outcome="created",written=3)
                job.process_document=process
                save=Mock()
                with patch("folder_metadata.schema",return_value={}),patch("folder_metadata.snapshot",return_value={}) as snapshot:
                    job.step(save)
                self.assertEqual({r["id"] for r in rows},{"doc","late","keep"})
                self.assertEqual(len(rows),3)
                self.assertEqual([len(r["versions"]) for r in rows],[2 if mode=="history" else 1]*3)
                self.assertCountEqual(graph.versioned,["doc","late","keep"] if mode=="history" else [])
                self.assertNotIn("archive",graph.listed)
                self.assertEqual([c.args[2]["id"] for c in snapshot.call_args_list],["projects"])
                self.assertEqual(save.call_args.args,("completed",))
                summary=save.call_args.kwargs
                self.assertEqual([summary[k] for k in ("created","failed","skipped","checkpoint")],["3","0","0",""])
                self.assertNotIn("graph.microsoft",str(job.progress()))
                self.assertFalse(any("/delta" in url for url in graph.reads))
                with self.assertRaisesRegex(TrialError,"InvalidSelection"):
                    sync.cursor_blob(job)

    def test_selected_cursor_restarts_and_rejects_missing_or_foreign_evidence(self):
        from selection_scope import load
        first=direct_job([("projects",True),("archive",False)])
        graph=first.source()
        graph.projects_pages()
        progress=first.progress()
        progress.update(sync=sync.start(first))
        with patch("selection_pages.CHUNK",1):
            sync.resolve_page(first,progress["sync"],progress)
        link=progress["batch"]["next"]
        cursor=dict(progress["sync"],link=link,page=1)
        second=LibraryJob(first.state,first.blobs,first.credential)
        second.guard=Mock()
        second.source=first.source
        load(second,verify=True)
        saved=second.progress()
        sync.resolve_page(second,cursor,saved)
        self.assertEqual([r["id"] for r in saved["batch"]["documents"]],["late"])
        self.assertIn("end",saved["batch"])
        for change in (dict(link="0"*64),dict(link="https://invalid"),dict(mode="history"),dict(scopedigest="1"*64)):
            with self.assertRaises(TrialError):
                sync.resolve_page(second,dict(cursor,**change),saved)


class SyncTests(TestCase):
    def setUp(self):
        self.blobs = Blobs()
        self.state = dict(job=str(uuid4()), phase="requested", site="https://target.sharepoint.com/sites/test",
            sourcetenant="source", desttenant="target", sourcedrive="src", destdrive="dst", sync="current",
            sourcesite="site", destsite="target", versionmode="current", kind="library")
        self.job = LibraryJob(self.state,self.blobs,Mock())
        self.job.guard = Mock()
        self.job.settings = Mock(return_value=settings())
        self.root = {"id":"root","folder":{},"root":{}}
        self.job.optional_item = Mock(return_value=self.root)
        self.source = Mock()
        self.job.source = Mock(return_value=self.source)
        self.save = Mock()
        self.url = "https://graph.microsoft.com/v1.0/drives/src/root/delta"
        self.row = dict(path="file.docx",id="doc",etag="source-tag",versions=[{"bytes":3,"label":"2.0"},{"bytes":4,"label":"1.0"}])
        self.old = {"id":"old","eTag":"old-tag"}
        self.new = {"id":"new","eTag":"new-tag","sharepointIds":{"listItemUniqueId":"new-guid"}}

    def baseline(self, mode="current"):
        self.job.baseline_blob(self.row,mode).upload_blob(json.dumps(dict(sourceetag="source-tag",
            destinationid="old",destinationetag="old-tag")).encode())

    def test_direct_pass_copies_first_page_before_next_then_delta_only_resume(self):
        copied=[]
        def fetch(url):
            if url == self.url:
                return {"value":[{"id":"doc"},{"id":"doc"}],"@odata.nextLink":self.url+"?page=2"}
            if url.endswith("?page=2"):
                self.assertEqual(copied,["folder/file.docx"])
                return {"value":[{"id":"gone","deleted":{}}],"@odata.deltaLink":self.url+"?token=verified"}
            if "/items/doc?" in url:
                return dict(id="doc",name="file.docx",file={},size=3,eTag="source-tag",parentReference={"id":"dir"})
            if "/items/dir?" in url:
                return dict(id="dir",name="folder",folder={},parentReference={"id":"root"})
            if "/items/root?" in url:
                return self.root
            raise AssertionError(url)
        def process(row,progress):
            copied.append(row["path"])
            progress["outcomes"][row["id"]] = dict(outcome="created",written=3)
        self.source.metadata.side_effect=fetch
        self.job.process_document=process
        self.job.step(self.save)
        self.assertEqual(self.save.call_args.args,("completed",))
        self.assertEqual(self.save.call_args.kwargs["created"],"1")
        self.assertEqual(self.save.call_args.kwargs["deleted"],"1")
        self.assertEqual(self.save.call_args.kwargs["checkpoint"],"saved")
        self.assertNotIn("token",str(self.save.call_args))
        self.job.state["sync"]="changes"
        self.assertEqual(sync.start(self.job)["link"],self.url+"?token=verified")
        self.job.state["sync"]="history"
        self.assertEqual(sync.start(self.job)["link"],self.url)
        self.job.state.update(sync="changes",destdrive="other")
        with self.assertRaisesRegex(TrialError,"FullSyncRequired"):
            sync.start(self.job)

    def test_protect_cursor_on_conflict_expiration_and_foreign_link(self):
        state=sync.start(self.job)
        state["end"]=self.url+"?token=ok"
        self.assertTrue(sync.promote(self.job,state))
        self.assertTrue(sync.promote(self.job,state))
        self.job.state["sync"]="changes"
        cursor=sync.start(self.job)
        for key in ("failed","conflicted"):
            self.assertFalse(sync.promote(self.job,dict(cursor,**{key:1})))
            self.assertEqual(sync.start(self.job)["link"],state["end"])
        self.source.metadata.side_effect=HTTPError(self.url,410,"",{},None)
        with self.assertRaisesRegex(TrialError,"DeltaExpired"):
            sync.read_delta(self.source,"src",cursor)
        for url in ("https://other.invalid",self.url.replace("src","other"),self.url+"/../../delta"):
            with self.assertRaisesRegex(TrialError,"InvalidDeltaLink"):
                sync.checked_link("src",url)
        self.assertEqual(sync.start(self.job)["link"],state["end"])

    def test_paused_preflight_checkpoints_without_entering_serial_copy(self):
        cursor=sync.start(self.job)
        cursor["sizechecks"]={"docx":"changed"}
        self.job.checkpoint(dict(sync=cursor,inline=True,outcomes={},warnings={},
            folders={"":{"id":"root","created":False}},
            batch=dict(folders=[],removed=[],documents=[dict(self.row,workid="0/doc",
                deltaparent="root",versions=[{"bytes":3}])],end="unused")))
        self.job.pipeline_enabled=True
        self.job.process_document=Mock()
        def held(job,progress,rows):
            job.preflight_wait=True
            rows[0]["pendingLength"]=4
            return False
        with patch.object(sync.pipeline_parent,"plan",side_effect=held), \
                patch.object(sync.library_package,"start") as start:
            sync.run(self.job,self.save)
        start.assert_not_called()
        self.job.process_document.assert_not_called()
        saved=self.job.progress()
        self.assertEqual(saved["batch"]["documents"][0]["pendingLength"],4)
        self.assertEqual(saved["outcomes"],{})
        self.assertEqual(self.save.call_args.args,("preparing",))

    def test_closed_ids_remain_closed_on_later_pages_but_deletions_stay_visible(self):
        first=self.url
        def metadata(url):
            if url==first:
                return {"value":[dict(id="a"),dict(id="b")],"@odata.nextLink":first+"?next"}
            if url==first+"?next":
                return {"value":[dict(id="a",name="renamed"),dict(id="b"),dict(id="c")],
                        "@odata.nextLink":first+"?again"}
            if url==first+"?again":
                return {"value":[dict(id="a",deleted={})],"@odata.deltaLink":first+"?done"}
            if "/items/root?" in url:
                return self.root
            key=url.split("/items/")[1].split("?")[0]
            reads.append(key)
            return dict(id=key,name=key+".docx",file={},size=3,eTag=key,parentReference={"id":"root"})
        reads=[]
        copied=[]
        def process(row,progress):
            key=row["id"]
            copied.append(key)
            progress["outcomes"][key]=dict(outcome=dict(a="failed",b="conflicted",c="created")[key])
        self.source.metadata.side_effect=metadata
        self.job.process_document=process
        with patch.object(sync.library_package,"start",return_value=False):
            self.job.step(self.save)
        self.assertCountEqual(reads,["a","b","c"])
        self.assertEqual(copied,["a","b","c"])
        self.assertEqual(self.job.progress()["sync"]["closedIds"],{"a":True,"b":True})
        result=self.save.call_args.kwargs
        self.assertEqual([result[k] for k in ("created","failed","conflicted","deleted","checkpoint")],
                         ["1","1","1","1","retained"])

    def test_existing_history_replacement_requires_exact_verified_destination(self):
        self.baseline()
        self.job.state.update(versionmode="history")
        for old in (dict(self.old,id="other"),dict(self.old,eTag="edited")):
            result={}
            replacement.classify(self.job,self.row,old,result)
            self.assertEqual(result["outcome"],"conflicted")
        result={}
        replacement.classify(self.job,self.row,self.old,result)
        self.assertEqual(result["previous"]["etag"],"old-tag")
        self.baseline("history")
        result={}
        replacement.classify(self.job,self.row,self.old,result)
        self.assertEqual(result["outcome"],"skipped")

    def publish_setup(self):
        self.job.state.update(versionmode="history")
        progress = self.job.progress()
        progress.update(inline=True, folders={"":{"id":"root"}},outcomes={"doc":{"child":"child",
            "previous":{"id":"old","etag":"old-tag"}}})
        child = Mock(state={"destinationetag":"new-tag","lastInPackage":False})
        child.saved.return_value = {"target":{"fileId":"new-guid"},"folderId":"staging","name":"file.docx"}
        self.job.revalidate = Mock(return_value=True)
        self.job.optional_item = Mock(return_value=self.new)
        def request(operation,url,body=None,**kwargs):
            if operation=="read-staged-file":
                return self.new
            if operation=="park-verified-copy":
                self.assertEqual(kwargs["etag"],"old-tag")
                return dict(body,id="old",eTag="backup-tag")
            if operation=="publish-new-file":
                self.assertEqual(kwargs["etag"],"new-tag")
            if operation=="recycle-verified-backup":
                self.job.revalidate.assert_called_once()
                self.assertEqual(kwargs["etag"],"backup-tag")
                self.assertTrue(url.endswith("/items/old"))
        self.job.request=Mock(side_effect=request)
        return progress,child

    def test_conditional_swap_with_post_verification_and_unchanged_repeat(self):
        progress,child=self.publish_setup()
        self.job.publish(self.row,progress,child,self.old)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"updated")
        self.assertEqual(progress["outcomes"]["doc"]["written"],7)
        self.assertEqual([c.args[0] for c in self.job.request.call_args_list],
            ["read-staged-file","park-verified-copy","publish-new-file","recycle-verified-backup"])
        result={}
        replacement.classify(self.job,self.row,self.new,result)
        self.assertEqual(result["outcome"],"skipped")

    def test_edited_destination_or_failed_verification_preserves_old_copy(self):
        progress,child=self.publish_setup()
        self.job.publish(self.row,progress,child,dict(self.old,eTag="edited"))
        self.job.request.assert_not_called()
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"conflicted")
        progress,child=self.publish_setup()
        self.job.revalidate.return_value=False
        self.job.publish(self.row,progress,child,self.old)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"failed")
        self.assertFalse(any(c.kwargs.get("method")=="DELETE" for c in self.job.request.call_args_list))

    def test_retry_after_new_move_does_not_repeat_the_swap(self):
        progress,child=self.publish_setup()
        progress["outcomes"]["doc"]["previous"]["parked"]="backup-tag"
        self.job.publish(self.row,progress,child,self.new)
        self.assertEqual([c.args[0] for c in self.job.request.call_args_list],["recycle-verified-backup"])

    def test_current_incremental_edit_requires_proven_copy_and_does_not_downgrade_history(self):
        self.baseline()
        changed=dict(self.row,etag="new-source")
        outcome={}
        replacement.classify(self.job,changed,self.old,outcome)
        self.assertIn("previous",outcome)
        self.job.state["sourcedrive"]="new-drive"
        self.baseline("history")
        outcome={}
        replacement.classify(self.job,changed,self.old,outcome)
        self.assertEqual(outcome["outcome"],"conflicted")

    def test_interrupted_move_without_acknowledgement_never_discards_backup(self):
        progress,child=self.publish_setup()
        progress["outcomes"]["doc"]["previous"]["moving"]=True
        self.job.publish(self.row,progress,child,None)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"indeterminate")
        self.assertEqual([c.args[0] for c in self.job.request.call_args_list],["read-staged-file"])

    def test_precondition_failure_when_parking_is_a_conflict(self):
        progress,child=self.publish_setup()
        self.job.request.side_effect=[self.new,TrialError("HTTP412")]
        self.job.publish(self.row,progress,child,self.old)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"conflicted")
        self.assertEqual(progress["outcomes"]["doc"]["conflictStage"],"parkHTTP412")
        self.assertEqual(self.job.request.call_count,2)

    def test_failed_publication_restores_an_empty_path_conditionally(self):
        progress,child=self.publish_setup()
        self.job.request.side_effect=[self.new,dict(id="old",eTag="saved",parentReference={"id":"staging"},
            name="previous-child.docx"),TrialError("HTTP412"),{}]
        self.job.optional_item.return_value=None
        self.job.publish(self.row,progress,child,self.old)
        self.assertEqual(self.job.request.call_args.args[0],"restore-verified-copy")
        self.assertEqual(self.job.request.call_args.kwargs["etag"],"saved")
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"conflicted")
        self.assertEqual(progress["outcomes"]["doc"]["conflictStage"],"moveHTTP412")

    def test_delta_preserves_history_mode_and_requires_valid_link(self):
        self.job.state["sync"]="history"
        initial=sync.start(self.job)
        initial["end"]=self.url+"?token=verified"
        sync.promote(self.job,initial)
        self.job.state["sync"]="changes"
        self.assertEqual(sync.start(self.job)["mode"],"history")
        self.source.metadata.return_value={"value":[],"@odata.nextLink":self.url}
        with self.assertRaisesRegex(TrialError,"IncompleteDelta"):
            sync.read_delta(self.source,"src",initial)

    def test_api_checks_operator_origin_grants_and_checkpoint_before_queueing(self):
        import base64
        import os
        from contextlib import contextmanager
        import operator_api
        origin="https://operator.test"
        from overview_fixture import configure, login, OWNER, Store
        from job_control import control_state
        policy = configure(self)
        self.blobs = Store(policy)
        principal = login(self.blobs)
        req=Mock(method="POST",route_params={"action":"sync"},headers={
            "Origin":"https://other.invalid","X-MS-CLIENT-PRINCIPAL":base64.b64encode(json.dumps(principal).encode()).decode()})
        data=dict(source="https://source.sharepoint.com/sites/test",destination=self.state["site"],
                  sourcedrive="src",destdrive="dst",sync="changes")
        req.get_json.return_value=data
        sites=[dict(id="site",webUrl=data["source"]),dict(id="target",webUrl=data["destination"])]
        def libraries(graph,site):
            return [dict(id="src" if site=="site" else "dst",name="Library",webUrl=sites[site=="target"]["webUrl"]+"/library")]
        @contextmanager
        def clients():
            yield self.blobs,Mock()
        with patch.dict(os.environ,SOURCE_TENANT_ID="source",SOURCE_CLIENT_ID="reader",
                        AZURE_CLIENT_ID="writer",SOURCE_CLIENT_SECRET="fixture"), patch("operator_api.clients",clients), \
                patch("operator_api.verified_sites",return_value=(Mock(),Mock(),sites)) as verify, \
                patch("operator_api.grant_plans",return_value=[{"ready":False}]) as grants, \
                patch("operator_api.libraries",side_effect=libraries), patch("operator_api.SourceGraph"), \
                patch.object(LibraryJob,"settings",return_value=settings()),patch("operator_api.establish_grants") as grant:
            self.assertEqual(operator_api.operator_route(req).status_code,403)
            verify.assert_not_called()
            req.headers["Origin"]=origin
            self.assertEqual(operator_api.operator_route(req).status_code,400)
            grants.return_value=[{"ready":True},{"ready":True}]
            self.assertEqual(operator_api.operator_route(req).status_code,409)
            self.assertEqual(list(self.blobs.controls),["spmove-ui"])
            req.get_json.return_value=dict(data,sync="current",token="injected")
            self.assertEqual(operator_api.operator_route(req).status_code,400)
            req.get_json.return_value=dict(data,sync="current")
            response=operator_api.operator_route(req)
            self.assertEqual(response.status_code,202)
            job=json.loads(response.get_body())["job"]
            state=self.blobs.controls["spmove-job-"+job].metadata
            self.assertEqual((control_state(state)["phase"],state["sync"],state["submitter"]),("requested","current",OWNER))
            grant.assert_not_called()

    def test_partial_folder_counts_are_reported_without_private_values(self):
        progress=dict(sync=sync.start(self.job),outcomes={},warnings={},
                      batch=dict(folders=[{},{}],processed=1,documents=[{}]))
        progress["sync"]["folders"]=12
        progress["outcomes"]["doc"]={"outcome":"failed","reason":"private-file-name"}
        sync.report(self.save,progress)
        result=self.save.call_args.kwargs
        self.assertEqual(result["scannedfolders"],"13")
        self.assertEqual(result["pagefolders"],"2")
        self.assertEqual(result["pagedocs"],"1")
        self.assertNotIn("private-file-name",str(result))

    def test_denied_folder_probe_reads_only_root_and_pending_path(self):
        import sync_recovery
        self.job.progress=Mock(return_value=dict(sync=sync.start(self.job),warnings={},folders={"":self.root},
            batch={"folders":[{"path":"private/foo"}],"documents":[]}))
        self.job.optional_item.side_effect=[self.root,TrialError("HTTP403")]
        result=sync_recovery.probe(self.job)
        self.assertEqual(result["pathcheck"],"denied")
        self.assertNotIn("private",str(result))
        self.assertEqual(self.job.optional_item.call_count,2)
        failed=dict(self.state,phase="failed",stage="sync",operation="destination-path",error="HTTP403")
        self.assertTrue(sync_recovery.due(failed))
        self.assertFalse(sync_recovery.due(dict(failed,**result)))

    def test_denied_path_rechecks_parent_and_never_treats_denial_as_absence(self):
        self.job = LibraryJob(self.state,self.blobs,Mock())
        parent={"id":"p","folder":{}}
        child={"id":"child","parentReference":{"id":"p"}}
        self.job.request=Mock(side_effect=[TrialError("HTTP403"),parent,child])
        self.assertEqual(self.job.optional_item("folder/a #"),child)
        self.assertIn("/items/p:/a%20%23?",self.job.request.call_args.args[1])
        self.job.request.side_effect=[TrialError("HTTP403"),parent,TrialError("HTTP403")]
        with self.assertRaisesRegex(TrialError,"HTTP403"):
            self.job.optional_item("folder/a #")
        self.job.request.side_effect=[TrialError("HTTP403"),parent,TrialError("HTTP404")]
        self.assertIsNone(self.job.optional_item("folder/a #"))

    def test_denied_branch_is_recorded_and_blocks_checkpoint_only(self):
        progress=dict(sync=sync.start(self.job),folders={"":self.root},warnings={})
        self.job.prepare_folder=Mock(side_effect=TrialError("HTTP403"))
        sync.ensure_folder(self.job,progress,"denied/sub")
        self.job.prepare_folder.assert_called_once()
        self.assertTrue(progress["folders"]["denied/sub"]["blocked"])
        self.assertFalse(sync.promote(self.job,progress["sync"]))

    def test_difference_report_omits_file_names_and_unknown_fields(self):
        import sync_recovery
        self.job.progress=Mock(return_value=dict(batch={"documents":[self.row]},outcomes={
            "doc":{"import":{"phase":"mismatch","fields":"bytes,sha256,private"}}}))
        self.assertEqual(sync_recovery.differences(self.job.progress()),"bytes=1,docx=1,sha256=1")

    def test_completed_package_isolates_locked_readback_and_preserves_verified_members(self):
        from library_package import Package
        member = Mock(operation="destination-readback")
        member.read_back.side_effect = HTTPError("private",409,"locked",{},None)
        package = Mock(members=[Mock(),member],progress={"package":{"ids":["ok","locked"]},
            "outcomes":{"ok":{"import":{"phase":"verified"}},"locked":{"import":{"phase":"preparing"}}}})
        Package.read_back(package,self.save)
        self.assertEqual(package.progress["outcomes"]["locked"]["import"],dict(phase="failed",error="HTTP409"))
        package.members[0].read_back.assert_not_called()
        self.save.assert_called_once_with("verified")
        package.progress["outcomes"]["locked"]["import"]["phase"]="preparing"
        with self.assertRaises(HTTPError):
            Package.read_back(package,self.save,recovering=True)

    def test_retry_preserves_prior_evidence_and_never_resubmits_pending_package(self):
        import sync_recovery
        child=str(uuid4())
        progress=dict(sync={},batch={"documents":[self.row]},outcomes={
            "doc":{"import":{"job":child,"phase":"mismatch","fields":"sha256"},"outcome":"failed"}},
            package={"ids":["doc"]})
        self.job.report=Mock()
        self.job.checkpoint=Mock()
        with self.assertRaisesRegex(TrialError,"PendingPackage"):
            sync_recovery.retry_mismatches(self.job,progress)
        del progress["package"]
        sync_recovery.retry_mismatches(self.job,progress)
        self.assertNotIn("doc",progress["outcomes"])
        self.assertNotEqual(self.row["workid"],"doc")
        self.assertEqual(self.job.report.call_count,2)
        progress["outcomes"]["doc"]={"import":{"phase":"mismatch","fields":"sha256"}}
        sync_recovery.retry_mismatches(self.job,progress)
        self.job.checkpoint.assert_called_once()

    def test_unstable_staging_never_publishes_or_obscures_other_errors(self):
        from library_package import Package
        member=Mock(operation="destination-readback")
        member.read_back.side_effect=ValueError("Revision size changed or transfer was incomplete")
        state={"phase":"preparing"}
        package=Mock(members=[member],progress={"package":{"ids":["file"]},
            "outcomes":{"file":{"import":state}}})
        Package.read_back(package,self.save)
        self.assertEqual(state,dict(phase="failed",error="UnstableStagingRead"))
        state["phase"]="preparing"
        member.read_back.side_effect=ValueError("unexpected")
        with self.assertRaisesRegex(ValueError,"unexpected"):
            Package.read_back(package,self.save)

    def test_only_undispatched_package_can_split(self):
        import library_package
        self.job.checkpoint=Mock()
        self.job.report=Mock()
        member=dict(self.state,phase="preparing")
        package=dict(ids=["doc"],child=str(uuid4()))
        package["import"]=dict(member,job=package["child"],phase="submitted")
        progress=dict(batch={"documents":[self.row]},package=package,outcomes={"doc":{"import":member}})
        with patch("library_document.advance",side_effect=ValueError("Revision size changed or transfer was incomplete")):
            with self.assertRaises(ValueError):
                library_package.advance(self.job,progress)
            self.job.report.assert_not_called()
            package["import"]["phase"]="preparing"
            self.assertTrue(library_package.advance(self.job,progress))
        self.assertNotIn("package",progress)
        self.assertEqual(progress["outcomes"]["doc"],{})
        self.assertEqual(self.row["workid"],"doc/individual")
        self.job.checkpoint.assert_called_once()

    def test_live_edit_refresh_requires_same_path_identity_and_never_replays_publishing(self):
        import sync_recovery
        self.job.report=Mock()
        self.job.checkpoint=Mock()
        failed=dict(outcome="failed",reason="SourceChangedSincePreview")
        progress=dict(sync=sync.start(self.job),outcomes={"doc":failed})
        self.source.metadata.return_value=dict(id="another",eTag="fresh",file={})
        self.assertFalse(sync_recovery.refresh_changed(self.job,progress,self.row))
        self.job.checkpoint.assert_not_called()
        self.source.metadata.return_value=dict(id="doc",eTag="fresh",file={})
        with patch("library_batches.revisions",return_value=[dict(bytes=3)]) as revisions:
            for flag in ("publishing","previous"):
                failed[flag]=True
                self.assertFalse(sync_recovery.refresh_changed(self.job,progress,self.row))
                del failed[flag]
            revisions.assert_not_called()
            self.assertTrue(sync_recovery.refresh_changed(self.job,progress,self.row))
            self.assertEqual(self.row["etag"],"fresh")
            self.assertTrue(progress["outcomes"]["doc"]["retrying"])
            progress["outcomes"]["doc"]=failed
            self.assertFalse(sync_recovery.refresh_changed(self.job,progress,self.row))
            revisions.assert_called_once()

    def test_sealed_edit_is_carried_once_without_counting_twice(self):
        import sync_recovery
        self.job.checkpoint=Mock()
        self.job.saved=Mock(return_value=dict(documents=[self.row],outcomes={"doc":dict(
            outcome="failed",reason="SourceChangedSincePreview")}))
        cursor=dict(sync.start(self.job),page=2,failed=17,issue="SourceChangedSincePreview,mismatch")
        progress=dict(sync=cursor,batch={"documents":[]},outcomes={},warnings={})
        for i in range(2):
            sync_recovery.recover_first_page_edits(self.job,progress)
        self.job.saved.assert_called_once_with("sync/results/0.json")
        self.job.checkpoint.assert_called_once()
        self.assertEqual(len(progress["batch"]["documents"]),1)
        self.assertEqual(cursor["failed"],16)
        sync.report(self.save,progress)
        self.assertEqual(self.save.call_args.kwargs["failed"],"17")

    def test_large_direct_page_roundtrip_legacy_json_and_conditional_writes(self):
        from azure.core.exceptions import ResourceModifiedError
        progress=self.job.progress()
        progress.update(sync=sync.start(self.job),warnings={str(i):dict(attribute="color",path=str(i))
                                                             for i in range(600)})
        blob=self.blobs.get_blob_client("jobs",self.job.job+"/library-progress.json")
        raw=json.dumps(progress).encode()
        blob.upload_blob(raw)
        self.assertEqual(self.job.progress(),progress)
        other=LibraryJob(self.state,self.blobs,Mock())
        other.progress()
        self.job.checkpoint(progress)
        self.assertLess(len(blob.data),len(raw)//2)
        self.assertEqual(self.job.progress(),progress)
        with self.assertRaises(ResourceModifiedError):
            other.checkpoint(progress)

    def test_folder_fields_are_counted_separately_and_status_is_batched(self):
        progress=dict(sync=sync.start(self.job),folders={"":self.root},outcomes={},
                      batch=dict(folders=[dict(id=str(i),path=str(i)) for i in range(20)],documents=[]),
                      warnings={"other":"StagingFolderNotEmpty"})
        self.job.checkpoint=Mock()
        self.job.optional_item.return_value={"id":"existing","folder":{}}
        with patch("folder_metadata.schema",return_value={}),patch("folder_metadata.snapshot",return_value={}),patch("folder_metadata.apply"):
            self.assertTrue(sync.apply_folders(self.job,progress,float("inf"),self.save))
        self.job.checkpoint.assert_called_once()
        self.save.assert_called_once()
        self.assertEqual(progress["batch"]["processed"],20)
        progress["warnings"]["attr"]=dict(attribute="color",path="private")
        sync.report(self.save,progress)
        self.assertEqual(self.save.call_args.kwargs["fieldwarnings"],"1")
        self.assertEqual(self.save.call_args.kwargs["warnings"],"2")

    def test_history_does_not_infer_destination_label_from_current_source(self):
        self.baseline()
        self.job.state.update(sync="history",versionmode="history")
        row=dict(self.row,versions=[dict(label="1.0",bytes=3)])
        self.job.optional_item.return_value=self.old
        self.job.request=Mock(return_value={"value":[{"id":"0.1"}]})
        result={}
        replacement.classify(self.job,row,self.old,result)
        self.assertEqual(result["previous"],dict(id="old",etag="old-tag"))
        self.job.request.assert_called_once_with("check-single-version",
            "https://graph.microsoft.com/v1.0/drives/dst/items/old/versions")
        self.job.request.return_value={"value":[{"id":"1.0"}]}
        result={}
        replacement.classify(self.job,row,self.old,result)
        self.assertEqual(result["outcome"],"skipped")
        self.job.optional_item.return_value=dict(self.old,eTag="edited")
        result={}
        replacement.classify(self.job,row,self.old,result)
        self.assertEqual(result["outcome"],"conflicted")
        self.job.optional_item.return_value=self.old
        for response in ({"value":[]},{"value":[{"id":"1.0"},{"id":"0.1"}]},
                         {"value":[{"id":"1.0"}],"@odata.nextLink":"more"}):
            self.job.request.return_value=response
            result={}
            replacement.classify(self.job,row,self.old,result)
            self.assertEqual(result["outcome"],"conflicted")
            self.assertNotIn("previous",result)

    def test_verified_destination_label_avoids_extra_read_only_for_exact_match(self):
        progress,child=self.publish_setup()
        self.job.state.update(versionmode="current")
        del progress["outcomes"]["doc"]["previous"]
        child.verified_label="0.2"
        row=dict(self.row,versions=[dict(bytes=3)])
        self.job.publish(row,progress,child,None)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"created")
        self.job.request.reset_mock()
        self.job.state.update(sync="history",versionmode="history")
        for label in ("0.2","1.0"):
            result={}
            replacement.classify(self.job,dict(row,versions=[dict(label=label,bytes=3)]),self.new,result)
            if label=="0.2":
                self.assertEqual(result["outcome"],"skipped")
            else:
                self.assertEqual(result["previous"]["id"],self.new["id"])
        self.job.request.assert_not_called()

    def test_final_readback_records_native_label_only_after_verified_current_copy(self):
        child=Mock()
        child.saved.side_effect=lambda name: {"inventory.json":{"revisions":[dict(label="1.0",authorId="src",
            utc="2026-01-01T00:00:00Z",sha256="hash",bytes=3)]},
            "resolutions.json":{"1.0":{"destinationAuthorId":"dest"}}}[name]
        observed=dict(label="0.1",authorId="dest",utc="2026-01-01T00:00:00Z",sha256="hash",bytes=3)
        with patch("library_job.inventory",return_value={"revisions":[observed]}):
            self.assertTrue(self.job.revalidate(child,self.new))
            self.assertEqual(child.verified_label,"0.1")
            observed["sha256"]="different"
            other=Mock(saved=child.saved)
            self.assertFalse(self.job.revalidate(other,self.new))
            self.assertNotIn("verified_label",vars(other))

    def proof_setup(self):
        progress,child=self.publish_setup()
        self.job.state.update(sync="current",versionmode="current")
        del progress["outcomes"]["doc"]["previous"]
        self.new.update(cTag="content",size=3)
        revision=dict(label="1.0",authorId="author",utc="2026-01-01T00:00:00+00:00",sha256="a"*64,bytes=3)
        child.state.update(package="pkg",phase="verified",
                           contentproof=dict(id="new",etag="new-tag",ctag="content",revision=revision))
        version=dict(id="1.0",lastModifiedBy={"user":{"id":"author"}},size=3,
                     lastModifiedDateTime="2026-01-01T00:00:00Z")
        request=self.job.request.side_effect
        self.job.request.side_effect=lambda op,*args,**kw: (dict(value=[version]) if op=="published-revisions"
                                                            else request(op,*args,**kw))
        return progress,child,version

    def test_confirmed_move_can_reuse_full_content_hash_with_stable_identity_and_version(self):
        progress,child,_=self.proof_setup()
        self.job.publish(self.row,progress,child,None)
        self.job.revalidate.assert_not_called()
        self.assertEqual(progress["outcomes"]["doc"]["contentverified"],"staged-sha256-and-ctag")
        self.assertEqual(child.verified_label,"1.0")
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"created")

    def test_publication_listing_saves_one_get_but_never_skips_conditional_write(self):
        progress,child,_=self.proof_setup()
        child.state.update(destdrive="dst")
        guid=str(uuid4())
        child.saved.return_value.update(driveId="dst",target=dict(fileId=guid))
        self.new.update(sharepointIds=dict(listItemUniqueId=guid))
        item=dict(self.new,name="file.docx",file={},parentReference=dict(id="staging",driveId="dst"))
        self.job.publication_index={"file.docx":item}
        self.job.request.side_effect=TrialError("HTTP412")
        self.job.publish(dict(self.row,versions=[dict(bytes=3)]),progress,child,None)
        self.job.request.assert_called_once()
        call=self.job.request.call_args
        self.assertEqual(call.args[0],"publish-new-file")
        self.assertEqual(call.kwargs["etag"],"new-tag")
        self.assertIn("conflictBehavior=fail",call.args[1])
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"conflicted")

    def test_move_response_never_replaces_final_path_read(self):
        for final_change in ({}, {"id":"foreign"}, {"sharepointIds":{"listItemUniqueId":"other"}}):
            progress,child,_=self.proof_setup()
            moved=dict(self.new,name="file.docx",parentReference=dict(id="root",driveId="dst"),file={})
            response=moved.copy()
            del response["sharepointIds"]
            request=self.job.request.side_effect
            self.job.request.side_effect=lambda op,*args,**kw: (response if op=="publish-new-file"
                                                                else request(op,*args,**kw))
            self.job.optional_item.return_value=dict(moved,**final_change)
            self.job.publish(self.row,progress,child,None)
            self.job.optional_item.assert_called_once_with("file.docx")
            result=progress["outcomes"]["doc"]
            self.assertTrue(result["moveobserved"])
            self.assertEqual(result["outcome"],"failed" if final_change else "created")

    def test_move_response_requires_complete_verified_identity(self):
        from library_job import confirmed_move
        staged=dict(self.new,cTag="content",size=3)
        moved=dict(staged,name="file.docx",parentReference=dict(id="root",driveId="dst"),file={})
        args=(staged,"dst","root","file.docx","new-guid")
        self.assertTrue(confirmed_move(moved,*args))
        for field in moved.keys()-{"sharepointIds"}:
            incomplete=moved.copy()
            del incomplete[field]
            self.assertFalse(confirmed_move(incomplete,*args))
        for change in (dict(id="other"),dict(name="changed"),dict(size=4),dict(remoteItem={"id":"x"}),
                       dict(parentReference=dict(id="other",driveId="dst")),
                       dict(parentReference=dict(id="root",driveId="other")),
                       dict(sharepointIds=dict(listItemUniqueId="other"))):
            self.assertFalse(confirmed_move(dict(moved,**change),*args))

    def test_only_unsampled_metadata_can_use_a_stable_graph_hash_across_a_move(self):
        progress,child,_=self.proof_setup()
        staged=dict(self.new,file={"hashes":{"quickXorHash":"A"*27+"="}})
        final=dict(staged,cTag="advanced")
        self.assertFalse(self.job.unchanged_content(child,staged,final))
        child.state.update(assurance="metadata")
        self.assertTrue(self.job.unchanged_content(child,staged,final))
        for change in (dict(file={}),dict(file={"hashes":{"quickXorHash":"!"*28}}),
                       dict(file={"hashes":{"quickXorHash":"B"*26+"A="}}),
                       dict(cTag=None),dict(size=4),dict(id="other")):
            self.assertFalse(self.job.unchanged_content(child,staged,dict(final,**change)))
        self.assertFalse(self.job.unchanged_content(child,dict(staged,eTag="changed"),final))

    def test_metadata_only_publication_requires_matching_marker_on_second_read(self):
        for changed in (False,True):
            progress,child,_=self.proof_setup()
            child.state.update(assurance="metadata")
            child.job="child"
            self.new.update(file={"hashes":{"quickXorHash":"A"*27+"="}})
            final=dict(self.new,cTag="advanced",eTag="final")
            self.job.optional_item.side_effect=[final,dict(final,file={}) if changed else final]
            self.job.publish(self.row,progress,child,None)
            self.job.revalidate.assert_not_called()
            result=progress["outcomes"]["doc"]
            self.assertEqual(result["outcome"],"failed" if changed else "created")
            if not changed:
                self.assertEqual(result["contentverified"],"metadata")

    def test_changed_marker_metadata_or_history_requires_full_readback(self):
        progress,child,version=self.proof_setup()
        for change in (dict(cTag="different"),dict(cTag=None),dict(size=4),dict(id="other")):
            self.assertFalse(self.job.unchanged_content(child,self.new,dict(self.new,**change)))
        for page in ({"value":[version],"@odata.nextLink":"next"},{"value":[version,version]},
                     {"value":[dict(version,lastModifiedBy={"user":{"id":"other"}})]},
                     {"value":[dict(version,lastModifiedDateTime="2025-01-01T00:00:00Z")]}):
            self.job.request.side_effect=None
            self.job.request.return_value=page
            self.assertFalse(self.job.unchanged_content(child,self.new,self.new))
        self.job.state["sync"]="history"
        self.assertFalse(self.job.unchanged_content(child,self.new,self.new))

    def test_uncertain_move_cannot_reuse_content_evidence(self):
        progress,child,_=self.proof_setup()
        self.job.publish(self.row,progress,child,self.new)
        self.job.revalidate.assert_called_once()
        self.assertNotIn("contentverified",progress["outcomes"]["doc"])

    def test_metadata_only_publication_cannot_authorize_unchecked_replacement(self):
        progress,child,_=self.proof_setup()
        child.job=str(uuid4())
        guid=str(uuid5(UUID(child.job),"file.docx"))
        self.new["sharepointIds"]["listItemUniqueId"]=guid
        child.saved.return_value["target"]["fileId"]=guid
        child.state.update(assurance="metadata")
        del child.state["contentproof"]["revision"]["sha256"]
        self.job.publish(self.row,progress,child,None)
        self.assertEqual(progress["outcomes"]["doc"]["contentverified"],"metadata")
        self.job.revalidate.assert_not_called()
        self.job.state.update(sync="history",versionmode="history")
        self.job.revalidate.return_value=False
        outcome={}
        replacement.classify(self.job,self.row,self.new,outcome)
        self.job.revalidate.assert_called_once()
        self.assertEqual(outcome["outcome"],"conflicted")
        self.assertNotIn("previous",outcome)

    def test_history_rechecks_metadata_child_identity_content_and_label_before_skip_or_upgrade(self):
        child_id=uuid4()
        guid=str(uuid5(child_id,"file.docx"))
        item=dict(self.old,sharepointIds={"listItemUniqueId":guid})
        self.job.state.update(sync="history",versionmode="history")
        self.job.optional_item.return_value=item
        proof=dict(sourceetag="source-tag",destinationid="old",destinationetag="old-tag",
                   metadataChild=str(child_id),destinationlabel="1.0")
        def verify(child,existing):
            child.verified_label="1.0"
            return True
        self.job.revalidate=Mock(side_effect=verify)
        def classify(row,baseline=proof,existing=item):
            self.job.baseline_blob(row,"current").upload_blob(json.dumps(baseline).encode(),overwrite=True)
            result={}
            replacement.classify(self.job,row,existing,result)
            return result
        for invalid in ("",None,"bad",str(uuid4())):
            self.assertEqual(classify(self.row,dict(proof,metadataChild=invalid))["outcome"],"conflicted")
        self.assertEqual(classify(self.row,existing=self.old)["outcome"],"conflicted")
        self.job.revalidate.assert_not_called()
        self.assertEqual(classify(self.row)["previous"]["id"],"old")
        single=dict(self.row,versions=[dict(label="1.0",bytes=3)])
        self.assertEqual(classify(single)["outcome"],"skipped")
        self.assertEqual(classify(single,dict(proof,destinationlabel="2.0"))["outcome"],"conflicted")
        for changed in (dict(item,eTag="edited"),dict(item,id="moved"),self.old):
            self.job.optional_item.return_value=changed
            self.assertEqual(classify(self.row)["outcome"],"conflicted")

    def test_metadata_refresh_after_move_rechecks_version_and_stability(self):
        progress,child,_=self.proof_setup()
        refreshed=dict(self.new,eTag="refreshed")
        self.job.optional_item.side_effect=[self.new,refreshed,refreshed]
        self.job.publish(self.row,progress,child,None)
        self.job.revalidate.assert_not_called()
        self.assertEqual(sum(call.args[0]=="published-revisions" for call in self.job.request.call_args_list),2)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"created")

    def test_refresh_with_changed_content_requires_full_readback(self):
        progress,child,_=self.proof_setup()
        refreshed=dict(self.new,eTag="refreshed",cTag="changed")
        self.job.optional_item.side_effect=[self.new,refreshed,refreshed]
        self.job.revalidate.return_value=False
        self.job.publish(self.row,progress,child,None)
        self.job.revalidate.assert_called_once()
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"failed")

    def test_second_refresh_or_changed_sharepoint_identity_cannot_supply_baseline(self):
        for change in (dict(eTag="again"),dict(sharepointIds={"listItemUniqueId":"other"})):
            progress,child,_=self.proof_setup()
            refreshed=dict(self.new,eTag="refreshed")
            self.job.optional_item.side_effect=[self.new,refreshed,dict(refreshed,**change)]
            self.job.publish(self.row,progress,child,None)
            self.assertEqual(progress["outcomes"]["doc"]["outcome"],"failed")

    def test_full_hash_after_changed_ctag_uses_existing_path_reads_and_validates_every_byte(self):
        import hashlib
        import io
        progress,child,_=self.proof_setup()
        del self.job.revalidate
        self.job.guard.verify_credential=self.job.credential
        self.new["file"]={}
        final=dict(self.new,cTag="changed")
        self.job.optional_item.return_value=final
        expected=dict(label="1.0",authorId="source",utc="2026-01-01T00:00:00Z",
                      bytes=3,sha256=hashlib.sha256(b"abc").hexdigest())
        evidence={"intent.json":child.saved.return_value,"inventory.json":{"revisions":[expected]},
                  "resolutions.json":{"1.0":{"destinationAuthorId":"dest"}}}
        child.saved.side_effect=lambda name:evidence[name]
        version=dict(id="1.0",size=3,lastModifiedBy={"user":{"id":"dest"}},lastModifiedDateTime=expected["utc"])
        with patch("source_inventory.SourceGraph.collection",side_effect=[[{"id":"dst"}],[version],[version]]) as pages, \
             patch("source_inventory.SourceGraph.open",side_effect=[io.BytesIO(b"abc"),io.BytesIO(b"abd")]) as bodies, \
             patch("source_inventory.SourceGraph.metadata") as details:
            self.job.publish(self.row,progress,child,None)
            self.assertEqual(progress["outcomes"]["doc"]["outcome"],"created")
            self.assertEqual(self.job.optional_item.call_count,2)
            self.assertNotIn("contentverified",progress["outcomes"]["doc"])
            self.assertFalse(self.job.revalidate(child,final,publication=True))
            self.assertEqual(pages.call_count,3)
            self.assertEqual(bodies.call_count,2)
            details.assert_not_called()
            self.job.guard.verify_credential=Mock()
            with patch("library_job.inventory",return_value={"revisions":[]}) as full:
                self.assertFalse(self.job.revalidate(child,final,publication=True))
                full.assert_called_once()


class DirectDeltaTests(TestCase):
    def setUp(self):
        self.link="https://graph.microsoft.com/v1.0/drives/src/root/delta"
        self.item=dict(id="file",name="a.docx",eTag="tag",size=3,file={},
                       parentReference=dict(id="dir",driveId="src"))
        self.item["@microsoft.graph.downloadUrl"]="private-fixture"
        self.cursor=dict(mode="current",page=1,link=self.link)
        self.job=Mock(state=dict(sync="current",sourcedrive="src"))
        self.source=self.job.source.return_value

    def page(self,events):
        return {"value":events,"@odata.deltaLink":self.link+"?end"}

    def test_complete_row_avoids_item_get_but_checks_live_folder_and_excludes_sensitive_fields(self):
        self.source.metadata.side_effect=[self.page([self.item]),dict(id="dir",folder={"childCount":123},root={})]
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertEqual(self.source.metadata.call_count,2)
        row,=progress["batch"]["documents"]
        self.assertEqual(row["deltaparent"],"dir")
        self.assertEqual(row["parentcount"],123)
        self.assertEqual(row["path"],"a.docx")
        self.assertNotIn("private-fixture",json.dumps(progress))
        from library_job import matches_delta_file
        self.assertTrue(matches_delta_file(row,self.item,"src"))
        for change in (dict(name="b.docx"),dict(id="new"),dict(size=2),dict(remoteItem={"id":"other"}),
                       dict(parentReference=dict(id="dir",driveId="other")),
                       dict(parentReference=dict(id="new",driveId="src"))):
            self.assertFalse(matches_delta_file(row,dict(self.item,**change),"src"))

    def test_current_page_reuses_a_fresh_folder_but_never_a_delta_path_or_previous_page(self):
        events=[dict(id="base"),dict(id="dir",name="old",folder={"childCount":4}),self.item]
        def metadata(url):
            if url==self.link:
                return self.page(events)
            if "/items/base?" in url:
                return dict(id="base",folder={},root={})
            self.assertIn("/items/dir?",url)
            return dict(id="dir",name=name,eTag="v",folder={"childCount":93},
                        parentReference=dict(id="base",driveId="src"))
        self.source.metadata.side_effect=metadata
        for name in ("Live","Renamed"):
            self.source.metadata.reset_mock()
            progress={}
            sync.resolve_page(self.job,self.cursor,progress)
            row,=progress["batch"]["documents"]
            self.assertEqual(row["path"],name+"/a.docx")
            self.assertEqual(row["parentcount"],93)
            self.assertEqual(self.source.metadata.call_count,3)
            self.assertNotIn("private-fixture",json.dumps(progress))

    def test_foreign_folder_is_never_reused_as_a_parent(self):
        self.source.metadata.side_effect=[self.page([dict(id="dir"),self.item]),
            dict(id="dir",name="wrong",folder={},parentReference=dict(id="base",driveId="elsewhere"))]
        with self.assertRaisesRegex(sync.TrialError,"UnexpectedSourceIdentity"):
            sync.resolve_page(self.job,self.cursor,{})
        self.job.checkpoint.assert_not_called()

    def test_ordinary_page_finishes_and_lookahead_can_finish_from_cached_metadata(self):
        from copy_pressure import Pressure
        self.source.pressure=Pressure()
        self.source.pressure.source_yield_until=float("inf")
        self.source.metadata.side_effect=[self.page([self.item]),dict(id="dir",folder={},root={})]
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertEqual(progress["batch"]["documents"][0]["id"],"file")
        self.job.lookahead=True
        self.source.pressure.source_yield_until=0
        events=[dict(self.item,id=str(i),name=f"{i}.txt") for i in range(8)]
        def metadata(url):
            if url==self.link:
                return self.page(events)
            self.source.pressure.source_yield_until=float("inf")
            return dict(id="dir",folder={},root={})
        self.source.metadata.side_effect=metadata
        self.source.metadata.reset_mock()
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertEqual(len(progress["batch"]["documents"]),8)
        self.assertEqual(self.source.metadata.call_count,2)

    def test_last_event_supersedes_complete_record_and_incomplete_rows_use_live_fetch(self):
        for final in (dict(id="file"),dict(id="file",deleted={}),dict(self.item,remoteItem={"id":"other"}),
                      dict(self.item,parentReference={"id":"dir"}),dict(self.item,size=True)):
            files={}
            self.source.metadata.return_value=self.page([self.item,final])
            events,_,_=sync.read_delta(self.source,"src",self.cursor,files=files)
            self.assertEqual(files,{})
            self.assertEqual(events["file"],"deleted" in final)

    def test_change_pass_still_uses_current_item_even_for_complete_event(self):
        self.job.state["sync"]="changes"
        self.source.metadata.side_effect=[self.page([self.item]),dict(self.item,name="new.docx"),
                                          dict(id="dir",folder={},root={})]
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        row,=progress["batch"]["documents"]
        self.assertEqual(row["path"],"new.docx")
        self.assertNotIn("deltaparent",row)

    def history_folder(self,count,listing,changed=None):
        self.job.state["sync"]="history"
        self.cursor["mode"]="history"
        files=[dict(self.item,id=str(i),name=f"{i}.docx") for i in range(count)]
        observed=[]
        versions=[]
        def metadata(url):
            if url==self.link:
                return self.page(files)
            if "/items/dir/children?" in url:
                observed.append(len(versions))
                return listing(files,len(observed))
            if "/items/dir?" in url:
                return dict(id="dir",folder={"childCount":count},root={})
            key=url.split("/items/")[1].split("?")[0].split("/")[0]
            if url.endswith("/versions"):
                versions.append(key)
                return dict(value=[dict(id=f"{i}.0",size=3,lastModifiedBy={"user":{"id":key}},
                                        lastModifiedDateTime="2026-01-01T12:00:00Z") for i in (2,1)])
            if url.endswith("?$select=eTag"):
                return dict(eTag="changed" if changed==key else "tag")
            return files[int(key)]
        self.source.metadata.side_effect=metadata
        return observed

    def test_dense_history_brackets_every_version_list_with_two_complete_folder_reads(self):
        observed=self.history_folder(200,lambda files,n:dict(value=list(reversed(files))))
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertEqual(observed,[0,200])
        self.assertEqual(self.source.metadata.call_count,204)
        rows=progress["batch"]["documents"]
        self.assertEqual([r["id"] for r in rows],[str(i) for i in range(200)])
        self.assertTrue(all([v["label"] for v in r["versions"]]==["2.0","1.0"] for r in rows))
        self.assertNotIn("private-fixture",json.dumps(progress))
        self.assertTrue(all("deltaparent" not in row for row in rows))
        self.assertTrue(all(row["historyparent"]=="dir" and row["parentcount"]==200 for row in rows))
        self.job.checkpoint.assert_called_once()

    def history_with_parent(self,count,*,changed=None):
        observed=self.history_folder(200,lambda files,n:dict(value=files),changed)
        regular=self.source.metadata.side_effect
        def metadata(url):
            if "/items/dir?" in url:
                if isinstance(count,Exception):
                    raise count
                return dict(id="dir",folder={"childCount":count},root={})
            return regular(url)
        self.source.metadata.side_effect=metadata
        return observed

    def test_large_history_parent_skips_only_the_unfinishable_listing(self):
        observed=self.history_with_parent(28592)
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertFalse(observed)
        self.assertEqual(self.source.metadata.call_count,602)
        rows=progress["batch"]["documents"]
        self.assertEqual([r["id"] for r in rows],[str(n) for n in range(200)])
        self.assertTrue(all([v["label"] for v in r["versions"]]==["2.0","1.0"] for r in rows))
        self.assertTrue(all("historyparent" not in row for row in rows))
        self.assertNotIn("private-fixture",json.dumps(progress))

    def test_history_count_never_confirms_or_hides_a_change(self):
        observed=self.history_with_parent(7993,changed="65")
        with self.assertRaisesRegex(ValueError,"SourceChanged"):
            sync.resolve_page(self.job,self.cursor,{})
        self.assertFalse(observed)
        self.job.checkpoint.assert_not_called()

    def test_history_count_boundary_and_unusable_counts_still_require_both_listings(self):
        for count in (7992,True,None,"28592"):
            with self.subTest(count=count):
                self.source.metadata.reset_mock()
                observed=self.history_with_parent(count)
                sync.resolve_page(self.job,self.cursor,{})
                self.assertEqual(observed,[0,200])
                self.assertEqual(self.source.metadata.call_count,204)

    def test_history_parent_rate_limit_stops_before_a_listing_or_checkpoint(self):
        observed=self.history_with_parent(HTTPError(self.link,429,"wait",{},None))
        with self.assertRaises(HTTPError):
            sync.resolve_page(self.job,self.cursor,{})
        self.assertFalse(observed)
        self.assertEqual(self.source.metadata.call_count,2)
        self.job.checkpoint.assert_not_called()

    def test_stale_history_parent_does_not_override_the_live_file_location(self):
        observed=self.history_with_parent(HTTPError(self.link,404,"gone",{},None))
        regular=self.source.metadata.side_effect
        def moved(url):
            if "/items/dir/children?" in url:
                raise HTTPError(self.link,404,"gone",{},None)
            if "/items/new?" in url:
                return dict(id="new",folder={},root={})
            result=regular(url)
            if "file" in result:
                return dict(result,name="fresh-"+result["name"],parentReference=dict(id="new",driveId="src"))
            return result
        self.source.metadata.side_effect=moved
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertFalse(observed)
        self.assertEqual(progress["batch"]["documents"][0]["path"],"fresh-0.docx")
        self.job.checkpoint.assert_called_once()

    def test_incomplete_or_foreign_history_observations_require_individual_reads(self):
        def listing(files,n):
            if n==1:
                return dict(value=[dict(files[0],parentReference={"id":"dir","driveId":"other"}),*files[1:]])
            return dict(value=files[:-1])
        observed=self.history_folder(20,listing)
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        self.assertEqual(observed,[0,20])
        self.assertEqual(self.source.metadata.call_count,27)
        self.assertEqual(len(progress["batch"]["documents"]),20)
        self.job.checkpoint.assert_called_once()

    def test_ambiguous_second_listing_never_hides_a_source_change_or_throttle(self):
        def listing(files,n):
            if n==1:
                return dict(value=files)
            return {"value":files,"@odata.nextLink":"https://other.invalid/private"}
        self.history_folder(18,listing,changed="3")
        with self.assertRaisesRegex(ValueError,"SourceChanged"):
            sync.resolve_page(self.job,self.cursor,{})
        self.assertTrue(all("other.invalid" not in c.args[0] for c in self.source.metadata.call_args_list))
        def limited(files,n):
            raise HTTPError(self.link,429,"wait",{},None)
        self.source.metadata.reset_mock()
        self.history_folder(20,limited)
        with self.assertRaises(HTTPError):
            sync.resolve_page(self.job,self.cursor,{})
        self.assertEqual(self.source.metadata.call_count,2)
        self.job.checkpoint.assert_not_called()

    def test_history_parallel_reads_keep_order_and_validate_each_revision_page(self):
        from threading import Barrier
        barrier=Barrier(4,timeout=4)
        self.job.state["sync"]="history"
        self.cursor["mode"]="history"
        ids=list("dbac")
        def fetch(url):
            if url==self.link:
                return self.page([dict(id=i) for i in ids])
            key=url.split("/items/")[1].split("?")[0].split("/")[0]
            if key=="dir":
                return dict(id=key,folder={},root={})
            if "/versions" in url:
                first="?" not in url
                if first:
                    barrier.wait()
                version=dict(id="2.0" if first else "1.1",size=3,lastModifiedBy={"user":{"id":key}},
                             lastModifiedDateTime="2026-01-01T12:00:00Z")
                return {"value":[version],**({"@odata.nextLink":url+"?page=2"} if first else {})}
            if url.endswith("?$select=eTag"):
                return dict(eTag=key)
            return dict(self.item,id=key,eTag=key,name=key+".docx")
        self.source.metadata.side_effect=fetch
        progress={}
        sync.resolve_page(self.job,self.cursor,progress)
        rows=progress["batch"]["documents"]
        self.assertEqual([r["id"] for r in rows],ids)
        for row in rows:
            self.assertEqual([(v["label"],v["authorId"]) for v in row["versions"]],
                             [("2.0",row["id"]),("1.1",row["id"])])
        self.job.checkpoint.assert_called_once()

    def test_history_does_not_checkpoint_truncated_versions_or_changed_source(self):
        self.cursor["mode"]="history"
        self.job.state["sync"]="history"
        version=dict(id="1.0",size=3,lastModifiedBy={"user":{"id":"a"}},
                     lastModifiedDateTime="2026-01-01T12:00:00Z")
        for extra in ({"@odata.nextLink":None},{}):
            self.source.metadata.side_effect=[self.page([self.item]),self.item,dict(id="dir",folder={},root={}),
                                              dict(value=[version],**extra),dict(eTag="changed")]
            progress={}
            with self.assertRaisesRegex(ValueError,"IncompleteEnumeration|SourceChanged"):
                sync.resolve_page(self.job,self.cursor,progress)
            self.assertNotIn("batch",progress)
            self.job.checkpoint.assert_not_called()

    def test_history_stop_during_refill_does_not_checkpoint_or_start_another_version_list(self):
        from threading import Event
        from job_control import Stopping
        stopped=Event()
        observed=self.history_folder(32,lambda files,n:dict(value=files))
        normal=self.source.metadata.side_effect
        reads=[]
        def metadata(url):
            if url.endswith("/versions"):
                reads.append(True)
                stopped.set()
            return normal(url)
        def check(job,**kwargs):
            if stopped.is_set():
                raise Stopping
        self.source.metadata.side_effect=metadata
        progress={}
        with patch("library_sync.job_gate.check",side_effect=check),self.assertRaises(Stopping):
            sync.resolve_page(self.job,self.cursor,progress)
        self.assertNotIn("batch",progress)
        self.assertEqual(observed,[0])
        self.assertTrue(1<=len(reads)<=4)
        self.job.checkpoint.assert_not_called()

    def test_history_late_page_error_does_not_commit_earlier_versions(self):
        observed=self.history_folder(32,lambda files,n:dict(value=files))
        normal=self.source.metadata.side_effect
        def metadata(url):
            if url.endswith("/items/11/versions"):
                return {"value":[]}
            return normal(url)
        self.source.metadata.side_effect=metadata
        progress={}
        with self.assertRaisesRegex(ValueError,"NoRevisionsReturned"):
            sync.resolve_page(self.job,self.cursor,progress)
        self.assertNotIn("batch",progress)
        self.assertEqual(observed,[0])
        self.job.checkpoint.assert_not_called()
