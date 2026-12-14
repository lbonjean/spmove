"""Cross-feature checks with the real routes, control decisions and page storage."""
from contextlib import nullcontext
import json
from unittest.mock import Mock, patch
from uuid import uuid4

import job_control as controls
import job_gate
import job_overview
import job_worker
import library_sync as sync
import selection_profiles as profiles
import selection_scope as scope
from library_job import LibraryJob, claim_key
from overview_fixture import login, request
from selection_fixtures import FixtureDrive, OperatorFixture
from test_library_copy import settings
from test_selection_rules import choice


class SelectedLifecycleTests(OperatorFixture):
    def setUp(self):
        super().setUp()
        self.graph = FixtureDrive()
        self.runtime.return_value.metadata.side_effect = self.graph.metadata
        self.source.request.side_effect = lambda operation, url: self.graph.metadata(url)
        self.binding = dict(self.pair, sourcedrive="src", destdrive="dst")
        self.rules = [choice("projects"),choice("archive",False),choice("keep")]
        self.data = dict(self.binding, scope=dict(format=1, rules=self.rules))
        self.admin_id = str(uuid4())
        self.admin = login(self.blobs, self.admin_id, "Administrator", label="admin@example.test")
        self.other = login(self.blobs, str(uuid4()), label="other@example.test")
        self.enterContext(patch("job_worker.clients", return_value=nullcontext((self.blobs,Mock()))))
        self.enterContext(patch.object(LibraryJob,"settings",return_value=settings()))
        self.enterContext(patch("job_worker.cleanup"))

    def start(self, preview=False):
        if preview:
            response = self.call(dict(self.data,mode="history",limit=None),202,"preview")
        else:
            profile = self.call(dict(self.data,name="Private profile"),200,"save-profile")
            ref = dict(id=profile["id"],revision=profile["revision"])
            self.data["scope"]["profile"] = ref
            response = self.call(dict(self.data,sync="current"),202,"sync")
        self.key = response["job"]
        self.parent = self.blobs.get_container_client("spmove-job-"+self.key)
        self.claim = self.blobs.get_blob_client("jobs",claim_key(self.state))
        job_overview.reconcile(self.blobs,self.blobs.list_containers())

    @property
    def state(self):
        return controls.control_state(self.parent.metadata)

    def decision(self):
        return controls.load(self.blobs,self.state)

    def action(self, principal, action, status, **changes):
        data = dict(job=self.key,revision=self.decision()["revision"],key=str(uuid4()),**changes)
        code, result = request(self.blobs,principal,action,data)
        self.assertEqual(code,status,result)
        return result

    def stop(self):
        return self.action(self.admin,"stop",202)

    def test_scoped_preview_is_private_and_may_be_closed_and_archived_across_roles(self):
        self.start(preview=True)
        self.parent.set_container_metadata(controls.control_record(dict(self.state,phase="preview",itemhint="900")))
        job_overview.refresh_job(self.blobs,self.key)
        mine = request(self.blobs,self.principal)[1]
        self.assertEqual(mine["selection"],"profiles")
        self.assertEqual(request(self.blobs,self.other)[1]["total"],0)
        self.assertEqual(request(self.blobs,self.admin)[1]["total"],0)
        all_jobs = request(self.blobs,self.admin,"all-jobs")[1]
        self.assertNotIn("selection",all_jobs)
        for response in (mine,all_jobs):
            self.assertEqual(response["jobs"][0]["scopeformat"],"1")
            for private in ("itemhint","scopekey","scopedigest","scope.json","Projects","Keep.pdf"):
                self.assertNotIn(private,json.dumps(response))
        confirm = dict(job=self.key,scopeformat="1")
        self.assertEqual(request(self.blobs,self.admin,"confirm",confirm)[0],403)
        self.action(self.other,"stop",403)
        self.assertEqual(self.action(self.admin,"stop",200)["phase"],"cancelled")
        self.assertEqual(request(self.blobs,self.principal,"confirm",confirm)[0],409)
        self.assertTrue(self.action(self.principal,"archive",200,archived=True)["archived"])
        self.assertEqual(request(self.blobs,self.admin,"all-jobs")[1]["total"],0)
        self.assertEqual(request(self.blobs,self.principal,archived="true")[1]["total"],1)
        self.assertFalse(self.action(self.admin,"archive",200,archived=False)["archived"])
        self.assertEqual(request(self.blobs,self.principal)[1]["jobs"][0]["phase"],"cancelled")
        self.assertIsNone(self.claim.data)

    def test_combined_record_cannot_be_reinterpreted_as_a_whole_library(self):
        self.start()
        self.assertEqual(self.parent.metadata["phase"], "selected-v1/control-v1/requested")
        self.assertEqual(scope.control_state(self.parent.metadata)["phase"],"control-v1/requested")
        state = self.state
        bare = {k:v for k,v in state.items() if k not in scope.MARKERS}
        for change in (bare, dict(state,scopekey="a"*64),dict(state,scopedigest="d"*64)):
            with self.assertRaises(controls.Unavailable):
                controls.load(self.blobs,change)
            with self.assertRaises(controls.Unavailable):
                controls.initialize(self.blobs,change)
        for phase in ("requested","selected-v1/requested","control-v1/requested",
                      "selected-v1/control-v2/requested","selected-v1/selected-v1/requested"):
            with self.assertRaises(controls.Unavailable):
                controls.control_state(dict(self.parent.metadata,phase=phase))
        self.parent.set_container_metadata(controls.control_record(bare))
        with patch.object(LibraryJob,"step") as run:
            self.assertFalse(job_worker.should_dispatch(self.blobs,self.parent.metadata))
            job_worker.run_job(self.key)
            run.assert_not_called()
        job_overview.reconcile(self.blobs,self.blobs.list_containers())
        self.assertEqual(request(self.blobs,self.principal)[1]["total"],0)
        self.assertIsNotNone(self.claim.data)

    def test_paused_profile_respects_an_accepted_stop_without_issuing_work(self):
        self.start()
        self.blobs.get_container_client("spmove-ui").metadata.update(policy=json.dumps(dict(self.policy,selection="paused")))
        self.assertFalse(job_worker.should_dispatch(self.blobs,self.parent.metadata))
        with patch.object(LibraryJob,"step") as run,patch.object(LibraryJob,"source") as source:
            job_worker.run_job(self.key)
            self.stop()
            self.assertTrue(job_worker.should_dispatch(self.blobs,self.parent.metadata))
            job_worker.run_job(self.key)
            job_worker.run_job(self.key)
            run.assert_not_called()
            source.assert_not_called()
        self.assertEqual(self.decision()["status"],"stopped")
        self.assertEqual(self.state["checkpoint"],"retained")
        self.assertIsNone(self.claim.data)
        self.assertTrue(all(b.data is None for (_,name),b in self.blobs.blobs.items() if "selection-checkpoints/" in name))

    def prepare_finish(self):
        self.start()
        job = LibraryJob(self.state,self.blobs,Mock())
        job.source = Mock(return_value=self.graph)
        job.guard = Mock()
        job.guard.job_gate = job_gate.Gate(self.blobs,job.state)
        url = self.graph.base+"/root/delta"
        self.graph.pages[url+"?token=latest"] = {"value":[],"@odata.deltaLink":url+"?token=start"}
        self.graph.pages[url] = {"value":[dict(id=k) for k in self.graph.items],"@odata.deltaLink":url+"?token=end"}
        progress = job.progress()
        progress.update(sync=sync.start(job),inline=True,outcomes={},folders={"":{"id":"root"}})
        sync.resolve_page(job,progress["sync"],progress)
        batch = progress.pop("batch")
        self.assertCountEqual([row["id"] for row in batch["documents"]],["doc","keep"])
        progress["sync"].update(end=batch["end"],page=1,created=2,writtenbytes=6)
        job.checkpoint(progress)
        self.checkpoint = profiles.checkpoint_blob(self.blobs,self.state,job.scope_profile,"current")
        self.parent.set_container_metadata(controls.control_record(dict(self.state,phase="preparing")))
        self.enterContext(patch.object(LibraryJob,"source",return_value=self.graph))
        self.enterContext(patch.object(LibraryJob,"request",side_effect=AssertionError("unexpected live call")))

    def test_stop_at_final_profile_check_prevents_delta_publication(self):
        self.prepare_finish()
        original = profiles.catalog
        def stop_then_read(*args):
            self.stop()
            return original(*args)
        with patch.object(profiles,"catalog",side_effect=stop_then_read) as last:
            job_worker.run_job(self.key)
            last.assert_called_once()
        self.assertEqual(self.decision()["status"],"stopped")
        self.assertEqual(self.state["checkpoint"],"retained")
        self.assertIsNone(self.checkpoint.data)
        self.assertIsNone(self.claim.data)

    def test_committed_profile_promotion_survives_lost_ack_and_later_stop(self):
        self.prepare_finish()
        original = self.checkpoint.upload_blob
        def lost(*args,**kwargs):
            self.assertEqual(self.decision()["status"],"completing")
            self.assertFalse(self.action(self.admin,"stop",200)["archived"])
            self.assertIsNone(self.decision()["stop"])
            original(*args,**kwargs)
            raise TimeoutError
        with patch.object(self.checkpoint,"upload_blob",side_effect=lost), self.assertRaises(TimeoutError):
            job_worker.run_job(self.key)
        self.assertEqual(self.decision()["status"],"completing")
        with patch.object(LibraryJob,"step",side_effect=AssertionError("no second traversal")):
            job_worker.run_job(self.key)
        self.assertEqual(self.decision()["status"],"final")
        self.assertEqual(self.state["phase"],"completed")
        self.assertEqual(self.state["checkpoint"],"saved")
        self.assertEqual(self.checkpoint.etag,1)
        self.assertIsNone(self.claim.data)
        self.assertFalse(any("library-delta/" in name for _,name in self.blobs.blobs))


    def test_committed_checkpoint_is_recognized_after_terminal_metadata_before_release(self):
        self.prepare_finish()
        with patch.object(self.claim,"delete_blob",side_effect=TimeoutError), self.assertRaises(TimeoutError):
            job_worker.run_job(self.key)
        self.assertEqual(self.state["phase"],"completed")
        self.assertEqual(self.state["checkpoint"],"saved")
        self.assertEqual(self.decision()["status"],"completing")
        with patch.object(LibraryJob,"step",side_effect=AssertionError("no second traversal")):
            job_worker.run_job(self.key)
        self.assertIsNone(self.claim.data)
        self.assertEqual(self.decision()["status"],"final")
        self.assertEqual(self.checkpoint.etag,1)
        self.assertEqual(self.state["checkpoint"],"saved")
