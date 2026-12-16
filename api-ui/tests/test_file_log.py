"""A failed projection cannot change a queue, control record, job or destination item."""
from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4, uuid5

from azure.core.exceptions import ServiceRequestError
from azure.data.tables import UpdateMode

import file_log
import job_index
import job_overview
from overview_fixture import Store, configure, login, request


class Table:
    def __init__(self):
        self.items = {}
        self.deliveries = []
        self.reads = []

    def submit_transaction(self, operations):
        self.deliveries.append(len(operations))
        assert 0 < len(operations) <= 100
        assert len({row["PartitionKey"] for _, row, _ in operations}) == 1
        assert len({row["RowKey"] for _, row, _ in operations}) == len(operations)
        for action, row, options in operations:
            assert action == "upsert" and options == {"mode":UpdateMode.REPLACE}
            self.items[row["PartitionKey"],row["RowKey"]] = row

    def query_entities(self, query, *, parameters, results_per_page):
        self.reads.append((query,parameters,results_per_page))
        assert query == "PartitionKey eq @job and RowKey gt @after"
        return (value for (key,row),value in sorted(self.items.items())
                if key == parameters["job"] and row > parameters["after"])


class LogTests(TestCase):
    def setUp(self):
        self.store = Store(configure(self))
        self.owner = login(self.store)
        self.other = login(self.store, str(uuid4()))
        self.admin = login(self.store, str(uuid4()), "Administrator")
        self.table = Table()
        mock = patch.object(file_log, "client", return_value=nullcontext(self.table))
        self.connect = mock.start()
        self.addCleanup(mock.stop)
        self.parent = self.store.add(filelog="1", reported="1", failed="2", conflicted="1")
        self.job = self.parent.metadata["job"]
        self.progress = self.store.get_blob_client("jobs", self.job+"/library-progress.json")
        self.scope = job_index.installation()
        self.marker = self.store.get_blob_client("jobs", file_log._receipt_name(self.scope, self.job))

    def index(self):
        job_overview.reconcile(self.store, self.store.list_containers())

    def tick(self):
        file_log.synchronize(self.store, Mock())

    def read(self, principal=None, **data):
        return request(self.store, principal or self.owner, "file-log", dict({"job":self.job}, **data))

    def blob(self, path, value):
        self.store.get_blob_client("jobs", self.job+"/"+path).upload_blob(json.dumps(value).encode(), overwrite=True)

    @staticmethod
    def row(key):
        return dict(id=str(key), path=f"Map  een/{key}.one", versions=[dict(bytes=200)])

    def progress_rows(self, outcomes, **extra):
        data = dict(documents={k:self.row(k) for k in outcomes}, outcomes=outcomes, **extra)
        self.progress.upload_blob(json.dumps(data).encode(), overwrite=True)

    def test_sparse_one_row_per_file_shared_with_admin_no_raw_provider_data(self):
        self.progress_rows({
            "a":dict(outcome="created", observation=dict(fields="bytes,secret", staged=170, destination=170)),
            "b":dict(outcome="failed",reason="HTTP403"),
            "c":dict(outcome="conflicted",reason="ExistingDestinationUnverified"),
            "d":dict(outcome="failed",reason="private url", **{"import":dict(detail="secret",fields="utc")}),
            "e":dict(outcome="created"),"f":dict(outcome="skipped"),
            "g":dict(outcome="failed",reason="PreviouslyClosed")})
        self.index()
        self.assertTrue(self.read()[1]["pending"])
        before = (deepcopy(self.parent.metadata), self.progress.data)
        self.tick()
        self.assertEqual(self.table.deliveries, [4])
        self.assertEqual((self.parent.metadata,self.progress.data), before)
        self.assertNotIn("secret", str(self.table.items))
        self.assertNotIn("private url", str(self.table.items))
        self.assertIn((self.job,sha256(b"a").hexdigest()), self.table.items)
        status, content = self.read()
        self.assertEqual(status, 200)
        self.assertFalse(content["pending"])
        self.assertIsNone(content["after"])
        self.assertEqual(len(content["rows"]),4)
        advisory = next(row for row in content["rows"] if row["outcome"] == "created")
        self.assertEqual(advisory,dict(path="Map  een/a.one",outcome="created",reason="MetadataDifference",
                                      fields="bytes",expected="200",staged="170",destination="170"))
        self.assertEqual(self.read(self.admin), (200,content))
        admin_row = request(self.store,self.admin,"all-jobs")[1]["jobs"][0]
        self.assertTrue(admin_row["fileLog"])
        self.assertEqual(admin_row["reported"],"1")
        before = len(self.table.reads)
        self.assertEqual(self.read(self.other)[0],403)
        self.assertEqual(len(self.table.reads),before)
        self.assertEqual(self.read(after="not-a-key")[0],400)
        self.assertEqual(self.read(owner="not-an-owner")[0],400)
        self.assertEqual(len(self.table.reads),before)
        self.connect.reset_mock()
        with patch("file_log.read_progress",side_effect=AssertionError) as fetch, patch.object(job_index, "decode") as decode:
            self.tick()
            fetch.assert_not_called()
            decode.assert_not_called()
            self.connect.assert_not_called()
        self.assertEqual(self.table.deliveries,[4])

    def test_idle_tick_only_lists_parent_metadata_for_healthy_or_legacy_jobs(self):
        self.parent.metadata.pop("filelog")
        for i in range(120):
            self.store.add(filelog="1", created=str(i), warnings="100", fieldwarnings="100")
        self.index()
        self.store.cost.clear()
        self.store.folders.clear()
        with patch.object(job_index, "decode") as decode:
            self.tick()
            decode.assert_not_called()
        self.connect.assert_not_called()
        self.assertEqual(self.store.folders, [job_index.prefix(self.scope)])
        self.assertEqual(self.store.cost, dict(page=2))

    def test_slow_first_projection_does_not_starve_other_partitions(self):
        other = self.store.add(filelog="1", failed="1")
        self.index()
        with (patch("file_log.time", side_effect=[0, 30]),
              patch("file_log.monotonic", side_effect=[0, 23, 30, 53]),
              patch("file_log.project") as project):
            self.tick()
            self.tick()
        self.assertEqual(project.call_count, 2)
        self.assertEqual({call.args[3]["job"] for call in project.call_args_list}, {self.job, other.metadata["job"]})

    def test_legacy_or_wrong_scope_never_reads_or_backfills_results(self):
        self.parent.metadata.pop("filelog")
        self.progress_rows({"failure":dict(outcome="failed")})
        self.store.add(filelog="1",failed="1",instance="different")
        self.store.add(filelog="1",failed="1",desttenant=str(uuid4()))
        self.store.add(filelog="1",failed="1",parent=self.job)
        self.store.add(filelog="1",created="500000",warnings="2000")
        self.index()
        with patch("file_log.read_progress",side_effect=AssertionError) as fetch:
            self.tick()
            fetch.assert_not_called()
        self.assertEqual(self.table.deliveries,[])
        self.assertEqual(self.read(self.admin)[0],403)
        self.assertEqual(self.table.reads,[])

    def test_outage_and_lost_acknowledgement_replay_same_partition_and_keys(self):
        self.progress_rows({str(i):dict(outcome="failed",reason="HTTP403") for i in range(121)})
        self.index()
        original = self.table.submit_transaction
        def lose(ops):
            original(ops)
            raise ServiceRequestError("sensitive provider message")
        with patch.object(self.table,"submit_transaction",side_effect=lose), self.assertLogs(level="WARNING") as warning:
            self.tick()
        self.assertNotIn("sensitive", str(warning.output))
        self.assertIsNone(self.marker.data)
        self.assertTrue(self.read()[1]["pending"])
        self.tick()
        self.assertEqual(len(self.table.items),121)
        self.assertEqual(self.table.deliveries,[100,100,21])
        items = []
        after = ""
        for count in (50,50,21):
            status,page=self.read(self.admin,after=after)
            self.assertEqual(status,200)
            self.assertEqual(len(page["rows"]),count)
            self.assertEqual(self.table.reads[-1][-1],51)
            items.extend(r["path"] for r in page["rows"])
            after=page["after"]
        self.assertIsNone(after)
        self.assertEqual(len(set(items)),121)

    def test_log_cursor_advances_through_only_flagged_sealed_pages(self):
        pages = [4,32,55,56,110,400]
        for i in pages:
            self.blob(f"sync/results/{i}.json",dict(documents=[self.row(i)],outcomes={
                str(i):dict(outcome="created",observation=dict(fields="utc",destination=200))}))
        self.progress_rows({}, sync=dict(page=407,review=dict(next=407,pages=pages)),
                           batch=dict(documents=[]))
        self.index()
        self.tick()
        self.assertEqual(self.marker.metadata["stamp"],"pending")
        self.assertEqual(self.table.deliveries,[4])
        self.assertTrue(self.read()[1]["pending"])
        self.tick()
        self.assertEqual(self.table.deliveries,[4,2])
        self.assertFalse(self.read()[1]["pending"])
        self.assertEqual(json.loads(self.marker.data)["next"],407)

    def test_transition_from_active_page_to_sealed_page_does_not_duplicate_a_row(self):
        outcome=dict(outcome="failed",reason="HTTP403")
        self.progress_rows({"a":outcome}, sync=dict(page=0),batch=dict(documents=[self.row("a")]))
        self.index()
        self.tick()
        self.blob("sync/results/0.json",dict(documents=[self.row("a")],outcomes={"a":outcome}))
        self.progress_rows({"b":outcome}, sync=dict(page=1),batch=dict(documents=[self.row("b")]))
        self.parent.metadata["failed"]="3"
        job_overview.refresh_job(self.store,self.job)
        self.tick()
        self.assertEqual(self.table.deliveries,[1,1])
        self.assertEqual(len(self.table.items),2)

    def test_late_package_result_is_published_without_mutating_the_parent_or_the_queue(self):
        import pipeline_store
        self.parent.metadata.update(phase="stopped", failed="1", reported="0", conflicted="0",
                                    sync="current", versionmode="current", site="https://target.sharepoint.com/sites/test")
        self.index()
        row = dict(self.row("one"), workid="source-rev", etag="rev")
        package = str(uuid5(UUID(self.job), "package/" + row["workid"]))
        member = str(uuid5(UUID(self.job), row["workid"]))
        group = dict(child=package, ids=["one"])
        self.progress_rows({}, sync=dict(mode="current",page=0,failed=0,conflicted=0),
                           pipeline=[group],batch=dict(documents=[row]))
        blob = pipeline_store.record(self.store,self.job,package)
        self.tick()
        self.assertIsNone(blob.data)
        self.assertEqual(self.marker.metadata["stamp"], "pending")
        self.assertEqual(self.table.deliveries, [])
        state = dict(self.parent.metadata, job=member, parent=self.job, sourceitem="one",
                     sourceetag="rev", package=package)
        outcome = dict(child=member, outcome="failed", reason="HTTP403", **{"import":state})
        record = dict(key=package,parent=self.job,step="done",
                      local=dict(batch=dict(documents=[row]),package=group,outcomes={"one":outcome}))
        with patch.dict(state, submitter=str(uuid4())):
            blob.upload_blob(pipeline_store.encoded(record), overwrite=True)
            with self.assertLogs(level="WARNING"):
                self.tick()
            self.assertEqual(self.table.deliveries, [])
        blob.upload_blob(pipeline_store.encoded(record), overwrite=True)
        before = blob.data, self.progress.data, deepcopy(self.parent.metadata)
        with patch("pipeline_store.send", side_effect=AssertionError), patch("pipeline_store.locked", side_effect=AssertionError):
            self.tick()
            self.tick()
        self.assertEqual((blob.data,self.progress.data,self.parent.metadata),before)
        self.assertEqual(self.table.deliveries, [1])
        self.assertFalse(self.read()[1]["pending"])
        self.assertEqual(self.read()[1]["rows"][0]["path"],row["path"])

    def test_summary_before_checkpoint_is_revisited_without_another_issue_or_phase_change(self):
        self.parent.metadata.update(failed="1", reported="0", conflicted="0")
        self.index()
        batch = dict(documents=[self.row("a")])
        sync = dict(page=0, failed=0, conflicted=0)
        self.progress_rows({}, sync=sync, batch=batch)
        self.tick()
        self.assertTrue(self.read()[1]["pending"])
        self.progress_rows({"a":dict(outcome="failed",reason="HTTP403")}, sync=sync,batch=batch)
        self.tick()
        self.assertFalse(self.read()[1]["pending"])
        self.assertEqual(self.table.deliveries,[1])

    def test_preview_copy_reads_its_own_archived_pages_and_open_row(self):
        self.blob("library-inventory.json",dict(documents=3,pageSize=2))
        self.blob("results/documents/0.json",dict(outcomes={"0":dict(outcome="failed",reason="HTTP403")}))
        self.blob("inventory/documents/0.json",dict(rows=[self.row(0),self.row(1)]))
        self.blob("inventory/documents/2.json",dict(rows=[self.row(2)]))
        self.progress_rows({"2":dict(outcome="indeterminate")}, copy=dict(documents=2))
        self.index()
        self.tick()
        self.assertEqual(len(self.table.items),2)

    def test_invalid_storage_values_cannot_inject_links_or_other_jobs(self):
        row = dict(self.row("one"),path="https://invalid.example/path?sig=sensitive")
        e = file_log.entry(self.job,row,dict(outcome="failed",reason="secret"))
        self.assertEqual(e["Path"],"")
        self.assertEqual(e["Reason"],"Other")
        self.index()
        e["PartitionKey"]=str(uuid4())
        with patch.object(self.table,"query_entities",return_value=[e]):
            self.assertEqual(self.read()[0],403)
        for path in ("../path", "a//b", "/root", "path?sig=x", "a\\b", "b\n"):
            self.assertEqual(file_log._path(path),"")
        for size in (-1,True,2**63,"too big",{}):
            self.assertEqual(file_log._bytes(size),"")
