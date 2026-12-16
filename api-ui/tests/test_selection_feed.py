from contextlib import nullcontext
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceModifiedError

import library_sync as sync
from library_job import LibraryJob, release_destination
from selection_fixtures import FixtureDrive, OperatorFixture, item
from selection_membership import pages
from selection_pages import read
import selection_profiles as profiles
import selection_scope as scope
import job_control
from test_library_copy import settings
from test_selection_rules import choice
from document_import import ImportFailure


class FeedTests(OperatorFixture):
    """Run real operator validation, enumeration, filtering, result and checkpoint code."""
    def setUp(self):
        super().setUp()
        self.graph = FixtureDrive()
        self.source.request.side_effect = lambda operation,url:self.graph.metadata(url)
        self.runtime.return_value.metadata.side_effect = self.graph.metadata
        self.blobs.list_containers = Mock(return_value=[])
        self.binding = dict(self.pair,sourcedrive="src",destdrive="dst")
        self.base = self.graph.base+"/root/delta"
        self.latest = self.base+"?token=latest"
        self.point = self.base+"?token=start"
        self.tail = self.base+"?token=after"
        self.next = self.base+"?page=2"
        self.graph.pages[self.latest] = self.delta([],self.point)
        self.rules = [choice("projects"),choice("archive",False),choice("keep"),choice("empty")]
        self.profile = self.create(self.rules)
        self.copies = []
        self.destination = {}
        self.audit = []
        self.start = patch("library_package.start",return_value=False)
        for context in (self.start,patch("folder_metadata.schema",return_value={}),
                        patch("folder_metadata.snapshot",return_value={}),patch("history_packages.plan",return_value=False)):
            context.start()
            self.addCleanup(context.stop)

    def delta(self, ids, link=None, *, following=False):
        rows = [dict(id=key) if isinstance(key,str) else key for key in ids]
        return {"value":rows,"@odata.nextLink" if following else "@odata.deltaLink":link or self.tail}

    def create(self, rules, name="Projects"):
        return self.call(dict(self.binding,name=name,scope=dict(format=1,rules=rules)),action="save-profile")

    def reopen(self, profile=None):
        return self.call(dict(self.binding,id=(profile or self.profile)["id"]),action="profile")

    def submit(self, run="current", profile=None, *, mode="current", status=202):
        selected = profile or self.profile
        reference = dict(id=selected["id"],revision=selected["revision"])
        if run=="changes":
            reference.update(mode=mode)
        data = dict(self.binding,sync=run,scope=dict(format=1,rules=selected["rules"],profile=reference))
        with patch("library_job.LibraryJob.settings",return_value=settings()):
            result = self.call(data,status,"sync")
        if status!=202:
            return result
        state = job_control.control_state(self.blobs.get_container_client("spmove-job-"+result["job"]).metadata)
        return self.worker(state)

    def worker(self, state):
        job = LibraryJob(state,self.blobs,Mock())
        job.guard = Mock()
        job.settings = Mock(return_value=settings())
        job.source = Mock(return_value=self.graph)
        job.optional_item = Mock(side_effect=lambda path:dict(id=path or "root",folder={}))
        job.request = Mock(side_effect=AssertionError("unexpected destination request"))
        job.process_document = Mock(side_effect=self.process)
        return job

    def process(self, row, progress):
        self.copies.append((row["id"],row["path"],row["etag"]))
        self.destination[row["path"]] = row["etag"]
        progress["outcomes"][row["id"]] = dict(outcome="created",written=3)

    def execute(self, job):
        def save(phase,**fields):
            self.audit.append((phase,fields))
            if phase=="completed":
                release_destination(job.blobs,job.state)
        job.step(save)
        self.assertEqual(self.audit[-1][0],"completed")
        return self.audit[-1][1]

    def checkpoint(self, job):
        return profiles.checkpoint(job.blobs,job.state,job.scope_profile,job.state["versionmode"])[0]

    def baseline(self, extra=()):
        self.graph.pages[self.base] = self.delta([*self.graph.items,*extra])
        job = self.submit()
        self.assertEqual(self.execute(job)["checkpoint"],"saved")
        self.copies.clear()
        return job

    def test_initial_delta_streams_eligible_files_and_keeps_the_earlier_change_point(self):
        self.graph.items["late"] = item("late","projects","Later.docx")
        self.graph.pages[self.base] = self.delta(["root","projects","doc","archive","other"],self.next,following=True)
        self.graph.pages[self.next] = self.delta(["doc","late","empty","keep","omit"])
        job = self.submit("history")
        def copy(row,progress):
            self.process(row,progress)
            if row["id"]=="doc":
                self.assertNotIn(self.next,self.graph.reads)
                self.graph.items["doc"]["eTag"] = "newer"
                self.graph.items["new"] = item("new","projects","New.docx")
                self.graph.items["hidden"] = item("hidden","archive","Hidden.docx")
        job.process_document.side_effect = copy
        with patch("selection_membership.CHUNK",2):
            finished = self.execute(job)
        self.assertEqual(finished["checkpoint"],"saved")
        self.assertEqual([url for url in self.graph.reads if "/delta" in url],[self.latest,self.base,self.next])
        self.assertEqual(self.graph.listed,[])
        self.assertEqual([event[0] for event in self.copies],["doc","late","keep"])
        self.assertCountEqual(self.graph.versioned,["doc","late","keep"])
        self.assertEqual(self.destination["Projects/Read  me.md"],"tag-doc")
        saved = self.checkpoint(job)
        self.assertEqual(saved["link"],self.point)
        manifest = read(job,"members",saved["members"])
        self.assertGreater(len(manifest["pages"]),1)
        selected = pages(job,job,saved["members"],"root")
        self.assertEqual(set(selected),{"doc","late","keep","projects","empty"})
        self.assertEqual(selected["keep"]["parent"],"archive")
        self.assertEqual(self.reopen()["eligible"],["history"])
        self.assertNotIn("graph.microsoft",str(job.progress()))
        self.assertNotIn("graph.microsoft",str(self.audit))
        self.assertFalse(any("library-delta" in path for _,path in self.blobs.blobs))
        self.graph.pages[self.point] = self.delta(["doc","new","hidden","omit","other"])
        self.copies.clear()
        self.graph.versioned.clear()
        self.submit("changes",mode="current",status=409)
        changes = self.submit("changes",mode="history")
        self.assertEqual(self.execute(changes)["checkpoint"],"saved")
        self.assertEqual([event[0] for event in self.copies],["doc","new"])
        self.assertCountEqual(self.graph.versioned,["doc","new"])
        self.assertEqual(self.destination["Projects/Read  me.md"],"newer")
        self.assertEqual(self.checkpoint(changes)["link"],self.tail)

    def test_resume_replays_only_committed_work_and_deduplicates_shifting_pages(self):
        self.graph.pages[self.base] = self.delta(["projects","doc","other"],self.next,following=True)
        self.graph.pages[self.next] = self.delta(["doc","archive","omit","empty","keep"])
        job = self.submit()
        progress = job.progress()
        progress.update(sync=sync.start(job),inline=True,outcomes={},folders={"":{"id":"root"}})
        with patch("selection_membership.CHUNK",1):
            sync.resolve_page(job,progress["sync"],progress)
        self.assertNotIn(self.next,self.graph.reads)
        resumed = self.worker(dict(job.state,phase="preparing"))
        self.assertEqual(self.execute(resumed)["checkpoint"],"saved")
        self.assertEqual([key for key,_,_ in self.copies],["doc","keep"])
        self.assertEqual(self.graph.reads.count(self.latest),1)
        self.assertEqual(self.graph.reads.count(self.base),1)
        self.assertTrue(sync.promote(resumed,resumed.progress()["sync"]))

    def test_large_baseline_uses_validated_parent_hints_only_for_unrelated_files(self):
        unrelated = [item("other"+str(i),"archive","Outside "+str(i),**{"@microsoft.graph.downloadUrl":"private-link"})
                     for i in range(205)]
        self.graph.pages[self.base] = self.delta([*unrelated,*self.graph.items.values()])
        job = self.submit()
        self.graph.reads.clear()
        self.assertEqual(self.execute(job)["checkpoint"],"saved")
        self.assertFalse(any("/items/other0?" in url for url in self.graph.reads))
        self.assertEqual([event[0] for event in self.copies],["keep","doc"])
        self.assertFalse(any(b"private-link" in (blob.data or b"") for blob in self.blobs.blobs.values()))
        self.assertEqual(job.progress()["sync"]["page"],3)
        # A rule is verified at delivery, when observed, and at promotion.
        # Unrelated chunks must not reread every explicit rule.
        self.assertEqual(sum("/items/keep?" in url for url in self.graph.reads),3)
        self.assertEqual(sum("/scope/events/" in path for _,path in self.blobs.blobs),2)

    def test_collection_pages_open_no_history_readers_and_skip_redundant_event_storage(self):
        import graph_metadata
        self.graph.pages[self.base] = self.delta([],self.next,following=True)
        self.graph.pages[self.next] = self.delta(list(self.graph.items))
        job = self.submit("history")
        with patch("selection_pages.graph_metadata") as metadata:
            metadata.readers.side_effect = graph_metadata.readers
            self.assertEqual(self.execute(job)["checkpoint"],"saved")
            self.assertEqual(metadata.readers.call_count,1)
        self.assertFalse(any("/scope/events/" in path for _,path in self.blobs.blobs))
        self.assertCountEqual(self.graph.versioned,["keep","doc"])

    def test_missing_membership_page_requires_a_new_profile_baseline(self):
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        first = read(baseline,"members",saved["members"])["pages"][0]
        self.blobs.get_blob_client("jobs",baseline.job+"/scope/member-page/"+first+".json").data = None
        job = self.submit("changes")
        with self.assertRaisesRegex(ImportFailure,"SelectionBaselineRequired"):
            job.step(Mock())
        self.assertEqual(self.copies,[])
        self.assertFalse(self.reopen()["eligible"])
        self.assertNotIn(self.point,self.graph.reads)

    def test_incomplete_or_looping_baseline_is_never_eligible(self):
        self.graph.pages[self.base] = self.delta(["doc","projects","other"])
        job = self.submit()
        with self.assertRaisesRegex(ImportFailure,"SelectionBaselineRequired"):
            job.step(Mock())
        self.assertFalse(self.reopen()["eligible"])
        self.graph.pages[self.base] = self.delta(["other"],self.next,following=True)
        self.graph.pages[self.next] = self.delta(["other"],self.next,following=True)
        with self.assertRaisesRegex(ImportFailure,"IncompleteDelta"):
            job.step(Mock())
        self.assertFalse(self.reopen()["eligible"])
        self.assertEqual(self.copies,[])

    def test_selected_lookahead_keeps_the_same_starting_point_and_membership(self):
        import pipeline_buffer
        self.graph.pages[self.base] = self.delta(["projects","doc","other"],self.next,following=True)
        self.graph.pages[self.next] = self.delta(["doc","archive","omit","empty","keep"])
        job = self.submit()
        progress = job.progress()
        progress.update(sync=sync.start(job),inline=True,outcomes={},folders={"":{"id":"root"}})
        sync.resolve_page(job,progress["sync"],progress)
        self.assertTrue(pipeline_buffer.extend(job,progress))
        combined = job.progress()["batch"]
        self.assertEqual([row["id"] for row in combined["documents"]],["doc","keep"])
        self.assertIn("end",combined)
        self.assertNotIn("next",combined)
        self.assertFalse(self.reopen()["eligible"])
        resumed = self.worker(dict(job.state,phase="preparing"))
        self.assertEqual(self.execute(resumed)["checkpoint"],"saved")
        self.assertEqual(self.checkpoint(resumed)["link"],self.point)
        self.assertEqual(self.graph.reads.count(self.latest),1)

    def test_rejects_malformed_start_points_and_foreign_delta_continuations(self):
        job = self.submit()
        self.graph.pages[self.base] = self.delta(list(self.graph.items))
        for data in (self.delta(["doc"],self.point),self.delta([],self.point,following=True),
                     self.delta([],self.latest),self.delta([],self.latest+"&track=true"),
                     self.delta([],self.base+"?%74oken=%6catest"),self.delta([],self.base+"(token='latest')"),
                     self.delta([],self.point.replace("/src/","/other/")),
                     self.delta([],self.base+"(token='valid')/children?page=2")):
            self.graph.pages[self.latest] = data
            with self.assertRaises(ImportFailure):
                job.step(Mock())
        self.assertFalse(self.reopen()["eligible"])
        self.assertEqual(self.copies,[])

    def test_first_changes_revisits_a_branch_that_moved_during_the_baseline_without_child_events(self):
        items = self.graph.items
        items.update(branch=item("branch","root","Incoming",True),leaf=item("leaf","branch","Leaf.docx"))
        self.graph.pages[self.base] = self.delta(["branch","leaf","projects","doc","archive","keep","empty"],
                                                 self.next,following=True)
        self.graph.pages[self.next] = self.delta(["branch"])
        baseline = self.submit()
        def copy(row,progress):
            self.process(row,progress)
            items["branch"]["parentReference"]["id"] = "projects"
        baseline.process_document.side_effect = copy
        self.assertEqual(self.execute(baseline)["checkpoint"],"saved")
        selected = pages(baseline,baseline,self.checkpoint(baseline)["members"],"root")
        self.assertIn("branch",selected)
        self.assertNotIn("leaf",selected)
        self.copies.clear()
        self.graph.pages[self.point] = self.delta(["branch"])
        changes = self.submit("changes")
        self.assertEqual(self.execute(changes)["checkpoint"],"saved")
        self.assertEqual(self.copies,[("leaf","Projects/Incoming/Leaf.docx","tag-leaf")])
        self.assertEqual(self.graph.listed,["branch"])
        self.copies.clear()
        self.graph.pages[self.tail] = self.delta(["branch"],self.base+"?token=further")
        self.assertEqual(self.execute(self.submit("changes"))["checkpoint"],"saved")
        self.assertEqual(self.graph.listed,["branch"])
        self.assertFalse(self.copies)

    def test_conflicting_live_branch_and_deleted_child_observations_retain_the_change_point(self):
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        self.graph.items.update(branch=item("branch","projects","Incoming",True),
                                leaf=item("leaf","branch","Leaf.docx"))
        removed = dict(id="leaf",deleted={})
        for first,last in ((removed,"branch"),("branch",removed)):
            self.graph.pages[self.point] = self.delta([first],self.next,following=True)
            self.graph.pages[self.next] = self.delta([last])
            job = self.submit("changes")
            with self.subTest(first=first),self.assertRaisesRegex(ImportFailure,"SelectionReviewRequired"):
                job.step(Mock())
            self.assertEqual(self.checkpoint(baseline),saved)
            release_destination(job.blobs,job.state)

    def test_move_into_and_out_of_selection_reconciles_unreported_descendants(self):
        items = self.graph.items
        items.update(branch=item("branch","root","Incoming",True),nested=item("nested","branch","Nested",True),
                     leaf=item("leaf","nested","Leaf.docx"),empty2=item("empty2","branch","Also empty",True))
        earlier = self.baseline()
        self.assertNotIn("branch",pages(earlier,earlier,self.checkpoint(earlier)["members"],"root"))
        items["branch"]["parentReference"]["id"] = "projects"
        self.graph.pages[self.point] = self.delta(["branch","branch"])
        job = self.submit("changes")
        self.assertEqual(self.execute(job)["checkpoint"],"saved")
        self.assertEqual(self.copies,[("leaf","Projects/Incoming/Nested/Leaf.docx","tag-leaf")])
        self.assertCountEqual(self.graph.listed,["branch","nested","empty2"])
        membership = pages(job,job,self.checkpoint(job)["members"],"root")
        self.assertEqual(membership["leaf"]["parent"],"nested")
        self.assertEqual(membership["empty2"]["parent"],"branch")
        saved = self.destination.copy()
        self.copies.clear()
        self.graph.listed.clear()
        items["branch"]["parentReference"]["id"] = "archive"
        self.graph.pages[self.tail] = self.delta(["branch",dict(id="unknown",deleted={})],self.base+"?token=gone")
        out = self.submit("changes")
        result = self.execute(out)
        self.assertEqual(result["deleted"],"4")
        self.assertEqual(result["created"],"0")
        self.assertEqual(self.graph.listed,[])
        self.assertEqual(self.copies,[])
        self.assertEqual(self.destination,saved)
        for key in ("leaf","nested","branch","empty2"):
            self.assertNotIn(key,pages(out,out,self.checkpoint(out)["members"],"root"))

    def test_last_event_wins_across_pages_and_only_known_departures_are_counted(self):
        self.baseline()
        saved = self.destination.copy()
        del self.graph.items["doc"]
        self.graph.items["new"] = item("new","projects","New.docx")
        self.graph.pages[self.point] = self.delta(["doc",dict(id="new",deleted={}),"other"],self.next,following=True)
        self.graph.pages[self.next] = self.delta([dict(id="doc",deleted={}),"new","new",dict(id="other",deleted={})])
        self.graph.reads.clear()
        changes = self.submit("changes")
        result = self.execute(changes)
        self.assertEqual(result["deleted"],"1")
        self.assertEqual(result["created"],"1")
        self.assertEqual(self.copies,[("new","Projects/New.docx","tag-new")])
        self.assertEqual(self.destination,{**saved,"Projects/New.docx":"tag-new"})
        self.assertFalse(any("/items/doc?" in url for url in self.graph.reads))
        self.assertNotIn("doc",pages(changes,changes,self.checkpoint(changes)["members"],"root"))

    def test_changed_explicit_exclusion_or_ambiguous_parent_blocks_promotion(self):
        baseline = self.baseline()
        before = self.checkpoint(baseline)
        job = self.submit("changes")
        with patch.dict(self.graph.items["archive"],name="Moved"):
            with self.assertRaisesRegex(ImportFailure,"SelectionReviewRequired"):
                job.step(Mock())
        self.graph.items["orphan"] = item("orphan","missing")
        self.graph.pages[self.point] = self.delta(["orphan"])
        with self.assertRaisesRegex(ImportFailure,"SelectionReviewRequired"):
            job.step(Mock())
        self.assertEqual(self.copies,[])
        self.assertEqual(before,self.checkpoint(baseline))

    def test_expired_link_preserves_prior_evidence_and_offers_new_selective_baseline(self):
        from job_worker import run_job
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        self.graph.pages[self.point] = HTTPError(self.point,410,"",{},None)
        job = self.submit("changes")
        with patch("job_worker.clients",return_value=nullcontext((job.blobs,job.credential))), \
                patch.object(LibraryJob,"source",return_value=self.graph), \
                patch.object(LibraryJob,"optional_item",return_value={"id":"root","folder":{}}), \
                patch.object(LibraryJob,"settings",return_value=settings()):
            run_job(job.job)
        failure = job_control.control_state(job.blobs.get_container_client("spmove-job-"+job.job).metadata)
        self.assertEqual((failure["phase"],failure["error"]),("failed","SelectionBaselineRequired"))
        self.assertFalse(self.reopen()["eligible"])
        self.submit("changes",status=409)
        blob = profiles.checkpoint_blob(job.blobs,job.state,baseline.scope_profile,"current")
        self.assertEqual(profiles.download(blob)[0],saved)
        self.assertEqual(self.copies,[])
        self.assertEqual(self.graph.reads.count(self.base),1)
        self.graph.pages[self.latest] = self.delta([],self.base+"?token=refreshed")
        new = self.submit()
        self.assertEqual(self.execute(new)["checkpoint"],"saved")
        self.assertEqual(self.reopen()["eligible"],["current"])

    def test_uncertain_work_never_frees_a_destination_on_lookup_failure(self):
        job = self.submit()
        self.assertTrue(scope.retry_safe(job))
        for values in (dict(pipeline=[{"child":"held"}]),dict(package=dict(ids=["doc"])),
                       dict(outcomes=dict(doc={"publishing":True})),
                       dict(outcomes=dict(doc={"import":{"phase":"submitted"}})),
                       dict(sync={"withheldImports":{"unresolved":True}})):
            job.checkpoint(dict(values,scopedigest=job.state["scopedigest"]))
            self.assertFalse(scope.retry_safe(job))

    def test_only_a_complete_unambiguous_result_can_publish_the_link_and_membership(self):
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        self.graph.pages[self.point] = self.delta(["doc"])
        job = self.submit("changes")
        with patch.object(sync,"promote",return_value=False):
            self.execute(job)
        cursor = job.progress()["sync"]
        for phase in ("cancelled","failed","indeterminate","preview","stopped"):
            with patch.dict(job.state,phase=phase):
                self.assertFalse(sync.promote(job,cursor))
        for changed in (dict(failed=1),dict(conflicted=1),dict(blockedfolders=1),dict(created=0),
                        dict(withheldImports={"a":{}}),dict(withheldDispatches={"b":{}}),dict(end="")):
            self.assertFalse(sync.promote(job,dict(cursor,**changed)))
        from inventory_cancel import InventoryCancelled
        job.guard.side_effect = InventoryCancelled
        with self.assertRaises(InventoryCancelled):
            sync.promote(job,cursor)
        job.guard.side_effect = None
        self.assertEqual(self.checkpoint(baseline),saved)
        state = read(job,"cursor",cursor["end"])
        first = read(job,"members",state["members"])["pages"][0]
        self.blobs.get_blob_client("jobs",job.job+"/scope/member-page/"+first+".json").data = b"[]"
        with self.assertRaisesRegex(ImportFailure,"SelectionBaselineRequired"):
            sync.promote(job,cursor)
        self.assertEqual(self.checkpoint(baseline),saved)

    def test_conflict_failure_and_uncertain_import_leave_the_previous_checkpoint(self):
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        self.graph.pages[self.point] = self.delta(["doc"])
        for outcome in ("conflicted","failed","indeterminate"):
            with self.subTest(outcome=outcome):
                job = self.submit("changes")
                def process(row,progress):
                    progress["outcomes"][row["id"]] = dict(outcome=outcome,reason="ChildImportUncertain")
                job.process_document.side_effect = process
                if outcome=="indeterminate":
                    save = Mock()
                    job.step(save)
                    self.assertEqual(save.call_args.args,("indeterminate",))
                else:
                    self.assertEqual(self.execute(job)["checkpoint"],"retained")
                self.assertEqual(self.checkpoint(baseline),saved)

    def test_rename_keeps_tracking_but_a_new_revision_cannot_be_advanced_by_a_running_job(self):
        baseline = self.baseline()
        renamed = self.call(dict(self.binding,name="New name",id=self.profile["id"],edit=self.profile["edit"],
                                 scope=dict(format=1,rules=self.rules)),action="save-profile")
        self.assertEqual(renamed["revision"],1)
        self.assertEqual(renamed["eligible"],["current"])
        existing = self.checkpoint(baseline)
        self.graph.pages[self.point] = self.delta(["doc","other"])
        running = self.submit("changes",renamed)
        changed = self.call(dict(self.binding,name=renamed["name"],id=renamed["id"],edit=renamed["edit"],
                                 scope=dict(format=1,rules=[choice("other")])),action="save-profile")
        self.assertEqual(changed["revision"],2)
        self.assertFalse(changed["eligible"])
        self.assertEqual(self.execute(running)["checkpoint"],"retained")
        self.assertEqual([x[0] for x in self.copies],["doc"])
        self.assertEqual(self.checkpoint(baseline),existing)
        self.submit("changes",changed,status=409)

    def test_a_racing_write_cannot_replace_the_successful_checkpoint(self):
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        self.graph.pages[self.point] = self.delta(["doc"])
        job = self.submit("changes")
        with patch.object(sync,"promote",return_value=False):
            self.execute(job)
        cursor = job.progress()["sync"]
        blob = profiles.checkpoint_blob(job.blobs,job.state,job.scope_profile,"current")
        with patch.object(blob,"upload_blob",side_effect=ResourceModifiedError("race")) as upload:
            with self.assertRaisesRegex(ImportFailure,"DeltaCheckpointChanged"):
                sync.promote(job,cursor)
            self.assertEqual(upload.call_args.kwargs["etag"],blob.etag)
            self.assertEqual(upload.call_args.kwargs["match_condition"],MatchConditions.IfNotModified)
        self.assertEqual(self.checkpoint(baseline),saved)
        other = dict(saved,link=self.base+"?token=concurrent")
        profiles.write(blob,other,blob.etag,"DeltaCheckpointChanged")
        with self.assertRaisesRegex(ImportFailure,"DeltaCheckpointChanged"):
            sync.promote(job,cursor)
        self.assertEqual(self.checkpoint(baseline),other)

    def test_new_copy_reuses_folders_without_consuming_or_replacing_profile_checkpoint(self):
        self.profile = self.create([choice("projects"), choice("empty")], "Folders")
        baseline = self.baseline()
        previous = self.checkpoint(baseline)
        self.graph.reads.clear()
        ref = dict(id=self.profile["id"], revision=self.profile["revision"])
        rules = [*self.profile["rules"], choice("archive")]
        data = dict(self.binding, sync="current", copyflow="folders",
                    scope=dict(format=1, rules=rules, profile=ref))
        with patch.object(LibraryJob, "settings", return_value=settings()):
            key = self.call(data, 202, "sync")["job"]
        state = job_control.control_state(self.blobs.get_container_client("spmove-job-"+key).metadata)
        with patch("selection_feed.start", side_effect=AssertionError), patch("library_sync.promote", side_effect=AssertionError):
            fields = self.execute(self.worker(state))
        self.assertCountEqual([row[0] for row in self.copies], ["doc", "keep", "omit"])
        self.assertIn("empty", self.graph.listed)
        self.assertEqual(fields["checkpoint"], "")
        self.assertEqual(fields["writtenbytes"], "9")
        self.assertEqual(self.checkpoint(baseline), previous)
        self.assertNotIn(self.latest, self.graph.reads)

    def test_preview_and_one_off_copy_never_promote_the_profile(self):
        baseline = self.baseline()
        saved = self.checkpoint(baseline)
        ref = dict(id=self.profile["id"],revision=1)
        preview = dict(self.binding,mode="current",limit=1,scope=dict(format=1,rules=self.rules,profile=ref))
        key = self.call(preview,202,"preview")["job"]
        inspect = self.worker(job_control.control_state(self.blobs.get_container_client("spmove-job-"+key).metadata))
        report = Mock()
        inspect.step(report)
        self.assertEqual(report.call_args.args,("preview",))
        self.assertEqual(self.checkpoint(baseline),saved)
        data = dict(self.binding,sync="current",scope=dict(format=1,rules=self.rules))
        with patch("library_job.LibraryJob.settings",return_value=settings()):
            key = self.call(data,202,"sync")["job"]
        single = self.worker(job_control.control_state(self.blobs.get_container_client("spmove-job-"+key).metadata))
        self.assertEqual(self.execute(single)["checkpoint"],"")
        self.assertEqual(self.checkpoint(baseline),saved)
        self.assertEqual(self.graph.reads.count(self.latest),1)

    def test_two_profiles_two_version_policies_and_one_whole_library_advance_independently(self):
        alpha = self.baseline()
        whole = self.worker(dict({k:v for k,v in alpha.state.items() if k not in scope.MARKERS},job=str(uuid4())))
        whole_cursor = sync.start(whole)
        whole_cursor["end"] = self.base+"?token=whole"
        self.assertTrue(sync.promote(whole,whole_cursor))
        entire = sync.cursor_blob(whole).download_blob().readall()
        beta = self.create([choice("other")],"Other")
        self.assertEqual(self.reopen(beta)["eligible"],[])
        self.submit("changes",beta,status=409)
        self.graph.pages[self.latest] = self.delta([],self.base+"?token=beta")
        second = self.submit(profile=beta)
        self.assertEqual(self.execute(second)["checkpoint"],"saved")
        self.assertEqual([event[0] for event in self.copies],["other"])
        self.graph.pages[self.latest] = self.delta([],self.base+"?token=historical")
        history = self.submit("history")
        self.assertEqual(self.execute(history)["checkpoint"],"saved")
        self.assertEqual(self.reopen()["eligible"],["current","history"])
        self.assertEqual(self.reopen(beta)["eligible"],["current"])
        before_history,before_beta = self.checkpoint(history),self.checkpoint(second)
        old_dest = self.destination.copy()
        self.copies.clear()
        self.graph.items["added"] = item("added","projects","Added.docx")
        del self.graph.items["doc"]
        self.graph.pages[self.point] = self.delta(["added","other",dict(id="doc",deleted={})])
        incremental = self.submit("changes")
        summary = self.execute(incremental)
        self.assertEqual((summary["created"],summary["deleted"]),("1","1"))
        self.assertEqual([event[0] for event in self.copies],["added"])
        self.assertEqual(self.destination,{**old_dest,"Projects/Added.docx":"tag-added"})
        self.assertEqual(self.checkpoint(incremental)["link"],self.tail)
        self.assertEqual(self.checkpoint(second),before_beta)
        self.assertEqual(self.checkpoint(history),before_history)
        self.assertEqual(sync.cursor_blob(whole).download_blob().readall(),entire)
        self.assertTrue(all(c.args[0]=="selection" and len(c.args)==2 for c in self.source.request.call_args_list))
        self.grant.assert_not_called()
