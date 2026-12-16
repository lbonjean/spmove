from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from inventory_cancel import request_stop
from job_worker import ACTIVE, run_job
from library_job import LibraryJob, claim_destination
from selection_fixtures import OperatorFixture
from test_selection_rules import choice, fixture_items
from test_library_copy import settings
from document_import import ImportFailure
import selection_scope as scope
import job_control


class ScopeTests(OperatorFixture):
    def setUp(self):
        super().setUp()
        self.items = fixture_items()
        self.metadata = lambda url:self.items[url.partition("?")[0].split("/")[-1]]
        self.source.request.side_effect = lambda operation,url:self.metadata(url)
        self.runtime.return_value.metadata.side_effect = self.metadata
        self.rules = [choice("projects"),choice("archive",False),choice("keep")]
        self.data = dict(self.pair, sourcedrive="src",destdrive="dst",mode="history",limit=2,
                         scope=dict(format=1,rules=self.rules))

    def submit(self):
        key = self.call(self.data,202,"preview")["job"]
        self.control = self.blobs.get_container_client("spmove-job-"+key)
        self.snapshot = self.blobs.get_blob_client("jobs",key+"/scope.json")
        self.state = job_control.control_state(self.control.metadata)
        self.job = LibraryJob(self.state,self.blobs,Mock())
        self.job.source = Mock(return_value=self.runtime.return_value)
        return key

    def test_api_writes_a_versioned_job_snapshot_before_dispatch_and_protects_it(self):
        create = self.blobs.create_container
        def verify(name,metadata):
            job = LibraryJob(job_control.control_state(metadata),self.blobs,Mock())
            self.assertEqual(job.saved("scope.json")["rules"],self.rules)
            self.assertEqual(scope.load(job).rules,self.rules)
            self.assertEqual(job.saved("selection.json"),self.pair)
            create(name,metadata)
        with patch.object(self.blobs,"create_container",side_effect=verify):
            key = self.submit()
        self.assertNotIn(self.control.metadata["phase"],ACTIVE)
        self.assertNotIn("itemhint",self.state)
        self.assertEqual(self.state["phase"],"inventory-requested")
        self.assertNotIn("Projects",json.dumps(self.state))
        self.assertEqual(self.snapshot.etag,1)
        self.assertEqual(scope.load(self.job,verify=True).rules,self.rules)
        self.rules.clear()
        self.assertEqual(len(scope.load(self.job).rules),3)
        self.assertEqual(request_stop(self.blobs,self.account,dict(job=key)),dict(job=key))

    def test_missing_corrupt_foreign_and_unsupported_snapshots_are_not_legacy_jobs(self):
        self.submit()
        original = json.loads(self.snapshot.data)
        for value in (None,b"invalid",b"[]",json.dumps(dict(original,format=2)).encode(),
                      json.dumps(dict(original,rules=[choice("root")])).encode()):
            self.snapshot.data = value
            with self.assertRaises(ImportFailure), patch.object(self.job,"preview") as preview:
                self.job.step(Mock())
            preview.assert_not_called()
        self.snapshot.data = json.dumps(original).encode()
        for change in (dict(submitter="else"),dict(instance="else"),dict(destdrive="else"),dict(sourcesite="else"),
                       dict(versionmode="current"),dict(scopeformat="2"),dict(scopekey="0"*64),
                       dict(limit="99"),dict(scopedigest="0"*64)):
            with patch.dict(self.job.state,change),self.assertRaises(ImportFailure):
                scope.load(self.job)
        progress = self.job.progress()
        progress.pop("scopedigest")
        with self.assertRaises(ImportFailure):
            self.job.checkpoint(progress)

    def test_active_delivery_checks_for_stop_before_reading_any_source_rule(self):
        self.submit()
        self.runtime.return_value.metadata.reset_mock()
        self.job.guard = Mock()
        gate = self.job.guard.job_gate = Mock(settling=False,value={"status":"open"})
        gate.check.side_effect = job_control.Stopping
        with self.assertRaises(job_control.Stopping):
            scope.load(self.job,verify=True)
        self.runtime.return_value.metadata.assert_not_called()

    def test_empty_stale_unavailable_and_unsupported_requests_cannot_create_work(self):
        for request,status in (({},409),(None,409),(dict(format=True,rules=self.rules),409),
                               (dict(format=0,rules=self.rules),409),(dict(format=1,rules=[]),400),
                               (dict(format=1,rules=[choice("other")],unknown=True),409)):
            self.call(dict(self.data,scope=request),status,"preview")
        with patch.dict(self.policy,selection="paused"):
            self.call(self.data,409,"preview")
            self.call(self.request,404,"children")
        with patch.dict(self.policy,selection="preview"):
            self.call(dict(self.data,sync="current"),409,"sync")
        self.call(dict(self.data,scopeformat="2"),400,"preview")
        self.items["archive"]["id"] = "replacement"
        self.call(self.data,409,"preview")
        self.assertEqual(set(self.blobs.controls),{"spmove-ui"})
        self.assertFalse(any(name.endswith(("scope.json","selection.json")) for _,name in self.blobs.blobs))
        self.grant.assert_not_called()

    def test_legacy_requests_still_use_the_whole_library_without_extra_binding(self):
        data = dict(self.data)
        del data["scope"]
        with patch("operator_api.library_counts",return_value=dict(itemhint="500")):
            key = self.call(data,202,"preview")["job"]
        state = self.blobs.get_container_client("spmove-job-"+key).metadata
        self.assertEqual(job_control.control_state(state)["phase"],"inventory-requested")
        self.assertEqual(state["itemhint"],"500")
        self.assertFalse(scope.selected(state))
        self.assertNotIn(("jobs",key+"/scope.json"),self.blobs.blobs)
        self.call(dict(job=key,scopeformat="1"),409,"confirm")

    def test_confirmation_rechecks_access_and_cannot_drop_the_marker_or_broaden_versions(self):
        key = self.submit()
        self.control.metadata.update(phase=scope.PREFIX+job_control.PHASE_PREFIX+"preview",compatible="yes",currentcompatible="yes",
                                     selected="1",currentbytes="3")
        frozen = dict(documents=[dict(versions=[dict(bytes=3),dict(bytes=4)])],scopedigest=self.state["scopedigest"])
        self.control.metadata.update(scope.inventory_marker(self.job,frozen))
        self.job.report("library-inventory.json",frozen)
        data = dict(job=key,mode="current",scopeformat="1")
        self.call(dict(job=key),409,"confirm")
        with patch("library_job.LibraryJob.source",return_value=self.runtime.return_value), \
                patch("library_job.LibraryJob.settings",return_value=settings()):
            with patch.dict(self.items["archive"],name="Renamed"):
                self.call(data,409,"confirm")
            with patch.object(self.dest,"collection",return_value=[]):
                self.call(data,400,"confirm")
            self.assertEqual(self.control.metadata["phase"],scope.PREFIX+job_control.PHASE_PREFIX+"preview")
            self.call(data,202,"confirm")
            self.call(dict(data,mode="history"),400,"confirm")
        state = job_control.control_state(self.control.metadata)
        self.assertEqual((state["phase"],state["versionmode"]),("requested","current"))
        self.assertEqual(scope.load(LibraryJob(state,self.blobs,Mock())).rules,self.rules)

    def test_mixed_versions_and_paused_delivery_never_reach_a_worker_or_a_legacy_timer(self):
        key = self.submit()
        raw = self.control.metadata
        for phase in (*ACTIVE,"preview","completed","cancelled","failed","indeterminate"):
            record = job_control.control_record(dict(self.state,phase=phase))
            self.assertNotIn(record["phase"],(*ACTIVE,"preview","completed"))
            self.assertEqual(job_control.control_state(record)["phase"],phase)
        for change in (dict(scopeformat="2"),dict(phase="requested"),dict(scopekey=""),
                       dict(phase="selected-v2/preparing")):
            with self.assertRaises(job_control.Unavailable):
                job_control.control_state(dict(raw,**change))
        with patch("job_worker.clients",return_value=nullcontext((self.blobs,Mock()))), \
                patch("library_job.LibraryJob.step") as step:
            self.blobs.get_container_client("spmove-ui").metadata.update(policy=json.dumps(dict(self.policy,selection="paused")))
            run_job(key)
            step.assert_not_called()
            self.blobs.get_container_client("spmove-ui").metadata.update(policy=json.dumps(self.policy))
            with patch.dict(raw,scopeformat="invalid"):
                run_job(key)
                step.assert_not_called()
            run_job(key)
            step.assert_called_once()

    def test_snapshot_loss_on_worker_resume_reports_a_safe_failure(self):
        key = self.submit()
        self.snapshot.data = None
        with patch("job_worker.clients",return_value=nullcontext((self.blobs,Mock()))), \
                patch("library_job.LibraryJob.preview") as preview:
            run_job(key)
        preview.assert_not_called()
        self.assertEqual(self.control.metadata["phase"],scope.PREFIX+"failed")
        self.assertEqual(self.control.metadata["error"],"SelectionUnavailable")

    def test_selective_rollout_and_rollback_keep_legacy_work_active_and_messages_opaque(self):
        from function_app import dispatch_jobs
        key = self.submit()
        other = str(uuid4())
        self.blobs.add(**dict(self.control.metadata,scopeformat="2",job=str(uuid4())))
        self.blobs.add(job=other,kind="library",phase="requested")
        for policy,expected in (("preview",[key,other]),("",[key,other]),("paused",[other])):
            with self.subTest(policy=policy),patch("job_worker.clients",return_value=nullcontext((self.blobs,Mock()))):
                self.blobs.get_container_client("spmove-ui").metadata.update(policy=json.dumps(dict(self.policy,selection=policy)))
                work = Mock()
                dispatch_jobs.build().get_user_function()(Mock(),work)
                work.set.assert_called_once_with(expected)
        with patch.dict(self.policy,selection=""):
            self.call(self.data,409,"preview")
            self.call(self.request,404,"children")

    def test_lock_is_still_per_destination_and_job_list_does_not_expose_rules(self):
        with patch("library_job.LibraryJob.settings",return_value=settings()):
            direct = dict(self.pair,sourcedrive="src",destdrive="dst",sync="current",scope=self.data["scope"])
            key = self.call(direct,202,"sync")["job"]
        raw = self.blobs.get_container_client("spmove-job-"+key).metadata
        self.assertEqual(raw["phase"],scope.PREFIX+job_control.PHASE_PREFIX+"requested")
        self.blobs.get_container_client("spmove-job-"+key).set_container_metadata(dict(raw,itemhint="999"))
        with self.assertRaises(ValueError):
            claim_destination(self.blobs,dict(job_control.control_state(raw),job=str(uuid4())))
        result = self.call(None,200,"jobs")["jobs"][0]
        self.assertEqual(result["scopeformat"],"1")
        self.assertNotIn("itemhint",result)
        self.assertEqual(result["phase"],"requested")
        self.assertFalse(any(key in json.dumps(result) for key in ("Projects","scopekey","scopedigest","scope.json")))
