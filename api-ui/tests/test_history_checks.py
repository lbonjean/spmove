import json
from collections import Counter
from threading import Barrier, Lock, get_ident
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4, uuid5

from copy_pressure import Pressure
from history_checks import candidates, skip_prefix
from library_job import LibraryJob
import replacement
import test_history_packages as fixtures
from document_import import DocumentImport, ImportFailure


class HistoryReadTests(TestCase):
    def setUp(self):
        test = self.case = fixtures.HistoryPackagesTests()
        test.setUp()
        self.job = test.job
        self.source = test.job.source.return_value
        self.rows = test.rows
        self.progress = test.progress
        self.pressure = self.source.pressure = test.job.guard.pressure = Pressure()
        self.pressure.destination_reads = Mock()
        self.pressure.source_reads = Mock()
        self.read = self.pressure.source_reads.metadata
        test.singles()
        self.read.side_effect = lambda src, url: self.source.metadata.side_effect(url)
        for row in self.rows:
            row["versions"][0]["label"] = "1.0"
            test.targets[row["path"]].update(
                name=row["path"], file={}, size=3, parentReference=dict(id="root", driveId="dst"))
            self.save_proof(row, destinationlabel="1.0")

    def save_proof(self, row, **fields):
        blob = self.job.baseline_blob(row, "current")
        proof = json.loads(blob.download_blob().readall())
        proof.update(fields)
        blob.upload_blob(json.dumps(proof).encode(), overwrite=True)

    def check(self, deadline=None):
        return skip_prefix(self.job, self.progress, self.rows,
                           self.job.settings(), self.source, deadline or monotonic()+20)

    def test_owner_checks_first_then_three_parallel_readers_without_writes(self):
        barrier = Barrier(3, timeout=5)
        threads = set()
        lock = Lock()

        def lookup(path):
            if path in {row["path"] for row in self.rows[1:4]}:
                with lock:
                    threads.add(get_ident())
                barrier.wait()
            return self.case.targets[path]

        self.job.optional_item.side_effect = lookup
        with patch.object(DocumentImport, "submit") as submit, patch("replacement.park") as park:
            self.assertFalse(self.case.plan())
            self.assertEqual(len(threads), 3)
            self.assertEqual(list(self.progress["outcomes"]), [row["id"] for row in self.rows])
            self.assertTrue(all(o == dict(outcome="skipped", reason="") for o in self.progress["outcomes"].values()))
            self.assertEqual(self.job.optional_item.call_count, 34)
            self.assertEqual(self.read.call_count, 34)
            self.assertNotIn("pipeline", self.progress)
            self.source.metadata.assert_not_called()
            self.job.request.assert_not_called()
            submit.assert_not_called()
            park.assert_not_called()

    def test_live_version_proof_and_independent_path_read_remain_required(self):
        for row in self.rows[:3]:
            child = uuid4()
            self.save_proof(row, metadataChild=str(child), trustImport=True)
            uid = str(uuid5(child, row["path"]))
            self.case.targets[row["path"]]["sharepointIds"] = {"listItemUniqueId":uid}
        self.rows[3]["serial"] = True
        expected = [dict(label="1.0", bytes=3, utc="2026-01-01T00:00:00+00:00", trustImport=True)]
        evidence = {"inventory.json": dict(revisions=expected),
                    "resolutions.json": {"1.0": dict(destinationAuthorId="dest")}}

        def versions(operation, url):
            self.assertEqual(operation,"published-revisions")
            return dict(value=[dict(id="1.0", size=3, lastModifiedDateTime="2026-01-01T00:00:00Z",
                                    lastModifiedBy=dict(user=dict(id="other" if "old-1/" in url else "dest")))])

        with patch.object(DocumentImport, "saved", side_effect=evidence.__getitem__), patch.object(
                DocumentImport, "request", side_effect=versions) as verify:
            self.assertTrue(self.check())
            self.assertEqual(verify.call_count, 3)
            self.assertEqual(self.job.optional_item.call_count, 6)
            self.assertEqual(list(self.progress["outcomes"]), ["0"])
            self.assertEqual(self.read.call_count, 2)

    def test_stop_before_source_change_missing_destination_and_replacement(self):
        first = self.rows[1]
        target = self.case.targets[first["path"]]
        for change in (dict(id="other"),dict(eTag="new"),dict(size=4),dict(remoteItem={}),
                       dict(parentReference=dict(id="root",driveId="other")),dict(name="changed")):
            self.progress["outcomes"].clear()
            with patch.dict(target, change):
                self.assertTrue(self.check())
                self.assertEqual(list(self.progress["outcomes"]), ["0"])
        self.progress["outcomes"].clear()
        original = self.read.side_effect
        self.read.side_effect = lambda src, url: ({"id":"1","eTag":"new"} if "/1?" in url else original(src,url))
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]), ["0"])
        self.progress["outcomes"].clear()
        self.read.side_effect = original
        self.save_proof(first,sourceetag="earlier")
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]), ["0"])
        self.assertNotIn("pipeline", self.progress)

    def trusted_prefix(self, alter=None):
        for row in self.rows:
            child=uuid4()
            self.save_proof(row,metadataChild=str(child),trustImport=True)
            self.case.targets[row["path"]].update(cTag="content",sharepointIds=dict(
                listItemUniqueId=str(uuid5(child,row["path"]))))
        version=dict(id="1.0",size=3,lastModifiedDateTime="2026-01-01T00:00:00Z",
                     lastModifiedBy=dict(user=dict(id="dest")))
        evidence={"inventory.json":dict(revisions=[dict(label="1.0",bytes=3,utc="2026-01-01T00:00:00+00:00",
                                                         trustImport=True)]),
                  "resolutions.json":{"1.0":dict(destinationAuthorId="dest")}}
        def lookup(path,*,expand_versions=False):
            item=self.case.targets[path]
            if not expand_versions:
                return item
            expanded=dict(item,versions=[dict(version)],**{"@microsoft.graph.downloadUrl":"private-hint"})
            return alter(path,expanded) if alter else expanded
        self.job.optional_item.side_effect=lookup
        saved=self.enterContext(patch.object(DocumentImport,"saved",side_effect=evidence.__getitem__))
        verified=self.enterContext(patch.object(DocumentImport,"request",return_value=dict(value=[version])))
        return saved,verified

    def test_combine_only_the_second_path_and_revision_read_after_three_independent_matches(self):
        saved,versions=self.trusted_prefix()
        with patch("replacement.park") as park,patch.object(DocumentImport,"submit") as submit:
            self.assertTrue(self.check())
            park.assert_not_called()
            submit.assert_not_called()
        self.assertEqual(self.progress["sync"]["historyExpansion"],dict(requests=3,match=3,combined=31))
        self.assertEqual(versions.call_count,3)
        self.assertEqual(self.job.optional_item.call_count,68)
        self.assertEqual(saved.call_count,68)
        self.assertEqual(self.read.call_count,34)
        self.assertEqual(list(self.progress["outcomes"]),[r["id"] for r in self.rows])
        self.assertNotIn("private-hint",json.dumps(self.progress))
        self.assertTrue(all(v==dict(outcome="skipped",reason="") for v in self.progress["outcomes"].values()))
        # A later invocation with favourable historical counts must establish
        # three new independent matches before it can combine a path read.
        self.progress["outcomes"].clear()
        self.assertTrue(self.check())
        self.assertEqual(versions.call_count,6)

    def test_only_the_next_three_target_checks_overlap_final_source_observations(self):
        complete=set()
        lock=Lock()
        target_keys={row["path"]:row["id"] for row in self.rows}
        barrier=Barrier(6,timeout=4)
        calls=Counter()
        def verify(path,item):
            with lock:
                complete.add(target_keys[path])
            return item
        self.trusted_prefix(verify)
        source=self.read.side_effect
        target=self.job.optional_item.side_effect
        def observe(src,url):
            key=url.split("/items/")[1].split("?")[0]
            with lock:
                self.assertIn(key,complete)
                calls[key]+=1
            if key in ("3","4","5"):
                barrier.wait()
            return source(src,url)
        def destination(path,*,expand_versions=False):
            if not expand_versions and target_keys[path] in ("6","7","8"):
                barrier.wait()
            return target(path,expand_versions=expand_versions)
        self.read.side_effect=observe
        self.job.optional_item.side_effect=destination
        with patch("replacement.park",side_effect=AssertionError),patch.object(DocumentImport,"submit",side_effect=AssertionError):
            self.assertTrue(self.check())
        self.assertEqual(calls,Counter(row["id"] for row in self.rows))
        self.assertEqual(list(self.progress["outcomes"]),[r["id"] for r in self.rows])
        self.assertEqual(self.job.optional_item.call_count,68)
        self.job.request.assert_not_called()

    def test_changed_source_discards_the_lookahead_and_stops_before_later_rows(self):
        self.trusted_prefix()
        original=self.read.side_effect
        for error in (None,HTTPError("private",404,"gone",{},None),ImportFailure("HTTP403")):
            def confirm(src,url):
                if "/4?" in url:
                    if error:
                        raise error
                    return dict(id="4",eTag="new")
                return original(src,url)
            self.read.side_effect=confirm
            self.progress["outcomes"].clear()
            self.job.optional_item.reset_mock()
            self.assertTrue(self.check())
            self.assertEqual(list(self.progress["outcomes"]),["0","1","2","3"])
            self.assertLessEqual(self.job.optional_item.call_count,18)
            self.assertNotIn("pipeline",self.progress)
        self.job.request.assert_not_called()

    def test_error_on_last_source_reader_overrides_an_ordinary_mismatch_in_the_same_wave(self):
        self.trusted_prefix()
        source=self.read.side_effect
        def changed(src,url):
            if "/3?" in url:
                return dict(id="3",eTag="changed")
            if "/5?" in url:
                raise HTTPError("private",429,"wait",{},None)
            return source(src,url)
        self.read.side_effect=changed
        with self.assertRaises(HTTPError) as err:
            self.check()
        self.assertEqual(err.exception.code,429)
        self.assertFalse(self.progress["outcomes"])
        self.assertNotIn("historyExpansion",self.progress["sync"])

    def test_pressure_on_final_check_drains_its_three_readers_without_approving_the_next_wave(self):
        self.trusted_prefix()
        source=self.read.side_effect
        def low(src,url):
            if "/3?" in url:
                self.pressure.low=True
            return source(src,url)
        self.read.side_effect=low
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]),[str(i) for i in range(6)])
        self.assertEqual(self.read.call_count,6)
        self.assertLessEqual(self.job.optional_item.call_count,18)

    def test_only_distinct_tenants_and_fresh_matching_controls_enable_read_overlap(self):
        from history_checks import overlap_ready
        good=(Lock(),dict(requests=3,match=3))
        self.assertTrue(overlap_ready(self.job,good))
        for change in (dict(desttenant="SOURCE"),dict(desttenant=None),dict(sourcetenant="")):
            with patch.dict(self.job.state,change):
                self.assertFalse(overlap_ready(self.job,good))
        for counts in (dict(requests=2,match=2),dict(requests=3,match=3,fallback=1)):
            self.assertFalse(overlap_ready(self.job,(Lock(),counts)))

    def baseline_calls(self):
        counts=Counter()
        lock=Lock()
        original=LibraryJob.baseline_blob
        def watch(owner,row,mode=None):
            with lock:
                counts[(row["id"],mode or owner.state["versionmode"])]+=1
            return original(owner,row,mode)
        self.enterContext(patch.object(LibraryJob,"baseline_blob",watch))
        return counts

    def test_only_skip_checks_after_three_controls_can_avoid_absent_history_records(self):
        saved,versions=self.trusted_prefix()
        counts=self.baseline_calls()
        self.assertTrue(self.check())
        self.assertEqual(counts,Counter([(r["id"],"current") for r in self.rows]+
                                        [(r["id"],"history") for r in self.rows[:3]]))
        self.assertEqual(len(self.progress["outcomes"]),34)
        self.assertEqual((self.job.optional_item.call_count,self.read.call_count,
                          saved.call_count,versions.call_count),(68,34,68,3))
        self.progress["outcomes"].clear()
        self.assertTrue(self.check())
        self.assertEqual(counts[("0","history")],2)

    def test_missing_current_and_changed_current_still_find_the_history_baseline_once(self):
        self.trusted_prefix()
        for i in (3,4,5):
            row=self.rows[i]
            self.job.baseline_blob(row).upload_blob(json.dumps(dict(
                sourceetag=row["etag"],destinationid="old-"+str(i),destinationetag="original")).encode())
        missing=self.job.baseline_blob(self.rows[3],"current")
        missing.delete_blob(etag=missing.etag)
        self.save_proof(self.rows[4],sourceetag="changed")
        self.save_proof(self.rows[5],destinationetag="old-tag")
        counts=self.baseline_calls()
        self.assertTrue(self.check())
        self.assertEqual(len(self.progress["outcomes"]),34)
        for i in ("3","4","5"):
            self.assertEqual((counts[i,"current"],counts[i,"history"]),(1,1))

    def test_damaged_current_proof_or_changed_identity_stops_the_prefix_without_authorizing_a_move(self):
        self.trusted_prefix()
        self.save_proof(self.rows[3],metadataChild=str(uuid4()))
        counts=self.baseline_calls()
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]),["0","1","2"])
        self.assertEqual(counts["3","history"],0)
        self.assertNotIn("pipeline",self.progress)
        self.job.request.assert_not_called()

    def test_history_writes_keep_precedence_and_no_probe_can_authorize_replacement(self):
        self.trusted_prefix()
        row=self.rows[0]
        item=self.case.targets[row["path"]]
        self.job.baseline_blob(row).upload_blob(json.dumps(dict(
            sourceetag="prior",destinationid=item["id"],destinationetag=item["eTag"])).encode())
        counts=self.baseline_calls()
        result={}
        replacement.classify(self.job,row,item,result)
        self.assertEqual(counts,Counter({("0","history"):1}))
        self.assertEqual(result["previous"],dict(id=item["id"],etag=item["eTag"]))
        for changes in (dict(etag="changed"),dict(versions=row["versions"]*2)):
            result={}
            replacement.classify(self.job,dict(row,**changes),item,result,
                                 skip_probe=(Lock(),dict(requests=3,match=3)))
            self.assertNotIn("previous",result)
            self.assertNotEqual(result.get("outcome"),"skipped")
        self.assertEqual(counts,Counter({("0","history"):3,("0","current"):1}))

    def test_ambiguous_expansion_stops_combining_and_keeps_separate_confirmation(self):
        def paged(path,item):
            if path==self.rows[3]["path"]:
                item["versions@odata.nextLink"]="private-continuation"
            return item
        _,versions=self.trusted_prefix(paged)
        self.assertTrue(self.check())
        self.assertEqual(len(self.progress["outcomes"]),34)
        self.assertGreaterEqual(versions.call_count,32)
        self.assertEqual(self.progress["sync"]["historyExpansion"]["fallback"],1)
        self.assertNotIn("private-continuation",json.dumps(self.progress))

    def test_expanded_author_mismatch_stops_at_the_first_discrepancy(self):
        def changed(path,item):
            if path==self.rows[4]["path"]:
                item["versions"][0]["lastModifiedBy"]=dict(user=dict(id="other"))
            return item
        self.trusted_prefix(changed)
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]),["0","1","2","3"])
        self.assertEqual(self.progress["sync"]["historyExpansion"]["disagreed"],1)
        self.assertNotIn("pipeline",self.progress)
        self.job.request.assert_not_called()

    def test_changed_source_proof_can_never_supply_a_combined_skip_or_replacement(self):
        _,versions=self.trusted_prefix()
        self.save_proof(self.rows[3],sourceetag="changed")
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]),["0","1","2"])
        self.assertIn("old-3/versions"," ".join(call.args[1] for call in versions.call_args_list))
        self.assertNotIn("pipeline",self.progress)

    def test_quota_rejection_during_a_combined_check_never_commits_partial_results(self):
        def pressure(path,item):
            if path==self.rows[6]["path"]:
                raise ImportFailure("HTTP429")
            return item
        self.trusted_prefix(pressure)
        with self.assertRaisesRegex(ImportFailure,"HTTP429"):
            self.check()
        self.assertEqual(self.progress["outcomes"],{})
        self.assertNotIn("historyExpansion",self.progress["sync"])

    def source_folder(self):
        for row in self.rows:
            row.update(historyparent="live-parent",parentcount=34)
        return [dict(id=row["id"],name=row["path"],eTag=row["etag"],size=3,file={},
                     parentReference=dict(id="live-parent",driveId="src")) for row in self.rows]

    def test_one_live_source_observation_after_both_destination_observations_per_file(self):
        _,versions=self.trusted_prefix()
        folder=self.source_folder()
        def metadata(url):
            self.assertIn("/drives/src/items/live-parent/children?",url)
            self.assertEqual(self.job.optional_item.call_count,68)
            self.assertFalse(self.progress["outcomes"])
            return dict(value=list(reversed(folder)))
        self.source.metadata.side_effect=metadata
        self.assertTrue(self.check())
        self.assertEqual(versions.call_count,3)
        self.assertEqual(self.source.metadata.call_count,1)
        self.read.assert_not_called()
        self.assertEqual(list(self.progress["outcomes"]),[r["id"] for r in self.rows])

    def test_missing_and_changed_metadata_require_fresh_individual_read_and_ordered_stop(self):
        folder=self.source_folder()
        folder[2]["name"]="renamed"
        folder[6]["eTag"]="new"
        folder[3]["parentReference"]["driveId"]="elsewhere"
        folder.pop(0)
        self.source.metadata.side_effect=lambda url:dict(value=folder)
        def confirm(_,url):
            key=url.split("/items/")[1].split("?")[0]
            return dict(id=key,eTag="new" if key=="6" else "src-tag")
        self.read.side_effect=confirm
        self.assertTrue(self.check())
        self.assertEqual(list(self.progress["outcomes"]),[str(i) for i in range(6)])
        self.assertEqual(self.read.call_count,4)
        self.assertNotIn("pipeline",self.progress)

    def test_history_folder_ambiguity_falls_back_and_throttling_cannot_skip_a_row(self):
        items=self.source_folder()
        self.source.metadata.side_effect=HTTPError("private",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            self.check()
        self.assertFalse(self.progress["outcomes"])
        self.source.metadata.side_effect=lambda url:dict(value=[*items,items[-1]])
        self.read.side_effect=lambda _,url:dict(id=url.split("/items/")[1].split("?")[0],eTag="src-tag")
        self.assertTrue(self.check())
        self.assertEqual(self.read.call_count,34)
        self.assertEqual(len(self.progress["outcomes"]),34)

    def test_large_or_mixed_folders_preserve_individual_final_source_checks(self):
        self.source_folder()
        for change in (dict(parentcount=1999),dict(historyparent="elsewhere"),dict(parentcount=None)):
            self.read.reset_mock()
            self.progress["outcomes"].clear()
            with patch.dict(self.rows[-1],change):
                self.assertTrue(self.check())
                self.assertEqual(self.read.call_count,34)
                self.source.metadata.assert_not_called()

    def test_never_race_a_closed_duplicate_or_special_file(self):
        row = self.rows[3]
        def eligible():
            return list(candidates(self.progress, self.rows, self.job.settings()))
        for change in (dict(workid="1/3"),dict(serial=True),dict(omission="issue"),
                       dict(path="file 0.DOCX"),dict(path="notes.one"),dict(deltaparent="parent"),
                       dict(versions=row["versions"]*2),dict(etag="")):
            with patch.dict(row,change):
                self.assertEqual(eligible(),self.rows[:3])
        for key in ("outcomes","closedIds","exclusions"):
            mapping=self.progress if key=="outcomes" else self.progress["sync"]
            values={"3":"failed"}
            with patch.dict(mapping,{key:dict(items=values) if key=="exclusions" else values}):
                self.assertEqual(eligible(), self.rows[:3])
        self.job.optional_item.assert_not_called()

    def test_stop_on_quota_or_lease_loss_and_never_promote_partial_wave(self):
        for error in (HTTPError("private",429,"wait",{},None), ImportFailure("HTTP503")):
            self.read.side_effect = error
            with self.assertRaises(type(error)):
                self.check()
            self.assertFalse(self.progress["outcomes"])
        self.read.side_effect = lambda src, url: self.source.metadata.side_effect(url)
        self.job.guard.side_effect=[None,ImportFailure("Lost")]
        with self.assertRaises(ImportFailure):
            self.check()
        self.assertFalse(self.progress["outcomes"])

    def test_no_read_ahead_without_trust_or_with_expired_deadline_or_pressure(self):
        self.assertFalse(self.check(monotonic()-1))
        for state in (dict(sync="current"),dict(versionmode="current"),dict(limited="quota")):
            with patch.dict(self.job.state,state):
                self.assertFalse(self.check())
        with patch.dict(self.job.transfer_limits,trustImport=False):
            self.assertFalse(self.check())
        self.pressure.low = True
        self.assertFalse(self.check())
        self.job.optional_item.assert_not_called()
        self.read.assert_not_called()
