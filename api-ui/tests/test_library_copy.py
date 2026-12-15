import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError, ResourceModifiedError
from control_fixture import enroll
from job_control import control_state
from library_inventory import tree, revisions, options, compatible
from library_job import LibraryJob, claim_destination, release_destination
from document_import import ImportFailure
import folder_metadata


class Blob:
    def __init__(self):
        self.data = None
        self.etag = 0

    def upload_blob(self, data, overwrite=False, **kwargs):
        if "etag" in kwargs:
            if kwargs["etag"] != self.etag:
                raise ResourceModifiedError("stale checkpoint")
        if self.data is not None and not overwrite:
            raise ResourceExistsError()
        self.data = data
        self.etag += 1
        return {"etag":self.etag}

    def download_blob(self):
        if self.data is None:
            raise ResourceNotFoundError()
        return SimpleNamespace(readall=lambda:self.data, properties=SimpleNamespace(etag=self.etag))

    def delete_blob(self, **kwargs):
        assert kwargs["etag"] == self.etag
        self.data = None


class Control:
    def __init__(self):
        self.metadata = None

    def get_container_properties(self):
        if self.metadata is None:
            raise ResourceNotFoundError()
        return SimpleNamespace(metadata=self.metadata.copy(), etag="etag")

    def acquire_lease(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def set_container_metadata(self, metadata, **kwargs):
        self.metadata = metadata.copy()

    def renew(self):
        pass

    def release(self):
        pass


class Blobs:
    def __init__(self):
        self.blobs, self.controls = {}, {}

    def get_blob_client(self, container, name):
        return self.blobs.setdefault((container,name), Blob())

    def get_container_client(self, name):
        return self.controls.setdefault(name, Control())

    def create_container(self, name, metadata):
        control = self.get_container_client(name)
        if control.metadata is not None:
            raise ResourceExistsError()
        control.metadata = metadata.copy()


def settings(**overrides):
    return dict(EnableVersioning=True, EnableMinorVersions=True, MajorVersionLimit=100,
                ForceCheckout=False, EffectiveBasePermissions={"Low":str(1<<30)}, **overrides)


class Graph:
    def __init__(self, count=2):
        self.count, self.urls = count, []

    def metadata(self, url):
        self.urls.append(url)
        if "/root/children" in url:
            return {"value":[{"id":"i"+str(i), "name":f"{i:02}.md", "file":{}, "eTag":"source-etag"}
                             for i in reversed(range(self.count))]}
        if "/versions" in url:
            return {"value":[{"id":label, "size":size, "lastModifiedDateTime":"2026-12-11T12:00:00Z",
                              "lastModifiedBy":{"user":{"id":"author"}}} for label,size in (("2.0",10),("1.0",3))]}
        if url.endswith("?$select=eTag"):
            return {"eTag":"source-etag"}
        raise AssertionError(url)

    def open(self, url):
        raise AssertionError("Preview must not download document bytes")


class InventoryTests(unittest.TestCase):
    def test_scoped_traversal_starts_at_selected_roots_prunes_exclusions_and_resumes(self):
        import selection_scope
        from library_inventory import selected_page,start_scan,select_tree
        from selection_fixtures import selected_job
        job = selected_job([("projects",True),("archive",False),("keep",True),("doc",True),("empty",True)])
        rules = selection_scope.load(job,verify=True)
        scan = start_scan("src",rules)
        rows = selected_page(job.scope_source,scan,rules)
        # A new worker resumes solely from the private cursor and job snapshot.
        scan = json.loads(json.dumps(scan))
        rules = selection_scope.load(job,verify=True)
        while scan["pending"]:
            rows.extend(selected_page(job.scope_source,scan,rules))
        result = select_tree(rows,None)
        self.assertEqual([row["path"] for row in result["documents"]],["Projects/Archive/Keep.pdf","Projects/Read  me.md"])
        self.assertEqual([row["path"] for row in result["folders"]],["Empty","Projects","Projects/Archive"])
        self.assertTrue(result["folders"][-1]["shell"])
        self.assertNotIn("shell",result["folders"][1])
        self.assertEqual(job.source().listed,["empty","projects"])
        self.assertEqual(scan["documents"],2)
        self.assertEqual(job.source().versioned,[])

    def test_scoped_pages_collapse_identical_repeats_and_reject_path_and_parent_drift(self):
        import selection_scope
        from library_inventory import selected_page,start_scan
        from selection_fixtures import item, selected_job
        job = selected_job([("projects",True),("archive",False)])
        source = job.source()
        original = source.items["doc"]
        rules = selection_scope.load(job,verify=True)
        route = source.base+"/items/projects/children"
        link = route+"?page=2"
        from selection_rules import FIELDS
        source.pages[route+"?$select="+FIELDS+"&$top=100"]={"value":[original],"@odata.nextLink":link}
        scan = start_scan("src",rules)
        selected_page(job.scope_source,scan,rules)
        before = json.dumps(scan)
        for bad in (dict(original,eTag="different"),dict(original,id="replacement"),
                    dict(original,name="else"),item("cross","wrong"),item("archive2","projects","Archive",True)):
            source.pages[link] = {"value":[bad]}
            with self.assertRaises(ImportFailure):
                selected_page(job.scope_source,scan,rules)
            self.assertEqual(json.dumps(scan),before)
        source.pages[link] = {"value":[original],"@odata.nextLink":link}
        with self.assertRaisesRegex(ImportFailure,"IncompleteEnumeration"):
            selected_page(job.scope_source,scan,rules)
        source.pages[link] = {"value":[original]}
        self.assertEqual(selected_page(job.scope_source,scan,rules),[])
        self.assertEqual(scan["documents"],1)

    def test_selected_preview_caps_only_after_exclusions_and_keeps_only_required_ancestors(self):
        from selection_fixtures import selected_job
        for limit,documents,folders in (("1",["keep"],["projects","archive"]),
                                        ("2",["keep","doc"],["projects","archive"]),
                                        ("",["keep","doc"],["empty","projects","archive"])):
            job = selected_job([("projects",True),("archive",False),("keep",True),("empty",True)],limit=limit)
            save = Mock()
            with patch("folder_metadata.snapshot",return_value={}) as fields:
                job.step(save)
            frozen = job.saved("library-inventory.json")
            self.assertEqual(frozen["available"],2)
            self.assertEqual([r["id"] for r in frozen["documents"]],documents)
            self.assertEqual([r["id"] for r in frozen["folders"]],folders)
            self.assertEqual(job.source().versioned,documents)
            self.assertNotIn("archive",[c.args[2]["id"] for c in fields.call_args_list])
            self.assertEqual(save.call_args.args,("preview",))
            self.assertEqual(save.call_args.kwargs["versioncount"],str(2*len(documents)))
            self.assertEqual(save.call_args.kwargs["selectedbytes"],str(5*len(documents)))
            self.assertEqual(save.call_args.kwargs["currentbytes"],str(3*len(documents)))

    def test_changed_reviewed_file_and_corrupt_inventory_cannot_be_substituted(self):
        from selection_fixtures import selected_job
        job = selected_job([("other",True)])
        save = Mock()
        job.step(save)
        job.state.update(save.call_args.kwargs,phase="requested")
        job.source().items["other"]["eTag"] = "new"
        with patch.object(job,"process_document") as copy, self.assertRaisesRegex(ImportFailure,"SourceChanged"):
            job.step(save)
        copy.assert_not_called()
        evidence = job.blobs.get_blob_client("jobs",job.job+"/library-inventory.json")
        tampered = json.loads(evidence.data)
        tampered["documents"][0]["id"] = "another"
        evidence.data = json.dumps(tampered).encode()
        with self.assertRaisesRegex(ImportFailure,"InvalidSelection"):
            job.step(save)

    def test_cancelled_selection_does_not_read_children_or_versions(self):
        from inventory_cancel import InventoryCancelled
        from selection_fixtures import selected_job
        job = selected_job([("projects",True)])
        job.check_cancel = Mock(side_effect=InventoryCancelled())
        with self.assertRaises(InventoryCancelled):
            job.step(Mock())
        self.assertFalse(job.source().listed or job.source().versioned)

    def test_limit_is_applied_after_deterministic_sort_and_counts_skips_in_the_selection(self):
        self.assertEqual([row["id"] for row in tree(Graph(12),"src",10)["documents"]], ["i"+str(i) for i in range(10)])
        self.assertEqual(tree(Graph(2),"src",10)["available"], 2)
        self.assertEqual(options("history",None), ("history",None))
        for limit in (0,-1,1.5,True,"10"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                options("history",limit)

    def test_paged_nested_and_empty_folders_and_equal_sized_revisions_remain_distinct(self):
        graph = Mock()
        graph.metadata.side_effect = [
            {"value":[{"id":"nested", "name":"A", "folder":{}, "eTag":"e"}], "@odata.nextLink":"https://graph.microsoft.com/v1.0/next"},
            {"value":[{"id":"empty", "name":"Empty", "folder":{}, "eTag":"e"}]},
            {"value":[]},
            {"value":[{"id":"doc", "name":"same.md", "file":{}, "eTag":"e"}]}]
        result = tree(graph,"src")
        self.assertEqual([row["path"] for row in result["documents"]], ["A/same.md"])
        self.assertEqual([row["path"] for row in result["folders"]], ["A","Empty"])
        graph = Mock()
        graph.metadata.side_effect = [{"value":[{"id":"1.0","size":3,"lastModifiedDateTime":"2026-12-11T12:00:00Z","lastModifiedBy":{"user":{"id":"a"}}},
                                                {"id":"1.1","size":3,"lastModifiedDateTime":"2026-12-11T12:01:00Z","lastModifiedBy":{"user":{"id":"a"}}}]}, {"eTag":"e"}]
        self.assertEqual([r["label"] for r in revisions(graph,"src",{"id":"doc","etag":"e"},"history")], ["1.1","1.0"])

    def test_incomplete_pagination_foreign_redirect_duplicates_and_inaccessible_content_block_preview(self):
        for page in ({"value":[], "@odata.nextLink":"https://foreign.test/token"}, {},
                     {"value":[{"id":"x","name":"x","file":{},"eTag":"e"}]*2}):
            graph = Mock()
            graph.metadata.return_value = page
            with self.subTest(page=page), self.assertRaises(ValueError):
                tree(graph,"src")
        graph = Mock()
        graph.metadata.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            tree(graph,"src")


class JobTests(unittest.TestCase):
    def setUp(self):
        self.blobs, self.credential = Blobs(), Mock()
        self.state = {"job":str(uuid4()), "kind":"library", "phase":"inventory-requested", "submitter":str(uuid4()),
            "upn":"user@example.test", "site":"https://dst.sharepoint.com/sites/test", "sourcetenant":"source", "desttenant":"dest",
            "sourceclient":"source-client", "destclient":"destination-client", "sourcesite":"src-site", "destsite":"dst-site",
            "sourcedrive":"src", "destdrive":"dst", "versionmode":"history", "limit":""}

    def job(self):
        return LibraryJob(self.state, self.blobs, self.credential)

    def test_large_preview_resumes_after_page_upload_before_checkpoint(self):
        from library_batches import accepts
        graph = Graph(130)
        save = Mock()
        with patch.object(LibraryJob,"source",return_value=graph), patch.object(
                LibraryJob,"settings",return_value=settings()):
            job = self.job()
            persist = job.checkpoint
            def interrupted(progress):
                if "inventory" in progress:
                    raise TimeoutError
                persist(progress)
            with patch.object(job,"checkpoint",side_effect=interrupted), self.assertRaises(TimeoutError):
                job.preview(save)
            self.job().preview(save)
        self.assertEqual(sum("/versions" in url for url in graph.urls), 130)
        self.assertEqual(save.call_args.args, ("preview",))
        self.assertEqual(save.call_args.kwargs["versioncount"], "260")
        self.assertEqual(save.call_args.kwargs["selectedbytes"], "1690")
        frozen = job.saved("library-inventory.json")
        self.assertEqual(frozen["documents"], 130)
        self.assertEqual(len(job.saved("inventory/documents/128.json")["rows"]),2)
        self.assertTrue(accepts(frozen,settings(),"history"))
        self.assertFalse(accepts(frozen,dict(settings(),MajorVersionLimit=1),"history"))
        self.assertFalse(accepts(dict(frozen,minor=True),dict(settings(),EnableMinorVersions=False),"history"))
        self.assertTrue(accepts(dict(frozen,minor=True),dict(settings(),EnableMinorVersions=False),"current"))
        self.assertFalse(accepts(frozen,dict(settings(),ForceCheckout=True),"current"))

    def test_scan_resumes_at_page_boundary_before_sort_and_limit(self):
        self.state["limit"] = "1"
        graph = Graph()
        graph.metadata = Mock(side_effect=[
            {"value":[{"id":"z","name":"z","file":{},"eTag":"e"}],
             "@odata.nextLink":"https://graph.microsoft.com/v1.0/next"},
            {"value":[{"id":"a","name":"a","file":{},"eTag":"e"}]},
            {"value":[{"id":"1.0","size":8,"lastModifiedDateTime":"2026-12-11T12:00:00Z",
                       "lastModifiedBy":{"user":{"id":"a"}}}]}, {"eTag":"e"}])
        save = Mock()
        with patch.object(LibraryJob,"source",return_value=graph), patch.object(
                LibraryJob,"settings",return_value=settings()) as read_settings:
            with patch("library_job.time") as clock, patch("library_job.SCAN_BATCHES", 1):
                clock.monotonic.side_effect = [0,41]
                self.job().preview(save)
            self.assertEqual(save.call_args.args, ("inventorying",))
            read_settings.assert_not_called()
            self.assertEqual(graph.metadata.call_count, 1)
            self.job().preview(save)
        self.assertEqual(graph.metadata.call_args_list[1].args[0],"https://graph.microsoft.com/v1.0/next")
        self.assertEqual(save.call_args.args, ("preview",))
        self.assertEqual(save.call_args.kwargs["available"],"2")
        self.assertEqual(self.job().saved("library-inventory.json")["documents"][0]["id"],"a")

    def test_scan_rejects_duplicate_or_cycle_across_checkpoints(self):
        item = {"id":"a","name":"a","file":{},"eTag":"e"}
        next_url = "https://graph.microsoft.com/v1.0/next"
        for page in ({"value":[item]}, {"value":[], "@odata.nextLink":next_url},
                     {"value":[], "@odata.nextLink":""}):
            self.state["job"] = str(uuid4())
            graph = Mock()
            graph.metadata.side_effect = [{"value":[item],"@odata.nextLink":next_url},page]
            with self.subTest(page=page), patch.object(LibraryJob,"source",return_value=graph):
                with patch("library_job.time") as clock, patch("library_job.SCAN_BATCHES", 1):
                    clock.monotonic.side_effect = [0,41]
                    self.job().preview(Mock())
                with self.assertRaises(ValueError):
                    self.job().preview(Mock())
                with self.assertRaises(ResourceNotFoundError):
                    self.job().saved("library-inventory.json")

    def test_existing_tree_checkpoint_reports_folder_count_and_more_than_one_update(self):
        from library_inventory import start_scan
        job = self.job()
        progress = job.progress()
        job.report("tree/old.json", [["folder","A","e",True]])
        progress["scan"] = dict(start_scan("src"), parts=["tree/old.json"],
                                pending=[["items/folder","A/",["folder"]]])
        job.checkpoint(progress)
        graph, save = Mock(), Mock()
        graph.metadata.side_effect = [
            {"value":[{"id":"one","name":"one","file":{},"eTag":"e"}],
             "@odata.nextLink":"https://graph.microsoft.com/v1.0/next"},
            {"value":[{"id":"two","name":"two","file":{},"eTag":"e"}],
             "@odata.nextLink":"https://graph.microsoft.com/v1.0/last"}]
        with patch("library_job.SCAN_BATCHES",2), patch("library_job.time") as clock:
            clock.monotonic.side_effect=[0,26,27,53]
            job.scan_tree(graph,progress,save)
        self.assertEqual([call.kwargs["scanned"] for call in save.call_args_list],["1","2"])
        self.assertEqual(save.call_args.kwargs["scannedfolders"],"1")
        self.assertEqual(save.call_args.kwargs["stage"],"tree")

    def test_preview_resumes_in_batches_and_makes_no_destination_writes(self):
        def save(phase, **data):
            self.state.update(phase=phase, **data)
        graph = Graph(6)
        with patch.object(LibraryJob,"source",return_value=graph), patch.object(LibraryJob,"settings",return_value=settings()), patch.object(
                LibraryJob,"request",side_effect=AssertionError("Unexpected destination write")):
            self.job().preview(save)
            self.assertEqual(self.state["phase"], "inventorying")
            self.assertEqual(self.state["scanned"], "5")
            self.assertEqual(self.state["stage"], "versions")
            self.assertEqual(self.state["selected"], "6")
            self.job().preview(save)
        self.assertEqual(self.state["phase"], "preview")
        self.assertEqual(self.state["selectedbytes"], "78")
        self.assertEqual(self.state["selected"], "6")
        self.assertEqual(len([url for url in graph.urls if "/versions" in url]), 6)

    def test_current_only_preview_counts_only_the_current_payload_and_checks_settings(self):
        self.state["versionmode"] = "current"
        with patch.object(LibraryJob,"source",return_value=Graph(2)), patch.object(LibraryJob,"settings",return_value=settings()):
            saved = Mock()
            self.job().preview(saved)
        self.assertEqual(saved.call_args.kwargs["selectedbytes"], "20")
        self.assertEqual(saved.call_args.kwargs["versioncount"], "2")
        self.assertFalse(compatible([], dict(settings(),ForceCheckout=True)))
        self.assertFalse(compatible([], dict(settings(),EnableVersioning=False)))

    def test_destination_claim_is_exclusive_idempotent_and_conditionally_released(self):
        claim_destination(self.blobs,self.state)
        claim_destination(self.blobs,self.state)
        with self.assertRaises(ValueError):
            claim_destination(self.blobs,dict(self.state,job=str(uuid4())))
        release_destination(self.blobs,self.state)
        claim_destination(self.blobs,dict(self.state,job=str(uuid4())))

    def test_uncertain_child_stops_the_parent_and_keeps_the_destination_reserved(self):
        progress = {"outcomes":{"doc":{"outcome":"indeterminate"}},"warnings":{}}
        save = Mock()
        with patch("library_job.release_destination") as release:
            self.job().summary(save,{"documents":[{}]},progress)
        self.assertEqual(save.call_args.args,("indeterminate",))
        self.assertEqual(save.call_args.kwargs["error"],"ChildImportUncertain")
        release.assert_not_called()

    def test_choose_current_from_history_only_at_confirmation(self):
        from operator_api import confirm_library
        self.state.update(phase="preview",compatible="no",currentcompatible="yes",versionmode="history",
                          selected="1",versioncount="2",currentbytes="7",selectedbytes="15")
        enroll(self, self.blobs, self.state)
        self.blobs.create_container("spmove-job-"+self.state["job"],metadata=self.state)
        self.job().report("selection.json",{"source":"https://src.sharepoint.com/sites/test","destination":self.state["site"]})
        self.job().report("library-inventory.json",{"documents":[{"versions":[{"bytes":7},{"bytes":8}]}]})
        account = {"id":self.state["submitter"]}
        def confirm(mode):
            return confirm_library(self.blobs,self.credential,account,{},{"job":self.state["job"],"mode":mode})
        with patch("operator_api.verified_sites",return_value=(Mock(),Mock(),[{"id":"src-site"},{"id":"dst-site"}])), patch(
                "operator_api.grant_plans",return_value=[{"ready":True}]), patch.object(LibraryJob,"settings",return_value=settings()):
            for mode in ("history","invalid"):
                with self.assertRaises(ValueError):
                    confirm(mode)
            confirm("current")
            state = self.blobs.get_container_client("spmove-job-"+self.state["job"]).metadata
            self.assertEqual((state["versionmode"],state["versioncount"],state["selectedbytes"]),("current","1","7"))
            with self.assertRaises(ValueError):
                confirm("history")

    def test_confirmation_is_bound_to_owner_and_frozen_selection_and_rechecks_owners(self):
        from operator_api import confirm_library
        self.state.update(phase="preview",compatible="yes")
        enroll(self, self.blobs, self.state)
        self.blobs.create_container("spmove-job-"+self.state["job"],metadata=self.state)
        self.job().report("selection.json",{"source":"https://src.sharepoint.com/sites/test","destination":self.state["site"]})
        self.job().report("library-inventory.json",{"documents":[]})
        account = {"id":self.state["submitter"]}
        with patch("operator_api.verified_sites",return_value=(Mock(),Mock(),[{"id":"src-site"},{"id":"dst-site"}])) as owners, patch(
                "operator_api.grant_plans",return_value=[{"ready":True},{"ready":True}]), patch.object(LibraryJob,"settings",return_value=settings()):
            with self.assertRaises(PermissionError):
                confirm_library(self.blobs,self.credential,{"id":"foreign"},{},{"job":self.state["job"]})
            result = confirm_library(self.blobs,self.credential,account,{},{"job":self.state["job"]})
            self.assertEqual(result,{"job":self.state["job"]})
            self.assertEqual(control_state(self.blobs.get_container_client("spmove-job-"+self.state["job"]).metadata)["phase"],"requested")
            with self.assertRaises(ValueError):
                confirm_library(self.blobs,self.credential,account,{},{"job":self.state["job"],"limit":99})
            owners.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                confirm_library(self.blobs,self.credential,account,{},{"job":self.state["job"]})

    def test_existing_unverified_file_is_never_imported_and_unchanged_verified_baseline_skips(self):
        job = self.job()
        row = {"id":"i0","path":"test.md","etag":"source-etag"}
        progress = {"outcomes":{}}
        existing = {"id":"dest-file","eTag":"dest-etag"}
        with patch.object(LibraryJob,"source",return_value=Graph()), patch.object(LibraryJob,"optional_item",return_value=existing):
            job.document(row,progress)
            self.assertEqual(progress["outcomes"]["i0"]["outcome"],"conflicted")
            self.assertEqual(self.blobs.controls,{})
            job.baseline_blob(row).upload_blob(json.dumps({"sourceetag":"source-etag","destinationid":"dest-file","destinationetag":"dest-etag"}).encode())
            progress = {"outcomes":{}}
            job.document(row,progress)
            self.assertEqual(progress["outcomes"]["i0"]["outcome"],"skipped")

    def test_resumed_documents_reuse_children_and_same_names_in_different_folders_get_distinct_jobs(self):
        job = self.job()
        progress = {"documents":{},"folders":{},"warnings":{},"outcomes":{}}
        first = {"id":"a","path":"A/same.md","etag":"source-etag"}
        second = dict(first,id="b",path="B/same.md")
        with patch.object(LibraryJob,"source",return_value=Graph()),patch.object(LibraryJob,"optional_item",return_value=None):
            job.document(first,progress)
            job.checkpoint(progress)
            resumed = self.job().progress()
            self.job().document(first,resumed)
            self.job().document(second,resumed)
        self.assertEqual(len(self.blobs.controls),2)
        self.assertEqual(progress["outcomes"]["a"]["child"],resumed["outcomes"]["a"]["child"])
        self.assertNotEqual(resumed["outcomes"]["a"]["child"],resumed["outcomes"]["b"]["child"])

    def test_publishing_reconciles_lost_ack_and_counts_bytes_once_without_reimport(self):
        job = self.job()
        file_id = str(uuid4())
        row = {"id":"i0","path":"A/test.md","etag":"source-etag","versions":[{"bytes":7}]}
        evidence = {"label":"1.0","bytes":7,"utc":"2026-12-11T12:00:00Z","authorId":"author","sha256":"digest"}
        child = Mock(state={"destinationetag":"verified-stage-etag"})
        child.saved.side_effect = lambda name: {"intent.json":{"folderId":"temporary","target":{"fileId":file_id},"name":"test.md"},
            "inventory.json":{"revisions":[evidence]},"resolutions.json":{"1.0":{"destinationAuthorId":"author"}}}[name]
        existing = {"id":"dest-file","eTag":"dest-etag","sharepointIds":{"listItemUniqueId":file_id}}
        progress = {"outcomes":{"i0":{"child":"child"}},"folders":{"A":{"id":"parent"}},"warnings":{}}
        with patch.object(LibraryJob,"optional_item",return_value=existing), patch("library_job.inventory",return_value={"revisions":[evidence]}), patch.object(
                LibraryJob,"request",side_effect=lambda op,*args,**kwargs: {"value":[{}]} if op=="staging-folder-contents" else {"eTag":"folder-etag"}) as request:
            job.publish(row,progress,child,existing)
            job.publish(row,progress,child,existing)
        self.assertEqual(progress["outcomes"]["i0"]["written"],7)
        self.assertEqual(progress["outcomes"]["i0"]["outcome"],"created")
        self.assertFalse(any(call.args[0]=="publish-new-file" for call in request.call_args_list))

    def test_external_creation_during_publish_is_a_conflict_and_edited_staging_is_never_moved(self):
        job = self.job()
        file_id = str(uuid4())
        child = Mock(state={"destinationetag":"verified-stage-etag"})
        child.saved.return_value = {"folderId":"temp","name":"test.md","target":{"fileId":file_id}}
        row = {"id":"doc","path":"test.md"}
        def call(op,*args,**kwargs):
            if op=="read-staged-file":
                return {"id":"stage","eTag":"verified-stage-etag","sharepointIds":{"listItemUniqueId":file_id}}
            self.assertEqual(op,"publish-new-file")
            self.assertEqual(kwargs["method"],"PATCH")
            self.assertEqual(kwargs["etag"],"verified-stage-etag")
            self.assertIn("conflictBehavior=fail",args[0])
            raise ImportFailure("HTTP409")
        progress = {"outcomes":{"doc":{}},"folders":{"":{"id":"root"}}}
        with patch.object(LibraryJob,"request") as request:
            job.publish(row,progress,child,{"sharepointIds":{"listItemUniqueId":str(uuid4())}})
            request.assert_not_called()
        self.assertEqual(progress["outcomes"]["doc"]["conflictStage"],"targetOccupied")
        progress["outcomes"]["doc"]={}
        with patch.object(LibraryJob,"request",side_effect=call):
            job.publish(row,progress,child,None)
        self.assertEqual(progress["outcomes"]["doc"]["outcome"],"conflicted")
        self.assertEqual(progress["outcomes"]["doc"]["conflictStage"],"moveHTTP409")
        progress["outcomes"]["doc"]={}
        with patch.object(LibraryJob,"request",side_effect=[
                {"id":"stage","eTag":"verified-stage-etag","sharepointIds":{"listItemUniqueId":file_id}},
                ImportFailure("HTTP400")]) as request:
            with self.assertRaisesRegex(ImportFailure,"HTTP400"):
                job.publish(row,progress,child,None)
            self.assertEqual(request.call_count,2)
            self.assertEqual(progress["outcomes"]["doc"],dict(failureStage="publish-new-file"))
        with patch.object(LibraryJob,"request",return_value={"id":"stage","eTag":"externally-edited","sharepointIds":{"listItemUniqueId":file_id}}) as request:
            with self.assertRaisesRegex(ImportFailure,"VerifiedStagingChanged"):
                job.publish(row,progress,child,None)
            self.assertEqual(request.call_count,1)

    def test_summary_is_derived_from_outcomes_and_never_counts_retries_or_skips_as_written(self):
        progress = {"outcomes":{"a":{"outcome":"created","written":7},"b":{"outcome":"skipped"},
                                "c":{"outcome":"conflicted"}},"warnings":{}}
        save = Mock()
        with patch("library_job.release_destination"):
            self.job().summary(save,{"documents":[{},{},{}]},progress)
            self.job().summary(save,{"documents":[{},{},{}]},progress)
        self.assertEqual(save.call_args.args,("completed",))
        self.assertEqual(save.call_args.kwargs["writtenbytes"],"7")
        self.assertEqual(save.call_args.kwargs["created"],"1")
        self.assertEqual(save.call_args.kwargs["skipped"],"1")
        self.assertEqual(save.call_args.kwargs["conflicted"],"1")

    def test_known_lost_lease_prevents_external_writes_and_progress_changes(self):
        from azure.core.exceptions import ResourceModifiedError
        job = self.job()
        job.guard = Mock(side_effect=ResourceModifiedError("lease lost"))
        with self.assertRaises(ResourceModifiedError):
            job.request("publish", "https://graph.microsoft.com/v1.0/drives/dst/items/doc", {},method="PATCH",etag="old")
        with self.assertRaises(ResourceModifiedError):
            job.checkpoint({})
        self.credential.get_token.assert_not_called()
        self.assertEqual(self.blobs.blobs,{})

    def test_stale_worker_cannot_overwrite_a_newer_progress_checkpoint(self):
        self.job().checkpoint({"outcomes":{}})
        first, second = self.job(), self.job()
        progress = first.progress()
        second.progress()
        progress["outcomes"]["a"] = {"outcome":"created"}
        first.checkpoint(progress)
        with self.assertRaises(ResourceModifiedError):
            second.checkpoint({"outcomes":{}})
        self.assertIn("a",self.job().progress()["outcomes"])

    def test_source_throttle_defers_inventory_without_reading_or_importing_again(self):
        from contextlib import contextmanager
        from urllib.error import HTTPError
        from job_worker import run_job
        enroll(self,self.blobs,self.state)
        self.blobs.create_container("spmove-job-"+self.state["job"],metadata=self.state)
        @contextmanager
        def clients():
            yield self.blobs,self.credential
        blocked = HTTPError("https://graph.microsoft.com",429,"busy",{"Retry-After":"120"},None)
        with patch("job_worker.clients",clients),patch.object(LibraryJob,"source",side_effect=blocked) as read:
            run_job(self.state["job"])
            run_job(self.state["job"])
            read.assert_called_once()
        state = self.blobs.get_container_client("spmove-job-"+self.state["job"]).metadata
        self.assertEqual(control_state(state)["phase"],"inventory-requested")
        self.assertEqual(state["retries"],"1")
        self.assertTrue(state["retryafter"])

    def test_failed_progress_read_after_import_ack_remains_pending_then_indeterminate_without_resubmission(self):
        from contextlib import contextmanager
        from job_worker import run_job
        parent = dict(self.state,job=str(uuid4()),phase="preparing")
        enroll(self,self.blobs,parent)
        self.blobs.create_container("spmove-job-"+parent["job"],metadata=parent)
        state = dict(self.state,kind="library-document",parent=parent["job"],phase="submitted",importid=str(uuid4()))
        self.blobs.create_container("spmove-job-"+state["job"],metadata=state)
        @contextmanager
        def clients():
            yield self.blobs,self.credential
        with patch("job_worker.clients",clients),patch("job_worker.DocumentImport.verify",side_effect=ImportFailure("HTTP403")) as verify, patch(
                "job_worker.DocumentImport.submit") as submit:
            for attempt in range(10):
                run_job(state["job"])
                phase = control_state(self.blobs.get_container_client("spmove-job-"+state["job"]).metadata)["phase"]
                self.assertEqual(phase,"indeterminate" if attempt==9 else "submitted")
            self.assertEqual(verify.call_count,10)
            submit.assert_not_called()

    def test_preview_api_creates_only_private_inventory_work_and_rejects_a_file_override(self):
        import base64
        from contextlib import contextmanager
        from operator_api import operator_route
        import azure.functions as func
        source,destination = "https://src.sharepoint.com/sites/test",self.state["site"]
        from overview_fixture import configure, Store, login
        policy = configure(self)
        blobs = Store(policy)
        blobs.create_container = Mock(wraps=blobs.create_container)
        claims = login(blobs, self.state["submitter"])
        @contextmanager
        def clients():
            yield blobs,self.credential
        payload = {"source":source,"destination":destination,"sourcedrive":"src","destdrive":"dst","mode":"history","limit":10}
        def request(data):
            return func.HttpRequest("POST","https://operator.test/api/operator/preview",route_params={"action":"preview"},
                headers={"Origin":policy["origin"],"X-MS-CLIENT-PRINCIPAL":base64.b64encode(json.dumps(claims).encode()).decode()},body=json.dumps(data).encode())
        libs = [[{"id":"src","name":"Documents","webUrl":source+"/Docs"}],
                [{"id":"dst","name":"Target","webUrl":destination+"/Docs"}]]
        with patch.dict("os.environ",SOURCE_TENANT_ID="source",SOURCE_CLIENT_ID="source-client",SOURCE_CLIENT_SECRET="private-fixture",AZURE_CLIENT_ID="worker"), patch(
                "operator_api.clients",clients),patch("operator_api.verified_sites",return_value=(Mock(),Mock(),[
                    {"id":"src-site","webUrl":source},{"id":"dst-site","webUrl":destination}])),patch(
                "operator_api.grant_plans",return_value=[{"ready":True},{"ready":True}]),patch(
                "operator_api.libraries",side_effect=libs+libs),patch("operator_api.SourceGraph"),patch("operator_api.DocumentImport") as importer:
            response = operator_route.build().get_user_function()(request(payload))
            self.assertEqual(response.status_code,202)
            state = blobs.create_container.call_args.kwargs["metadata"]
            self.assertEqual(state["kind"],"library")
            self.assertEqual(control_state(state)["phase"],"inventory-requested")
            importer.return_value.request.assert_not_called()
            self.assertNotIn(b"private-fixture",response.get_body())
            response = operator_route.build().get_user_function()(request(dict(payload,file="other.md")))
            self.assertEqual(response.status_code,400)


class FolderTests(unittest.TestCase):
    def test_only_writable_hidden_color_extends_normal_folder_columns(self):
        graph=Mock()
        regular={"value":[dict(name="Title",text={})]}
        color=dict(name="_ColorHex",id="color",text={},hidden=True,readOnly=False)
        graph.metadata.side_effect=[{"id":"list"},regular,
                                    {"value":[dict(color,name="OtherHidden"),color]}]
        columns=folder_metadata.schema(graph,"site","drive")
        self.assertIn("hidden",graph.metadata.call_args.args[0])
        self.assertEqual(set(columns),{"Title","_ColorHex"})
        warnings={}
        graph.metadata.side_effect=[{},{"_ColorHex":"#ff0000"}]
        values=folder_metadata.snapshot(graph,"drive",dict(path="A",id="a"),columns,warnings)
        self.assertEqual(values["_ColorHex"]["value"],"#ff0000")
        self.assertFalse(warnings)
        for extra in ({"value":[dict(color,readOnly=True)]},ImportFailure("HTTP403")):
            graph.metadata.side_effect=[{"id":"list"},regular,extra]
            self.assertEqual(set(folder_metadata.schema(graph,"site","drive")),{"Title"})
        graph.metadata.side_effect=[{"id":"list"},regular,ImportFailure("HTTP429")]
        with self.assertRaises(ImportFailure):
            folder_metadata.schema(graph,"site","drive")

    def test_folder_leaf_is_verified_during_path_resolution_and_never_patched(self):
        graph=Mock()
        folder=dict(path="Parent/Two  spaces",id="source")
        for existing,observed in ((True,"Two  spaces"),(False,"Two  spaces"),(True,"Two spaces"),(False,None)):
            job=LibraryJob(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",
                                destdrive="dest"),Mock(),Mock())
            target=dict(id="child",folder={},name=observed)
            job.optional_item=Mock(return_value=target if existing else None)
            job.request=Mock(return_value=target)
            progress=dict(folders={"Parent":{"id":"root"}})
            self.assertTrue(job.prepare_folder(progress,folder["path"]))
            warnings={}
            graph.metadata.side_effect=[{"FileLeafRef":"Two  spaces"},{"_ColorHex":None}]
            columns={"FileLeafRef":{},"_ColorHex":{"text":{}}}
            values=folder_metadata.snapshot(graph,"src",folder,columns,warnings)
            self.assertFalse(warnings)
            folder_metadata.apply(job,"dest",dict(folder,attributes={"FileLeafRef":values["FileLeafRef"]}),
                                  progress["folders"][folder["path"]],{},warnings)
            self.assertEqual(len(warnings),int(observed!="Two  spaces"))
            self.assertEqual(job.request.call_count,int(not existing))
        graph.metadata.side_effect=[{"FileLeafRef":"renamed"},{"_ColorHex":None}]
        warnings={}
        values=folder_metadata.snapshot(graph,"src",folder,columns,warnings)
        self.assertNotIn("FileLeafRef",values)
        self.assertEqual(next(iter(warnings.values()))["reason"],"SourceFolderNameMismatch")

    def test_omitted_hidden_color_is_not_assumed_to_be_the_default_color(self):
        importer, warnings = Mock(), {}
        importer.request.return_value = {"eTag":"etag","fields":{}}
        folder_metadata.apply(importer,"dst",{"path":"A","attributes":{"_ColorHex":{"type":"text","value":None}}},
                              {"id":"folder","created":True},{"_ColorHex":{"text":{}}},warnings)
        self.assertEqual(len(warnings),1)
        self.assertFalse(any(call.args[0]=="folder-field-write" for call in importer.request.call_args_list))

    def test_explicit_folder_color_is_preserved_even_if_created_earlier_in_the_pass(self):
        importer,warnings=Mock(),{}
        importer.request.return_value={"eTag":"new","fields":{"_ColorHex":"#123456"}}
        folder_metadata.apply(importer,"dst",dict(path="A",attributes={"_ColorHex":dict(type="text",value="#abcdef")}),
                              dict(id="folder",created=True),{"_ColorHex":{"text":{}}},warnings)
        self.assertEqual(next(iter(warnings.values()))["reason"],"ExistingFolderAttributeConflict")
        importer.request.assert_called_once()

    def test_unreadable_color_and_field_metadata_warn_without_blocking_contents(self):
        warnings, graph = {}, Mock()
        graph.metadata.side_effect = [{"Title":"Folder"},ImportFailure("HTTP403")]
        result = folder_metadata.snapshot(graph,"src",{"id":"folder","path":"A"},{"Title":{"text":{},"id":"schema"}},warnings)
        self.assertEqual(result["Title"]["value"],"Folder")
        self.assertEqual(len(warnings),1)
        graph.metadata.side_effect = ImportFailure("HTTP403")
        self.assertEqual(folder_metadata.snapshot(graph,"src",{"id":"folder","path":"B"},{},warnings),{})
        self.assertEqual(len(warnings),2)

    def test_unavailable_attribute_warns_and_other_fields_continue_without_overwriting_existing_folders(self):
        warnings, importer = {}, Mock()
        folder = {"path":"A","attributes":{"_ColorHex":{"type":"text","value":"#ff0000"},"Title":{"type":"text","value":"Folder"}}}
        columns = {name:{"text":{}} for name in ("_ColorHex","Title")}
        def request(op,url,body=None,**kwargs):
            if op=="folder-field-read":
                return {"eTag":"etag","fields":{"_ColorHex":None,"Title":"Old"}}
            if op=="folder-field-write" and "_ColorHex" in body:
                raise ImportFailure("HTTP400")
            return {"Title":"Folder"}
        importer.request.side_effect = request
        folder_metadata.apply(importer,"dst",folder,{"id":"folder","created":True},columns,warnings)
        self.assertEqual(len(warnings),1)
        self.assertEqual(next(iter(warnings.values()))["reason"],"HTTP400")
        self.assertTrue(any(call.args[0]=="folder-field-write" and call.args[2]=={"Title":"Folder"} for call in importer.request.call_args_list))
        importer.request.reset_mock()
        folder_metadata.apply(importer,"dst",folder,{"id":"folder","created":False},columns,warnings)
        self.assertFalse(any(call.args[0]=="folder-field-write" for call in importer.request.call_args_list))
