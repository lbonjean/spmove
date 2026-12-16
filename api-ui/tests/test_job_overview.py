"""Cross-role visibility, stable custody and bounded refresh cost for job summaries."""
from copy import deepcopy
from datetime import datetime, timezone
from itertools import chain, repeat
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from azure.core.exceptions import ServiceRequestError

import job_control
import job_index
import job_overview
from library_job import claim_destination
from overview_fixture import OWNER, TENANT, Store, configure, login, request


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.policy = configure(self)
        self.other, self.admin = str(uuid4()), str(uuid4())
        self.store = Store(self.policy)
        self.a = login(self.store)
        self.b = login(self.store, self.other, label="other@example.test")
        self.c = login(self.store, self.admin, "Administrator", label="admin@example.test")

    def index(self):
        return job_overview.reconcile(self.store, self.store.list_containers())

    def listing(self, user, action="jobs", **filters):
        status, result = request(self.store, user, action, **filters)
        self.assertEqual(status, 200, result)
        return result

    def change(self, user, action, parent, revision=0, **data):
        payload = dict(job=parent.metadata["job"], revision=revision, key=str(uuid4()))
        payload.update(data)
        return request(self.store, user, action, payload)

    def test_returning_owner_known_legacy_and_former_operator_are_bound_once(self):
        self.policy["legacyOwners"] = [dict(id=OWNER, tenant=TENANT)]
        self.store.controls["spmove-ui"].metadata["policy"] = json.dumps(self.policy)
        old = self.store.add(upn="former@example.test")
        former = self.store.add(str(uuid4()), file="private.txt")
        untrusted = self.store.add(str(uuid4()))
        old.metadata.pop("desttenant")
        untrusted.metadata.pop("desttenant")
        for parent in (old, untrusted, former):
            parent.metadata.pop("instance")
        self.store.add(kind="library-document", parent=old.metadata["job"])
        self.store.add(parent=old.metadata["job"])
        self.store.add(instance="different")
        self.store.add(desttenant=str(uuid4()))
        orphan = self.store.add(destclient=str(uuid4()))
        orphan.metadata.pop("instance")
        self.store.add().metadata.pop("submitter")
        self.store.add(kind="package")
        evidence = self.store.get_blob_client("jobs", "synchronization/retained")
        evidence.upload_blob(b"prior checkpoint")
        before = {name: deepcopy(c.metadata) for name, c in self.store.controls.items()}
        self.assertEqual(self.index()["repaired"], 2)
        original = {name: (b.etag, b.data) for name, b in self.store.blobs.items()
                    if not name[1].startswith("overview-checkpoints/")}
        self.assertEqual(self.index()["repaired"], 0)
        self.assertEqual(before, {name: c.metadata for name, c in self.store.controls.items() if name != "jobs"})
        self.assertEqual(original, {name: (b.etag, b.data) for name, b in self.store.blobs.items()
                                    if not name[1].startswith("overview-checkpoints/")})
        current = login(self.store, label="new@example.test", website="new-id")
        replacement = login(self.store, str(uuid4()), label="former@example.test")
        self.assertEqual(self.listing(current)["jobs"][0]["job"], old.metadata["job"])
        self.assertEqual(self.listing(replacement)["total"], 0)
        self.assertEqual(self.listing(self.c, "all-jobs")["total"], 2)
        self.assertEqual(self.change(self.c, "archive", untrusted, archived=True)[0], 403)

    def test_unauthorized_principals_are_denied_before_the_index_is_read(self):
        self.store.add(self.other)
        self.index()
        roleless = login(self.store, str(uuid4()), "Unrecognized")
        obsolete = dict(self.a, userRoles=["authenticated", "migrationoperator"])
        spoof = dict(self.a, userRoles=[*self.a["userRoles"], "spmoveadministrator"])
        for user, action, query in [
                (self.a, "all-jobs", {}), (self.a, "jobs", {"submitter": self.other}),
                (self.a, "jobs", {"administrator": "true"}), (roleless, "jobs", {}),
                (obsolete, "jobs", {}), (spoof, "all-jobs", {}),
                (dict(self.c, identityProvider="github"), "jobs", {})]:
            self.store.folders.clear()
            status, body = request(self.store, user, action, **query)
            self.assertEqual((status, list(body)), (403, ["message"]))
            self.assertEqual(self.store.folders, [])
        login(self.store, self.admin, "Operator", label="admin@example.test")
        self.assertEqual(request(self.store, self.c, "all-jobs")[0], 403)

    def test_only_admin_summaries_expose_filters_and_explicit_safe_counts(self):
        self.store.add(phase="completed", sourcename="One", destname="Copy")
        item = self.store.add(self.other, phase="failed", sourcename="Two", destname="Other",
                              file="private%20name", error="private location", sourcedrive="private-id",
                              sourceitem="private", versionmode="history", failed="3", writtenbytes="190",
                              foldercount="private", operation="private url", diagnostics="not-json",
                              selection="private rules", authormapjob="private", destdrive="private")
        single = self.store.add(self.other, phase="requested", file="Map%20een%2Fpersonal.docx",
                                mapped="1.0,1.1,2.0", fallback="2.1")
        single.metadata.pop("kind")
        single.metadata.pop("sourcename")
        self.index()
        self.assertEqual(self.listing(self.c)["jobs"], [])
        self.assertEqual(self.listing(self.a)["filters"], {})
        self.assertNotIn("Other", str(self.listing(self.a)))
        self.assertEqual(self.listing(self.b)["jobs"][0]["file"], "Map een/personal.docx")
        result = self.listing(self.c, "all-jobs", submitter=self.other, status="failed", source="Two", destination="Other")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["jobs"][0]["job"], item.metadata["job"])
        self.assertEqual(result["jobs"][0]["failed"], "3")
        self.assertEqual(result["jobs"][0]["writtenbytes"], "190")
        all_jobs = self.listing(self.c, "all-jobs")
        self.assertEqual(all_jobs["jobs"][0]["sourcename"], "Onbekend")
        self.assertEqual(all_jobs["jobs"][0]["kind"], "document")
        self.assertEqual(len(result["filters"]["submitter"]), 2)
        self.assertEqual(all_jobs["jobs"][0]["file"], "Map een/personal.docx")
        self.assertEqual(all_jobs["jobs"][0]["mapped"], "1.0,1.1,2.0")
        self.assertEqual(all_jobs["jobs"][0]["fallback"], "2.1")
        self.assertEqual(result["jobs"][0]["error"], "Other")
        for text in ("private", "sourcedrive", "operation", "continue", "selection"):
            self.assertNotIn(text, json.dumps(all_jobs))

    def test_admin_document_only_contains_valid_version_labels(self):
        single = self.store.add(self.other, phase="requested", file="doc.docx",
                                mapped="1.0,private", fallback="2.1\n")
        single.metadata.pop("kind")
        self.index()
        document = self.listing(self.c, "all-jobs")["jobs"][0]
        self.assertNotIn("mapped", document)
        self.assertNotIn("fallback", document)

    def test_same_cost_with_half_a_million_children_in_both_indexes(self):
        for i in range(120):
            self.store.add(created=str(i), writtenbytes=str(i))
        self.store.add(self.other)
        child = self.store.add(kind="library-document", parent=str(uuid4())).get_container_properties()
        for count in (1, 500_000):
            job_overview.reconcile(self.store, chain(self.store.list_containers(), repeat(child, count)))
            self.store.cost.clear()
            # A viewer can never trigger a second traversal of parent or child records.
            with patch.object(self.store, "list_containers", side_effect=AssertionError(count)):
                result = self.listing(self.a)
            self.assertEqual(result["total"], 120)
            self.assertEqual(len(result["jobs"]), 25)
            self.assertEqual(self.store.cost, dict(page=2, read=3, parent=1))
            self.assertTrue(self.store.folders[-1].endswith("/" + OWNER + "/"))
            self.store.cost.clear()
            with patch.object(self.store, "list_containers", side_effect=AssertionError(count)):
                all_jobs = self.listing(self.c, "all-jobs")
            self.assertEqual(all_jobs["total"], 121)
            self.assertEqual(len(all_jobs["jobs"]), 25)
            self.assertEqual(self.store.cost, dict(page=2, read=3, parent=1))

    def test_signed_pages_cannot_transfer_between_users_views_filters_or_changed_order(self):
        for _ in range(29):
            self.store.add(self.admin)
        second = login(self.store, str(uuid4()), "Administrator", label="second@example.test")
        self.index()
        first = self.listing(self.c, "all-jobs")
        token = first["continuation"]
        other = self.listing(self.c, "all-jobs", continuation=token)
        self.assertEqual(len({j["job"] for j in first["jobs"] + other["jobs"]}), 29)
        self.assertIsNone(other["continuation"])
        for principal, view, filters in [(second, "all-jobs", {}), (self.c, "jobs", {}),
                                          (self.c, "all-jobs", {"status": "completed"}),
                                          (self.c, "all-jobs", {"archived": "true"})]:
            self.assertEqual(request(self.store, principal, view, continuation=token, **filters)[0], 409)
        self.assertEqual(request(self.store, self.c, "all-jobs", continuation=token+"0")[0], 409)
        self.store.add(self.admin, phase="requested")
        self.index()
        self.assertEqual(request(self.store, self.c, "all-jobs", continuation=token)[0], 409)

    def test_repair_after_partial_write_stale_projection_and_lost_control(self):
        job = self.store.add()
        state = job.metadata
        with patch("job_index.persist", side_effect=ServiceRequestError("interruption")):
            with self.assertRaises(ServiceRequestError):
                self.index()
        self.assertEqual(request(self.store, self.a)[0], 503)
        self.assertEqual(self.index()["repaired"], 1)
        current = self.listing(self.a)["jobs"][0]
        self.assertFalse(current["archived"])
        # A writer won its decision but the API restarted before updating the index.
        job_control.decide(self.store, state, action="archive", actor=OWNER, key=str(uuid4()), revision=0)
        self.assertEqual(self.index()["repaired"], 1)
        self.assertEqual(self.listing(self.a)["total"], 0)
        control = self.store.get_blob_client("jobs", job_control.CONTROL_PREFIX + state["job"] + ".json")
        control.data = None
        self.assertEqual(self.index()["excluded"], 1)
        self.assertEqual(self.listing(self.c, "all-jobs", archived="true")["total"], 0)
        self.assertIsNone(control.data)

    def test_archive_is_shared_filter_only_and_preserves_every_original_record(self):
        target = self.store.add(phase="completed", writtenbytes="200", checkpoint="saved",
                                ratestart="100", created="2", failed="1", cleaned="yes")
        second = self.store.add(self.other, phase="failed")
        self.index()
        before = deepcopy(target.metadata)
        marker = self.store.get_blob_client("jobs", "prior/delta")
        marker.upload_blob(b"opaque")
        key = str(uuid4())
        for _ in range(2):
            self.assertEqual(self.change(self.a, "archive", target, archived=True, key=key)[0], 200)
        self.assertEqual(self.listing(self.a)["total"], 0)
        self.assertEqual(self.listing(self.c, "all-jobs")["total"], 1)
        self.assertEqual(self.listing(self.c, "all-jobs", archived="true")["total"], 2)
        self.assertEqual(self.listing(self.a, archived="true")["jobs"][0]["phase"], "completed")
        self.assertEqual(self.change(self.b, "archive", target, 1, archived=False)[0], 403)
        self.assertEqual(self.change(self.c, "archive", target, 1, archived=False)[0], 200)
        self.assertEqual(self.change(self.a, "archive", target, archived=True)[0], 409)
        self.assertEqual(self.change(self.a, "archive", target, key=key, archived=True)[0], 409)
        self.assertEqual(self.listing(self.a)["total"], 1)
        self.assertEqual(self.change(self.c, "archive", second, archived=True)[0], 200)
        self.assertEqual(self.listing(self.b)["total"], 0)
        self.assertEqual((target.metadata, marker.etag, marker.data), (before, 1, b"opaque"))

    def test_archive_idle_library_records_keeps_review_and_blocks_preview_confirmation(self):
        preview = self.store.add(phase="preview", versionmode="current")
        review = self.store.add(phase="completed", ended="2026-12-15T14:57:55+00:00", unconfirmed="4",
                                withheldslots="2", destdrive="protected", importactive="0", importwaiting="0")
        claim_destination(self.store, review.metadata)
        self.index()
        for parent, status in ((preview, "open"), (review, "review")):
            before = deepcopy(parent.metadata)
            projection = self.store.get_blob_client("jobs", job_index.path(self.policy, OWNER, before["job"]))
            projection.metadata.pop("archivepolicy")
            self.index()
            self.assertEqual(projection.metadata["archivepolicy"], job_index.ARCHIVE_POLICY)
            self.assertEqual(self.change(self.b, "archive", parent, archived=True)[0], 403)
            self.assertEqual(self.change(self.c, "archive", parent, archived=True)[0], 200)
            self.assertEqual(self.listing(self.a)["total"], 1)
            item = next(j for j in self.listing(self.a, archived="true")["jobs"] if j["archived"])
            self.assertEqual(item["phase"], "preview" if parent is preview else "review")
            self.assertTrue(item["canArchive"])
            self.assertFalse(item["canStop"])
            if parent is preview:
                with self.assertRaises(job_control.Conflict):
                    job_control.confirm(self.store, before)
            self.assertEqual(self.change(self.a, "archive", parent, 1, archived=False)[0], 200)
            self.assertEqual(parent.metadata, before)
            self.assertEqual(projection.metadata["status"], status)
        self.assertTrue(job_control._claimed(self.store, review.metadata))
        job_control.confirm(self.store, preview.metadata)
        self.assertEqual(self.change(self.a, "archive", preview, 2, archived=True)[0], 409)

    def test_neither_role_can_use_stale_summaries_to_mutate_unsafe_work(self):
        for fields in (dict(phase="requested"), dict(phase="preview", importwaiting="1"),
                       dict(phase="completed", ended="1", unconfirmed="4", importactive="1"),
                       dict(phase="completed", ended="1", unconfirmed="4", parserrestore="pending"),
                       dict(phase="failed", pipelinestages="status"), dict(phase="submitted"),
                       dict(phase="indeterminate"), dict(phase="failed", withheldslots="1")):
            job = self.store.add(**fields)
            self.index()
            for user in (self.c, self.a):
                self.assertEqual(self.change(user, "archive", job, archived=True)[0], 409)
        reserved = self.store.add(phase="failed", destdrive="protected")
        claim_destination(self.store, reserved.metadata)
        self.index()
        self.assertEqual(self.change(self.c, "archive", reserved, archived=True)[0], 409)
        stolen = self.store.add()
        self.index()
        stolen.metadata["submitter"] = self.other
        self.assertEqual(self.change(self.c, "archive", stolen, archived=True)[0], 403)
        self.assertEqual(self.change(self.a, "archive", stolen, archived=True)[0], 403)
        self.index()
        self.assertEqual(self.listing(self.b)["total"], 0)

    def test_progress_coalescing_and_terminal_refresh_preserve_decisions(self):
        target = self.store.add(phase="preparing", created="0")
        self.index()
        job_overview.publish_progress(self.store, target.get_container_properties())
        self.store.cost.clear()
        for count in range(1, 250):
            target.set_container_metadata(dict(target.metadata, created=str(count)))
            job_overview.publish_progress(self.store, target.get_container_properties())
        self.assertEqual(self.store.cost["write"], 0)
        self.assertEqual(self.store.cost["read"], 0)
        target.set_container_metadata(dict(target.metadata, phase="completed"))
        job_overview.publish_progress(self.store, target.get_container_properties())
        self.assertEqual(self.listing(self.a)["jobs"][0]["created"], "249")
        with patch("job_index.time", return_value=datetime.now(timezone.utc).timestamp()+300):
            self.assertEqual(request(self.store, self.a)[0], 503)

    def test_permissions_are_disabled_until_all_consumers_are_compatible(self):
        self.store.add(phase="inventorying")
        settled = self.store.add()
        self.index()
        with patch.dict(os.environ, SPMOVE_JOB_ACTIONS="false"):
            for job in self.listing(self.a)["jobs"]:
                self.assertFalse(job["canStop"] or job["canArchive"])
            self.assertEqual(self.change(self.a, "archive", settled, archived=True)[0], 503)
        self.assertEqual(self.listing(self.a)["jobs"][1]["revision"], 0)


    def test_timer_restores_missing_parent_without_queuing_a_distinct_completed_or_hidden_job(self):
        target = self.store.add(phase="requested")
        other = self.store.add(self.other, phase="completed", cleaned="yes")
        self.assertEqual(job_overview.dispatch(self.store), [target.metadata["job"]])
        self.assertEqual(self.listing(self.a)["total"], 1)
        self.assertEqual(self.listing(self.b)["total"], 1)
        name = job_index.path(self.policy, OWNER, target.metadata["job"])
        index = self.store.get_blob_client("jobs", name)
        index.data = None
        self.store.cost.clear()
        self.assertEqual(job_overview.dispatch(self.store), [target.metadata["job"]])
        self.assertIsNotNone(index.data)
        self.assertEqual(self.store.cost["list_parents"], 1)
        payload = dict(job=other.metadata["job"], key=str(uuid4()), revision=0, archived=True)
        self.assertEqual(request(self.store, self.c, "archive", payload)[0], 200)
        self.assertEqual(job_overview.dispatch(self.store), [target.metadata["job"]])
        self.assertEqual(self.listing(self.b)["total"], 0)

    def test_malformed_summary_cannot_disclose_another_owner_or_evict_verified_work(self):
        parent = self.store.add(phase="preparing")
        other = self.store.add(self.other, phase="requested")
        self.index()
        row = self.store.get_blob_client("jobs", job_index.path(self.policy, OWNER, parent.metadata["job"]))
        different = self.store.get_blob_client("jobs", job_index.path(self.policy, self.other, other.metadata["job"]))
        row.metadata = different.metadata.copy()
        self.assertEqual(request(self.store, self.a)[0], 503)
        self.assertEqual(self.index()["repaired"], 1)
        self.assertEqual(self.listing(self.a)["jobs"][0]["job"], parent.metadata["job"])
        row.metadata["revision"] = "damaged"
        self.assertEqual(request(self.store, self.a)[0], 503)
        self.assertEqual(self.index()["repaired"], 1)
        self.assertEqual(self.listing(self.a)["jobs"][0]["revision"], 0)
        with patch("job_index.persist", side_effect=ServiceRequestError("unavailable")):
            parent.set_container_metadata(dict(parent.metadata, created="2"))
            with self.assertLogs(level="WARNING"):
                jobs = job_overview.dispatch(self.store)
        self.assertCountEqual(jobs, [parent.metadata["job"], other.metadata["job"]])
        self.assertEqual(self.index()["repaired"], 1)
        self.assertEqual(self.listing(self.a)["jobs"][0]["created"], "2")

    def test_resolved_archive_action_wins_against_older_worker_snapshot(self):
        parent = self.store.add(phase="completed", created="1")
        self.index()
        old = job_control.load(self.store, parent.metadata)
        self.assertEqual(self.change(self.c, "archive", parent, archived=True)[0], 200)
        self.assertFalse(job_index.persist(self.store, parent.get_container_properties(), parent.metadata, old))
        self.assertEqual(self.listing(self.a)["total"], 0)
        self.assertEqual(self.listing(self.c, "all-jobs", archived="true")["jobs"][0]["revision"], 1)

    def test_only_safe_worker_stages_and_closed_previews_are_reported(self):
        preview = self.store.add(phase="preview", selected="100")
        self.store.add(phase="cancelled", selected="50")
        self.store.add(phase="preparing", stage="sync", created="250")
        self.store.add(phase="completed", stage="private")
        self.index()
        self.assertEqual(self.change(self.c, "stop", preview)[0], 200)
        rows = self.listing(self.c, "all-jobs")["jobs"]
        self.assertEqual([x.get("stage") for x in rows if "stage" in x], ["sync"])
        self.assertEqual([x["job"] for x in rows if x.get("previewClosed")], [preview.metadata["job"]])

    def test_freshness_uses_one_stable_key_and_storage_errors_are_retryable(self):
        self.store.add()
        self.index()
        marker = job_index.markers(self.store, self.policy)
        secret = marker.data
        start = int(marker.metadata["checked"])
        with patch.object(marker, "upload_blob", side_effect=AssertionError):
            job_index.mark_ready(self.store, self.policy, start+1)
            job_index.mark_ready(self.store, self.policy, start-1)
        self.assertEqual((marker.data, int(marker.metadata["checked"])), (secret, start+1))
        with patch("job_index.pages", side_effect=ServiceRequestError("sensitive")):
            status, body = request(self.store, self.a)
        self.assertEqual(status, 503)
        self.assertNotIn("sensitive", str(body))

    def test_decision_read_failure_does_not_prevent_later_jobs_from_running(self):
        broken = self.store.add(phase="requested")
        healthy = self.store.add(phase="requested")
        self.index()
        original = job_control.load
        def selective_read(blobs, state):
            if broken.metadata["job"] == state["job"]:
                raise ServiceRequestError("sensitive details")
            return original(blobs, state)
        with patch("job_control.load", selective_read), self.assertLogs(level="WARNING") as logs:
            self.assertEqual(job_overview.dispatch(self.store), [healthy.metadata["job"]])
        self.assertNotIn("sensitive", str(logs.output))
