from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import destination_location as location
import destination_single
import job_control
import job_summary
import library_sync
import selection_scope
import staging_allocation
from document_import import DocumentImport, ImportFailure
from library_job import LibraryJob, claim_key
from selection_fixtures import OperatorFixture, item
from test_library_copy import Blobs, settings
from test_selection_rules import fixture_items, choice


TARGET = {"id": "p", "path": "Top/Group #1"}
FOLDER = item("p", "top", "Group #1", folder=True, drive="dst")
META = dict(destfolder="p", destpath="Top%2FGroup%20%231")


class LocationApi(OperatorFixture):
    def setUp(self):
        super().setUp()
        self.params = dict(self.pair, sourcedrive="src", destdrive="dst", target=TARGET)
        self.dest.request.return_value = FOLDER
        self.runtime_folder = patch.object(DocumentImport, "request", return_value=FOLDER)
        self.check = self.runtime_folder.start()
        self.addCleanup(self.runtime_folder.stop)

    def test_preview_and_confirm_keep_the_same_anchor_under_control(self):
        with patch("operator_api.library_counts",return_value={}):
            key = self.call(dict(self.params, mode="history",limit=None),202,"preview")["job"]
        control = self.blobs.get_container_client("spmove-job-"+key)
        self.assertTrue(control.metadata["phase"].startswith(job_control.LOCATION_PREFIX))
        state = job_control.control_state(control.metadata)
        self.assertEqual(location.from_state(state), TARGET)
        job = LibraryJob(state,self.blobs,Mock())
        job.report("library-inventory.json",dict(documents=[]))
        control.metadata = job_control.control_record(dict(state,phase="preview",compatible="yes"))
        with patch.object(LibraryJob,"settings",return_value=settings()):
            self.dest.request.return_value = dict(FOLDER,id="new")
            self.call(dict(job=key),400,"confirm")
            self.dest.request.return_value=FOLDER
            self.check.return_value=dict(FOLDER,id="other")
            self.call(dict(job=key),409,"confirm")
            self.assertEqual(job_control.control_state(control.metadata)["phase"],"preview")
            self.check.return_value=FOLDER
            self.call(dict(job=key,target=TARGET),400,"confirm")
            self.call(dict(job=key),202,"confirm")
        fresh=job_control.control_state(control.metadata)
        self.assertEqual(fresh["phase"],"requested")
        self.assertEqual(location.from_state(fresh),TARGET)
        with self.assertRaises(job_control.Unavailable):
            job_control.load(self.blobs,dict(fresh,destfolder="else"))
        old=deepcopy(fresh)
        for k in META:
            old.pop(k)
        with self.assertRaises(job_control.Unavailable):
            job_control.load(self.blobs,old)

    def test_direct_and_summary_use_location_and_never_expose_folder_id(self):
        with patch.object(LibraryJob,"settings",return_value=settings()):
            key = self.call(dict(self.params,sync="current"),202,"sync")["job"]
        raw = self.blobs.get_container_client("spmove-job-"+key).metadata
        state = job_control.control_state(raw)
        self.assertEqual(location.binding(state),META)
        self.assertEqual(state["sync"],"current")
        page = self.call(None,action="jobs")
        row = next(r for r in page["jobs"] if r["job"]==key)
        for entry in (row,job_summary.overview(row)):
            self.assertEqual(entry["destpath"],TARGET["path"])
            self.assertNotIn("destfolder",entry)
        for change in (dict(destpath=".."),dict(phase=job_control.PHASE_PREFIX+"requested"),
                       dict(destfolder=""),dict(controlformat="2")):
            with self.assertRaises(job_control.Unavailable):
                job_control.control_state(dict(raw,**change))

    def test_selection_snapshot_and_both_phase_guards_bind_the_location(self):
        items=fixture_items()
        self.source.request.side_effect=lambda op,url:items[url.partition("?")[0].split("/")[-1]]
        self.runtime.return_value.metadata.side_effect=lambda url:self.source.request("runtime",url)
        scope=dict(format=1,rules=[choice("projects")])
        key=self.call(dict(self.params,scope=scope,mode="history",limit=None),202,"preview")["job"]
        raw=self.blobs.get_container_client("spmove-job-"+key).metadata
        self.assertTrue(raw["phase"].startswith(job_control.LOCATION_PREFIX+selection_scope.PREFIX))
        state=job_control.control_state(raw)
        job=LibraryJob(state,self.blobs,Mock())
        self.assertIsNotNone(selection_scope.load(job))
        job.state.update(destfolder="other")
        with self.assertRaises(ImportFailure):
            selection_scope.load(job)

    def test_incomplete_or_replaced_location_never_selects_root(self):
        for target in (None, {}, {"path":"A"}, dict(TARGET,link="else"), dict(TARGET,path="Top//Group #1")):
            self.call(dict(self.params,sync="current",target=target),400,"sync")
        self.verify.assert_not_called()
        self.dest.request.return_value=dict(FOLDER,id="new")
        self.call(dict(self.params,sync="history"),400,"sync")
        self.check.assert_not_called()
        self.assertEqual(set(self.blobs.controls),{"spmove-ui"})

    def test_single_file_preflight_refuses_existing_destination(self):
        self.runtime.return_value.metadata.return_value=dict(id="file",name="source.txt",file={})
        self.check.side_effect=[FOLDER,dict(id="external",name="source.txt")]
        error=self.call(dict(self.params,file="source.txt"),400,"submit")
        self.assertIn("bestaat al",error["message"])
        self.assertEqual(set(self.blobs.controls),{"spmove-ui"})


class LocationWorker(TestCase):
    def setUp(self):
        self.state = dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",submitter="owner",
             sourcetenant="source",desttenant="target",sourceclient="reader",destclient="worker",
             sourcesite="site-src",destsite="site-dst",sourcedrive="src",destdrive="dst", kind="library",
             phase="requested",sync="current",versionmode="current",**META)
        self.job = LibraryJob(self.state,Blobs(),Mock())
        self.job.request=Mock(return_value=FOLDER)

    def test_paths_stay_relative_to_folder_even_for_nested_names(self):
        self.job.optional_item("A #/b%20.txt")
        self.assertIn("/drives/dst/items/p:/A%20%23/b%2520.txt?", self.job.request.call_args.args[1])
        self.assertEqual(self.job.optional_item("")["id"],"p")
        self.assertIn("/drives/dst/items/p?",self.job.request.call_args.args[1])
        with patch.object(library_sync,"run") as run:
            self.job.step(Mock())
            run.assert_called_once()
            self.assertIn("/drives/dst/root:/Top/Group%20%231?", self.job.request.call_args.args[1])
            self.job.request.return_value=dict(FOLDER,id="moved")
            with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
                self.job.step(Mock())
            run.assert_called_once()

    def test_missing_anchor_fails_closed_but_throttling_keeps_its_retry_after(self):
        self.job.request.side_effect=ImportFailure("HTTP404")
        with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
            self.job.step(Mock())
        self.job.request.side_effect=ImportFailure("HTTP429","120")
        with self.assertRaisesRegex(ImportFailure,"HTTP429") as error:
            location.verify_job(self.job)
        self.assertEqual(error.exception.retry_after,"120")

    def test_nested_parent_is_bound_once_per_delivery_and_rechecked_before_creation(self):
        nested=item("sub","p","Nested",folder=True,drive="dst")
        self.job.request.side_effect=[FOLDER,nested,FOLDER,ImportFailure("HTTP404"),dict(nested,id="replacement")]
        location.verify_job(self.job)
        location.verify_parent(self.job,"Nested","sub")
        location.verify_parent(self.job,"Nested","sub")
        self.assertEqual(self.job.request.call_count,2)
        self.assertIn("/drives/dst/root:/Top/Group%20%231/Nested?",self.job.request.call_args.args[1])
        with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
            location.verify_parent(self.job,"Nested","another-id")
        location.verify_job(self.job)
        progress=self.job.progress()
        progress["folders"]["Nested"]={"id":"sub","created":True}
        with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
            self.job.prepare_folder(progress,"Nested/Leaf")
        self.assertNotIn("Nested/Leaf",progress["folders"])
        self.assertFalse(any(c.args[0]=="create-library-folder" for c in self.job.request.call_args_list))

    def test_checkpoint_and_nested_folder_creation_cannot_escape_anchor(self):
        progress=self.job.progress()
        progress["folders"][""]={"id":"p","created":False}
        self.job.request.side_effect=[ImportFailure("HTTP404"),dict(id="new", name="Child")]
        self.assertTrue(self.job.prepare_folder(progress,"Child"))
        self.assertIn("/items/p/children",self.job.request.call_args.args[1])
        self.job.checkpoint(progress)
        self.assertEqual(self.job.progress()["folders"]["Child"]["id"],"new")
        progress["folders"][""]["id"]="other"
        with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
            self.job.checkpoint(progress)
        self.job.state["destfolder"]="another"
        with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
            self.job.progress()

    def test_detached_inline_import_and_publication_are_rejected_before_io(self):
        member=dict(self.job.state,job=str(uuid4()))
        package=dict(ids=["doc"],child=str(uuid4()))
        progress=dict(package=package,outcomes={"doc":{"import":member}})
        selection_scope.inline(self.job,progress)
        for key in ("destdrive","destsite","desttenant","destfolder","destpath"):
            with patch.dict(member,{key:"different"}):
                with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
                    selection_scope.inline(self.job,progress)
                with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
                    selection_scope.publication(self.job,member,{"id":"doc"})
        with patch.dict(package,{"import":dict(member,destfolder="different")}):
            with self.assertRaisesRegex(ImportFailure,"DestinationFolderChanged"):
                selection_scope.inline(self.job,progress)
        self.job.request.assert_not_called()

    def test_preview_copy_resumes_verified_import_and_publishes_only_below_the_approved_folder(self):
        state=dict(self.state,versionmode="history")
        del state["sync"]
        source=Mock()
        source.metadata.return_value={"eTag":"src-tag"}
        leaf="Notes #1.txt"
        versions=[dict(label="2.0",bytes=8),dict(label="1.0",bytes=6)]
        document=dict(id="file",path="Nested/"+leaf,etag="src-tag",versions=versions)
        frozen=dict(documents=[document],folders=[dict(id="dir",path="Nested",etag="src-tag",shell=True)])
        self.job.report("library-inventory.json",frozen)
        nested=item("sub","p","Nested",folder=True,drive="dst")
        guid=str(uuid4())
        staged=item("f","stage",leaf,drive="dst",eTag="verified",sharepointIds=dict(listItemUniqueId=guid))
        moved=dict(staged,eTag="published",parentReference=dict(id="sub",driveId="dst"))
        moves=[]
        def graph(op,url,*body,**opts):
            if op=="destination-folder":
                return nested if "Group%20%231/Nested?" in url else FOLDER
            if op=="destination-path":
                self.assertIn("/drives/dst/items/p",url)
                if "/items/p?" in url:
                    return FOLDER
                if "/items/p:/Nested?" in url:
                    return nested
                self.assertIn("/items/p:/Nested/Notes%20%231.txt?",url)
                if not moves:
                    raise ImportFailure("HTTP404")
                return moved
            if op=="read-staged-file":
                return staged
            if op=="publish-new-file":
                self.assertIn("/items/f?@microsoft.graph.conflictBehavior=fail",url)
                self.assertEqual(opts,dict(method="PATCH",etag="verified"))
                moves.append(body[0])
                return moved
            if op=="staging-folder-etag":
                return {"eTag":"folder-tag"}
            if op=="staging-folder-contents":
                return {"value":[{"id":"keep"}]}
            raise AssertionError(op)
        def delivery(phase):
            worker=LibraryJob(dict(state,phase=phase),self.job.blobs,Mock())
            worker.request=Mock(side_effect=graph)
            worker.settings=Mock(return_value=settings())
            worker.source=Mock(return_value=source)
            worker.revalidate=Mock(return_value=True)
            result=Mock()
            with patch("folder_metadata.schema",return_value={}):
                worker.step(result)
            return result.call_args
        self.assertEqual(delivery("requested").args,("preparing",))
        self.assertFalse(moves)
        progress=self.job.progress()
        child_id=progress["outcomes"]["file"]["child"]
        control=self.job.blobs.get_container_client("spmove-job-"+child_id)
        child_state=job_control.control_state(control.metadata)
        self.assertEqual(location.from_state(child_state),TARGET)
        child=DocumentImport(child_state,self.job.blobs,Mock())
        child.report("intent.json",dict(folderId="stage",name=leaf,target=dict(fileId=guid)))
        control.metadata=job_control.control_record(dict(child_state,phase="verified",destinationetag="verified"))
        final=delivery("preparing")
        self.assertEqual(final.args,("completed",))
        self.assertEqual(final.kwargs["created"],"1")
        self.assertEqual(final.kwargs["writtenbytes"],"14")
        self.assertEqual(moves,[dict(parentReference=dict(id="sub"),name=leaf)])
        self.assertIn(b"published",self.job.baseline_blob(document,"history").download_blob().readall())

    def test_location_separates_baselines_history_and_delta_but_not_the_library_lock(self):
        root={k:v for k,v in self.state.items() if k not in META}
        jobs=[self.job,LibraryJob(root,self.job.blobs,Mock()),
              LibraryJob(dict(self.state,destfolder="other",destpath="Else"),self.job.blobs,Mock())]
        self.assertEqual(len({claim_key(j.state) for j in jobs}),1)
        self.assertEqual(len({id(library_sync.cursor_blob(j)) for j in jobs}),3)
        row=dict(id="f",path="name.txt")
        self.assertEqual(len({id(j.baseline_blob(row)) for j in jobs}),3)
        self.assertEqual(len({tuple(selection_scope.pair(j.state)) for j in jobs}),3)
        self.assertEqual(len(selection_scope.pair(root)),len(selection_scope.PAIR))
        library_sync.cursor_blob(jobs[1]).upload_blob(b'{"mode":"current","link":"private"}')
        self.job.state["sync"]="changes"
        with self.assertRaisesRegex(ImportFailure,"FullSyncRequired"):
            library_sync.start(self.job)


class SinglePublication(TestCase):
    def setUp(self):
        self.job=SimpleNamespace(state=dict(destdrive="dst",destsite="site",file="Notes.txt",**META),request=Mock())
        guid=str(uuid4())
        self.intent=dict(driveId="dst",siteId="site",folderId="stage",name="Notes.txt",target=dict(fileId=guid))
        self.staged=item("f","stage","Notes.txt",drive="dst",cTag="content",sharepointIds=dict(listItemUniqueId=guid))
        self.final=dict(self.staged,parentReference=dict(id="p",driveId="dst"))

    def test_move_is_conditional_and_recovery_cannot_send_a_second_move(self):
        self.job.request.side_effect=[FOLDER,self.staged,FOLDER,ImportFailure("HTTP404"),{},self.final,FOLDER]
        staged=destination_single.locate(self.job,self.intent)
        self.assertEqual(destination_single.publish(self.job,self.intent,staged),self.final)
        move=self.job.request.call_args_list[4]
        self.assertEqual(move.kwargs,dict(method="PATCH",etag=self.staged["eTag"]))
        self.assertIn("conflictBehavior=fail",move.args[1])
        self.assertEqual(move.args[2]["parentReference"],dict(id="p"))
        self.job.request.side_effect=[FOLDER,ImportFailure("HTTP404"),self.final,FOLDER,self.final,FOLDER]
        self.assertEqual(destination_single.locate(self.job,self.intent),self.final)
        self.assertEqual(destination_single.publish(self.job,self.intent,self.final),self.final)
        self.assertEqual(sum(c.kwargs.get("method")=="PATCH" for c in self.job.request.call_args_list),1)

    def test_cleanup_refuses_replaced_moved_or_populated_staging_folders(self):
        self.job.job=str(uuid4())
        temp=item("stage","root","spmove-"+self.job.job,folder=True,drive="dst")
        temp["folder"]={"childCount":0}
        for stale in [dict(temp,id="another"),dict(temp,name="another"),dict(temp,remoteItem={}),
                      dict(temp,eTag=None),dict(temp,folder=dict(childCount=1))]:
            self.job.request.side_effect=[stale]
            self.assertTrue(staging_allocation.release_empty(self.job,"dst","stage",single=True))
        self.job.request.side_effect=[temp,dict(value=[self.staged])]
        self.assertEqual(staging_allocation.release_empty(self.job,"dst","stage",single=True),"StagingFolderNotEmpty")
        self.assertFalse(any(c.kwargs for c in self.job.request.call_args_list))
        self.job.request.side_effect=[temp,dict(value=[]),{}]
        self.assertIsNone(staging_allocation.release_empty(self.job,"dst","stage",single=True))
        self.assertEqual(self.job.request.call_args.kwargs,dict(method="DELETE",etag=temp["eTag"]))

    def test_racing_file_does_not_get_overwritten(self):
        self.job.request.side_effect=[FOLDER,dict(self.final,id="someone-else")]
        self.assertIsNone(destination_single.publish(self.job,self.intent,self.staged))
        self.assertFalse(any(c.kwargs for c in self.job.request.call_args_list))
        self.job.request.side_effect=[FOLDER,ImportFailure("HTTP404"),ImportFailure("HTTP409")]
        self.assertIsNone(destination_single.publish(self.job,self.intent,self.staged))
