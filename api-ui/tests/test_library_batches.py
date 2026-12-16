import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import library_batches
import library_document
from control_fixture import enroll
from job_control import control_state
from test_library_copy import Blobs, Graph, LibraryJob, settings
from document_import import DocumentImport, ImportFailure


class BatchTests(unittest.TestCase):
    def test_resumed_inline_package_cannot_exceed_or_replace_the_reviewed_selection(self):
        from selection_fixtures import selected_job
        from document_import import ImportFailure
        import library_package
        job = selected_job([("projects",True),("archive",False),("keep",True)])
        job.step(Mock())
        rows = job.saved("library-inventory.json")["documents"]
        progress = job.progress()
        progress.update(inline=True,outcomes={})
        library_package.initialize(job,progress,rows)
        job.checkpoint(progress)
        with patch("library_document.advance",return_value=dict(phase="submitted")) as stage:
            for invalid in (rows[1:],[dict(rows[0],etag="other"),*rows[1:]]):
                with self.assertRaisesRegex(ImportFailure,"InvalidSelection"):
                    library_package.advance(job,job.progress(),reviewed=invalid)
            stage.assert_not_called()
            self.assertFalse(library_package.advance(job,job.progress(),reviewed=rows))
            stage.assert_called_once()

    def test_paged_scope_digest_freezes_the_exact_rows_and_version_order(self):
        from selection_fixtures import selected_job
        from selection_scope import inventory
        job = selected_job([("projects",True),("archive",False),("keep",True),("empty",True)],limit="2")
        save = Mock()
        with patch.object(library_batches,"SIZE",1):
            job.step(save)
        frozen = job.saved("library-inventory.json")
        job.state.update(save.call_args.kwargs,phase="requested")
        inventory(job,frozen)
        self.assertEqual(frozen["documents"],2)
        self.assertEqual(frozen["folders"],2)
        first = library_batches.inventory_rows(job,frozen,"documents",0)
        self.assertEqual(first[0]["id"],"keep")
        self.assertEqual(first[0]["ancestors"],["root","projects","archive"])
        self.assertEqual([v["label"] for v in first[0]["versions"]],["2.0","1.0"])
        self.assertEqual(len(library_batches.selected_rows(first,"current")[0]["versions"]),1)
        self.assertEqual(library_batches.inventory_rows(job,frozen,"documents",1)[0]["id"],"doc")
        self.assertEqual(library_batches.inventory_rows(job,frozen,"folders",1)[0]["shell"],True)
        self.assertEqual(set(job.source().versioned),{"keep","doc"})
        first[0]["versions"].reverse()
        import json
        job.blobs.get_blob_client("jobs",job.job+"/inventory/documents/0.json").data = json.dumps(dict(rows=first)).encode()
        with self.assertRaisesRegex(ImportFailure,"InvalidSelection"):
            library_batches.inventory_rows(job,frozen,"documents",0)

    def setUp(self):
        self.blobs = Blobs()
        self.state = dict(job=str(uuid4()), phase="preparing", site="https://target.sharepoint.com/sites/test",
            sourcetenant="source", desttenant="target", sourcedrive="src", destdrive="dst",
            sourcesite="site", destsite="target", versionmode="history")
        self.job = LibraryJob(self.state, self.blobs, Mock())
        self.job.source = Mock(return_value=Graph())
        self.job.settings = Mock(return_value=settings())
        self.job.optional_item = Mock(side_effect=lambda path: {"id":"root", "folder":{}} if not path else None)
        self.save = Mock()

    def test_preview_refresh_requires_same_path_identity_and_stable_second_read(self):
        source = Mock()
        row = dict(id="doc", etag="old", path="Folder/A #.txt")
        for identity in ("other", "doc"):
            source.metadata.return_value = dict(id=identity, eTag="new", file={})
            with patch("library_batches.revisions", side_effect=ValueError("SourceChanged")) as read:
                with self.assertRaisesRegex(ValueError, "SourceChanged"):
                    library_batches.preview_versions(source, "src", row, "history")
                self.assertEqual(read.call_count, 1 if identity == "other" else 2)
                self.assertEqual(row["etag"], "old")
        with patch("library_batches.revisions", side_effect=[ValueError("SourceChanged"), ["fresh"]]):
            self.assertEqual(library_batches.preview_versions(source, "src", row, "history"), ["fresh"])
        self.assertIn("/root:/Folder/A%20%23.txt?", source.metadata.call_args.args[0])
        self.assertEqual(row["etag"], "new")

    def test_interrupted_dispatch_recovers_without_second_post(self):
        job = self.job
        progress = job.progress()
        outcome = progress.setdefault("outcomes", {}).setdefault("doc", {})
        initial = dict(self.state,job=str(uuid4()),phase="requested")
        def dispatch(save):
            save("dispatching")
            raise TimeoutError
        def verify(save, recovering):
            self.assertTrue(recovering)
            save("verified", destinationetag="verified")
        with patch.object(DocumentImport, "submit",side_effect=dispatch) as submit, patch.object(
                DocumentImport,"read_back",side_effect=verify), patch("job_worker.cleanup") as cleanup:
            library_document.advance(job,progress,outcome,initial)
            resumed = job.progress()
            state = library_document.advance(job,resumed,resumed["outcomes"]["doc"],initial)
            self.assertEqual(state["phase"], "verified")
            submit.assert_called_once()
            cleanup.assert_called_once()
            self.assertFalse(self.blobs.controls)

    def test_unresolved_dispatch_never_restarts(self):
        progress = self.job.progress()
        outcome = progress.setdefault("outcomes", {}).setdefault("doc", {})
        initial = dict(self.state,phase="dispatching",checks=9)
        with patch.object(DocumentImport,"read_back",side_effect=ImportFailure("HTTP404")), patch.object(DocumentImport,"submit") as submit:
            state = library_document.advance(self.job,progress,outcome,initial)
            self.assertEqual(state["phase"], "indeterminate")
            submit.assert_not_called()

    def test_copy_resumes_across_pages_and_preserves_existing_files(self):
        job = self.job
        job.report("library-inventory.json",dict(documents=3,folders=2,pageSize=1,minor=False,major=1,warnings=4))
        for i,path in enumerate(["A","A/B"]):
            job.report(f"inventory/folders/{i}.json", {"rows":[dict(id=str(i),path=path,etag="source-etag")]})
        for i,path in enumerate(["A/B/a","A/b","c"]):
            job.report(f"inventory/documents/{i}.json", {"rows":[dict(id=str(i),path=path,etag="source-etag")]})
        job.optional_item.side_effect = lambda path: ({"id":path or "root","folder":{}} if path in ("","A","A/B")
                                                    else {"id":"file", "eTag":"unknown"})
        original = library_batches.archive
        def crash(job,progress,kind,offset):
            original(job,progress,kind,offset)
            if kind == "documents":
                raise TimeoutError
        with patch("folder_metadata.schema",return_value={}), patch.object(DocumentImport,"submit") as submit:
            with patch("library_batches.archive",side_effect=crash), self.assertRaises(TimeoutError):
                job.copy(self.save)
            self.assertEqual(job.progress()["copy"]["documents"],1)
            job.copy(self.save)
            submit.assert_not_called()
        self.assertEqual(self.save.call_args.args,("completed",))
        self.assertEqual(self.save.call_args.kwargs["conflicted"],"3")
        self.assertEqual(self.save.call_args.kwargs["warnings"],"4")
        self.assertEqual(job.progress()["outcomes"],{})
        self.assertEqual(job.saved("results/documents/2.json")["outcomes"]["2"]["outcome"],"conflicted")
        self.assertEqual(sum(call.args==("A/B/a",) for call in job.optional_item.call_args_list),1)

    def test_small_group_excludes_same_names_heavy_histories_and_existing_targets(self):
        import library_package
        rows = [dict(id=str(i),path=f"{i}.txt",etag="source-etag",versions=[{"bytes":1}]) for i in range(20)]
        self.assertEqual(len(library_package.candidates(rows)),16)
        self.assertEqual(library_package.candidates([rows[0],dict(rows[1],path="A/0.TXT")]),rows[:1])
        self.assertEqual(library_package.candidates([dict(rows[0],versions=[{"bytes":100000001}])]),[])
        self.assertEqual(library_package.candidates([dict(rows[0],versions=[{"bytes":1}]*101)]),[])
        progress = dict(outcomes={}, folders={"":{"id":"root"}})
        self.job.optional_item.side_effect = lambda path: {"id":"existing"} if path == "1.txt" else None
        self.assertFalse(library_package.start(self.job,progress,rows))
        self.assertFalse(progress["outcomes"])

    def test_package_lost_ack_recovers_members_before_any_publish_and_does_not_repeat_submit(self):
        import library_package
        rows = [dict(id=str(i),path=f"{i}.txt",etag="source-etag",versions=[{"bytes":1}]) for i in range(2)]
        progress = self.job.progress()
        progress.update(outcomes={},folders={"":{"id":"root"}})
        self.assertTrue(library_package.start(self.job,progress,rows))
        def submit(save):
            save("dispatching")
            raise TimeoutError
        def readback(importer,save,recovering):
            self.assertTrue(recovering)
            if importer.state["sourceitem"] == "1" and calls[0] == 0:
                calls[0] += 1
                raise ImportFailure("HTTP404")
            save("verified",destinationetag="etag")
        calls = [0]
        with patch.object(DocumentImport,"submit",side_effect=submit) as post, patch.object(
                DocumentImport,"read_back",autospec=True,side_effect=readback) as verify, patch("job_worker.cleanup"):
            self.assertFalse(library_package.advance(self.job,progress))
            self.assertFalse(library_package.advance(self.job,self.job.progress()))
            self.assertTrue(library_package.advance(self.job,self.job.progress()))
            self.assertEqual(verify.call_count,3)
            post.assert_called_once()
        progress = self.job.progress()
        self.assertNotIn("package",progress)
        self.assertEqual([x["import"]["lastInPackage"] for x in progress["outcomes"].values()],[False,True])
        self.assertTrue(all(x["import"]["phase"]=="verified" for x in progress["outcomes"].values()))

    def test_one_encrypted_dispatch_for_two_distinct_verified_intents(self):
        import base64
        import os
        from xml.etree import ElementTree as ET
        import library_package
        from test_library_copy import Blob
        rows = [dict(id=str(i),path=f"{i}.txt",etag="source-etag",versions=[{"bytes":1}]) for i in range(2)]
        progress = self.job.progress()
        progress.update(outcomes={},folders={"":{"id":"root"}})
        self.job.state.update(submitter=str(uuid4()),upn="user@example.test")
        self.assertTrue(library_package.start(self.job,progress,rows))
        package_id = progress["package"]["child"]
        progress["sync"] = {"timing": {}}
        site = self.state["site"]
        replies = {"graph-site":dict(id="target",webUrl=site),
            "destination-libraries":{"value":[{"id":"dst"}]},
            "graph-library":dict(id="dst",webUrl=site+"/docs"),"graph-list":dict(id=str(uuid4())),
            "sharepoint-web":dict(Id=str(uuid4()),UIVersion=15),"library-settings":settings(),
            "resolve-submitter":dict(LoginName="i:0#.f|membership|user@example.test",UserId={"NameId":"1234567890abcdef"}),
            "provision-import-containers":dict(EncryptionKey=base64.b64encode(bytes(32)),DataContainerUri="data",
                                                MetadataContainerUri="xml"),
            "create-staging-folder":dict(id="folder",webUrl=site+"/docs/spmove-"+package_id),
            "resolve-staging-folder":{"sharepointIds":{"listItemUniqueId":str(uuid4())}},
            "destination-item-number":{"value":[{"Id":4}]},"library-root":{"UniqueId":str(uuid4())},
            "create-migration-job":{"value":str(uuid4())}}
        def request(operation,*args,**kwargs):
            if operation=="create-migration-job":
                kwargs["dispatch"]("dispatching")
                self.assertEqual(progress["package"]["import"]["phase"],"dispatching")
            return replies[operation]
        def stage(child,source,source_rows,content,key,drive,package_id,prefix):
            child.timing.update(restage=5,privatesnapshot=7,privateinitial=11,azuretransfer=19)
            return {"1.0":dict(name=prefix+"r.dat",snapshot="snapshot",sha256="a"*64,bytes=1)}
        revision = dict(label="1.0",authorId="author",utc="2026-01-01T00:00:00Z",sha256="a"*64,bytes=1)
        with patch.dict(os.environ,SOURCE_TENANT_ID=str(uuid4()),SOURCE_CLIENT_ID="client",SOURCE_CLIENT_SECRET="fake"), \
                patch("document_import.SourceGraph",return_value=Graph()),patch("document_import.inventory",return_value={"revisions":[revision]}), \
                patch("document_import.package_container"),patch("document_import.upload_encrypted"), \
                patch.object(Blob,"create_snapshot",create=True),patch.object(DocumentImport,"stage_content",autospec=True,side_effect=stage), \
                patch.object(DocumentImport,"request",side_effect=request) as calls,patch.object(DocumentImport,"verify",side_effect=ImportFailure("HTTP503")):
            with self.assertRaisesRegex(ImportFailure, "HTTP503"):
                library_package.advance(self.job,progress)
        for metric, total in dict(restage=10,privatesnapshot=14,privateinitial=22,azuretransfer=38).items():
            self.assertEqual(progress["sync"]["timing"][metric], total)
        self.assertEqual(sum(call.args[0]=="create-migration-job" for call in calls.call_args_list),1)
        self.assertEqual(sum(call.args[0]=="resolve-submitter" for call in calls.call_args_list),1)
        manifest = ET.fromstring(self.blobs.blobs[("manifest",package_id+"/Manifest.xml")].data)
        files = manifest.findall("./{*}SPObject/{*}File")
        self.assertEqual([f.get("ListItemIntId") for f in files],["5","6"])
        self.assertEqual(len({f.get("FileValue") for f in files}),2)
        for i,entry in enumerate(files):
            child = DocumentImport(progress["outcomes"][str(i)]["import"],self.blobs,Mock())
            self.assertEqual(child.saved("intent.json")["target"]["fileId"],entry.get("Id"))
        self.assertEqual(self.job.progress()["package"]["import"]["phase"],"submitted")

    def test_target_throttle_during_copy_honours_retry_after(self):
        from contextlib import contextmanager
        from datetime import datetime, timezone, timedelta
        from job_worker import run_job
        self.state["kind"] = "library"
        enroll(self,self.blobs,self.state)
        self.blobs.create_container("spmove-job-"+self.state["job"],metadata=self.state)
        @contextmanager
        def clients():
            yield self.blobs, self.job.credential
        before = datetime.now(timezone.utc)
        with patch("job_worker.clients",clients),patch.object(LibraryJob,"copy",side_effect=ImportFailure("HTTP429","240")) as copy:
            run_job(self.state["job"])
            run_job(self.state["job"])
            copy.assert_called_once()
        state = self.blobs.get_container_client("spmove-job-"+self.state["job"]).metadata
        self.assertEqual(control_state(state)["phase"], "preparing")
        self.assertGreaterEqual(datetime.fromisoformat(state["retryafter"]),before+timedelta(seconds=240))

    def test_read_only_item_hint_is_optional(self):
        from operator_api import library_counts
        from site_access import AccessError
        source = Mock()
        listing = {"id":str(uuid4())}
        site = {"webUrl":"https://example.sharepoint.com/sites/test"}
        for responses, expected in (([{"ItemCount":"42"}],{"itemhint":"42"}),
                                    ([AccessError("source","library-count","HTTP403")],{}),
                                    ([AccessError("source","library-count","HTTP429")],{}),
                                    ([{"ItemCount":True}],{})):
            source.request.side_effect = [listing,*responses]
            self.assertEqual(library_counts(source,site,"drive"),expected)
        self.assertTrue(all(len(c.args)==2 for c in source.request.call_args_list))

    def test_resume_legacy_page_totals_and_narrow_without_modifying_evidence(self):
        self.job.report("inventory/documents/0.json", {"rows":[{"versions":[{"bytes":4},{"bytes":12}]}]})
        progress={"inventory":dict(documents=1,folders=0,bytes=16,major=2,minor=False,warnings=0,versions=2),"warnings":{}}
        library_batches.preview(self.job,Graph(),dict(documents=1,folders=0,pageSize=1,available=1),progress,self.save)
        self.assertEqual(self.save.call_args.kwargs["currentbytes"],"4")
        self.assertEqual(self.save.call_args.kwargs["selectedbytes"],"16")
        frozen=self.job.saved("inventory/documents/0.json")["rows"]
        self.assertEqual(library_batches.selected_rows(frozen,"current")[0]["versions"],[{"bytes":4}])
        self.assertEqual(len(frozen[0]["versions"]),2)

    def test_partial_throttled_page_does_not_repeat_successful_reads(self):
        from concurrent.futures import ThreadPoolExecutor
        from urllib.error import HTTPError
        job = self.job
        job.report("selection/documents/0.json", [dict(id=str(n),path=str(n),etag="source-etag") for n in range(4)])
        def read(source,drive,row,mode):
            if row["id"]=="3":
                raise HTTPError("url",429,"throttle",{},None)
            return [{"bytes":1}]
        with ThreadPoolExecutor(max_workers=4) as pool:
            args=(job,Graph(),dict(documents=4,pageSize=4),"documents",0,None,pool)
            with patch("library_batches.preview_versions",side_effect=read), self.assertRaises(HTTPError):
                library_batches.read_page(*args,job.progress())
            progress=job.progress()
            self.assertEqual(len(progress["partial"]["rows"]),3)
            with patch("library_batches.preview_versions",return_value=[{"bytes":2}]) as retry:
                page=library_batches.read_page(*args,progress)
            retry.assert_called_once()
            self.assertNotIn("partial",progress)
            self.assertEqual([r["versions"][0]["bytes"] for r in page["rows"]],[1,1,1,2])

    def test_dense_page_validates_64_versions_with_one_post_read_listing(self):
        from concurrent.futures import ThreadPoolExecutor
        source = Graph(64)
        rows = [dict(id="i"+str(i),path=f"{i:02}.md",etag="source-etag") for i in range(64)]
        self.job.report("selection/documents/0.json",rows)
        with ThreadPoolExecutor(max_workers=4) as pool:
            result = library_batches.read_page(self.job,source,dict(documents=64,pageSize=64),
                "documents",0,None,pool,self.job.progress())
        self.assertEqual(len(result["rows"]),64)
        self.assertEqual(len(source.urls),65)
        self.assertIn("/root/children?",source.urls[-1])
        self.assertTrue(all("/versions" in url for url in source.urls[:-1]))

    def test_partial_group_with_retry_still_requires_each_etag(self):
        from concurrent.futures import ThreadPoolExecutor
        from urllib.error import HTTPError
        source = Graph(7)
        meta = source.metadata
        def throttle(url):
            if "/children" in url:
                raise HTTPError(url,429,"",{},None)
            return meta(url)
        rows = [dict(id="i"+str(i),path=f"{i:02}.md",etag="source-etag") for i in range(8)]
        self.job.report("selection/documents/0.json",rows)
        with ThreadPoolExecutor(max_workers=4) as pool:
            args = (self.job,source,dict(documents=8,pageSize=8),"documents",0,None,pool)
            with patch.object(source,"metadata",side_effect=throttle), self.assertRaises(HTTPError):
                library_batches.read_page(*args,self.job.progress())
            source.urls.clear()
            progress = self.job.progress()
            progress["partial"]["rows"]["i0"]["etag"]="old"
            with patch("library_batches.refreshed_versions",return_value=[{"bytes":42}]) as changed:
                result = library_batches.read_page(*args,progress)
            changed.assert_called_once()
            self.assertEqual(result["rows"][0]["versions"],[{"bytes":42}])
            self.assertEqual(len(source.urls),2)
            self.assertTrue(source.urls[-1].endswith("/items/i7?$select=eTag"))

    def test_group_rejects_renames_and_uses_encoded_folder(self):
        source=Mock()
        source.metadata.return_value={"value":[dict(id="file",name="renamed",file={},eTag="same")]}
        with self.assertRaisesRegex(ValueError,"SourceChanged"):
            library_batches.verify_group(source,"drive","A #/B",[dict(id="file",path="A #/B/a",etag="same")],"history",Mock())
        self.assertIn("/root:/A%20%23/B:/children?",source.metadata.call_args.args[0])

    def test_large_folder_uses_fresh_pages_at_previous_position_and_recovers_expired_link(self):
        from urllib.error import HTTPError
        group = [dict(id="doc",path="folder/doc",etag="tag")]
        progress = {}
        graph = Mock()
        next_page = library_batches.GRAPH + "/drives/drive/items/folder/children?cursor=2"
        match = {"value":[dict(name="doc",id="doc",file={},eTag="tag")]}
        graph.metadata.side_effect = [{"value":[],"@odata.nextLink":next_page}, match, match,
                                      HTTPError(next_page,410,"",{},None),match]
        for _ in range(3):
            self.assertEqual(library_batches.verify_group(graph,"drive","folder",group,"history",Mock(),progress),[])
        urls = [call.args[0] for call in graph.metadata.call_args_list]
        self.assertIn("$orderby=name", urls[0])
        self.assertEqual(urls[1:4],[next_page]*3)
        self.assertEqual(urls[4], urls[0])
        self.assertNotIn("folderhint",progress)

    def test_large_folder_never_uses_an_external_continuation(self):
        source=Mock()
        source.metadata.return_value={"value":[], "@odata.nextLink":"https://other.invalid/drives"}
        progress={"folderhint":{"parent":"folder","url":"https://other.invalid/drives"}}
        group=[dict(id="doc",path="folder/doc",etag="tag")]
        self.assertEqual(library_batches.verify_group(source,"drive","folder",group,"history",Mock(),progress),group)
        source.metadata.assert_called_once()
        self.assertTrue(source.metadata.call_args.args[0].startswith(library_batches.GRAPH + "/"))
        self.assertNotIn("folderhint",progress)
