from copy import deepcopy
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4,uuid5,UUID

from copy_pressure import LocalBackoff, Pressure
from dispatch_check import publication_group,fresh_publication
from library_job import LibraryJob
from library_package import publish_ready
from pipeline_steps import publish as publish_queue
from document_import import ImportFailure


class PublicationSourceTests(TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",parallel="10",sync="current",
                   versionmode="current",destdrive="dst",sourcedrive="src",trustImport=True)
        self.job=LibraryJob(state,Mock(),Mock())
        self.job.guard=Mock(pressure=None)
        self.job.checkpoint=Mock()
        self.source=Mock()
        self.job.source=Mock(return_value=self.source)
        self.rows=[dict(id=str(n),etag=str(n),path=f"dir/{n}.txt",deltaparent="p",parentcount=10,
                        versions=[dict(bytes=3)]) for n in range(10)]
        pack=dict(state,job="group",parent=state["job"],phase="verified",importid="ok",cleaned="yes")
        self.progress=dict(inline=True,sync=dict(mode="current"),folders={"dir":{"id":"p"}},outcomes={},
                           package=dict(child="group",ids=[row["id"] for row in self.rows],**{"import":pack}))
        self.files=[]
        for row in self.rows:
            key=row["id"]
            ident=str(uuid5(UUID(state["job"]),key))
            member=dict(pack,job=ident,sourceitem=key,sourceetag=key,package="group",lastInPackage=False)
            self.progress["outcomes"][key]={"child":ident,"import":member}
            item=dict(id=key,eTag=key,name=key+".txt",file={},size=3,parentReference=dict(id="p",driveId="src"))
            item["@microsoft.graph.downloadUrl"]="private"
            self.files.append(item)
        self.source.metadata.return_value={"value":self.files}

    def group(self):
        return publication_group(self.source,"src",self.progress,self.rows)

    def test_prepublication_read_stays_local_to_one_group_and_one_second(self):
        with patch("dispatch_check.monotonic",return_value=100) as clock:
            proof=self.group()
            self.assertEqual(len(proof),10)
            self.assertNotIn("private",str(proof)+str(self.progress))
            self.job.source_publication=proof["1"]
            self.assertTrue(fresh_publication(self.job,self.rows[1]))
            self.assertFalse(fresh_publication(self.job,self.rows[1]))
            for change in (dict(id="new"),dict(path="else"),dict(etag="changed"),dict(deltaparent="other"),
                           dict(versions=[dict(bytes=4)])):
                self.job.source_publication=proof["1"]
                self.assertFalse(fresh_publication(self.job,dict(self.rows[1],**change)))
            self.job.source_publication=proof["1"]
            clock.return_value=101.01
            self.assertFalse(fresh_publication(self.job,self.rows[1]))

    def test_foreign_partial_and_changed_results_never_replace_an_item_read(self):
        self.source.metadata.return_value={"value":self.files,"@odata.nextLink":"https://elsewhere.invalid"}
        self.assertFalse(self.group())
        self.source.metadata.assert_called_once()
        for change in (dict(remoteItem={}),dict(folder={}),dict(eTag="other"),dict(name="else"),dict(size=4),
                       dict(parentReference=dict(id="other",driveId="src"))):
            records=deepcopy(self.files)
            records[0].update(change)
            self.source.metadata.return_value={"value":records}
            self.assertNotIn("0",self.group())
        self.source.metadata.side_effect=HTTPError("",429,"",{},None)
        with self.assertRaises(HTTPError):
            self.group()
        self.progress["package"]["import"]["partial"]=True
        self.assertFalse(self.group())

    def test_live_publication_group_still_reads_each_target_and_rechecks_missing_members(self):
        self.source.metadata.return_value={"value":self.files[:-1]}
        reader=self.source.independent_reader.return_value
        reader.pressure=None
        reader.metadata.return_value=dict(self.files[-1],eTag="changed")
        with patch.object(LibraryJob,"optional_item",return_value=None) as path,patch.object(
                LibraryJob,"publish") as publish,patch("dispatch_check.monotonic",return_value=100):
            self.assertTrue(publish_ready(self.job,self.progress,self.rows))
        reader.metadata.assert_called_once()
        self.assertEqual(path.call_count,9)
        self.assertEqual(publish.call_count,9)
        self.assertEqual(self.progress["outcomes"]["9"]["reason"],"SourceChangedSincePreview")
        self.assertEqual(self.progress["package"]["publicationSource"],dict(requests=1,used=9))
        self.assertNotIn("private",str(self.progress))

    def test_queue_reuses_only_fresh_observations_and_bounds_intents(self):
        for parallel,cap in (("2",2),("3",3),("10",3)):
            with self.subTest(parallel=parallel):
                self.job.state["parallel"]=parallel
                progress=deepcopy(self.progress)
                progress["batch"]=dict(documents=self.rows[:6])
                self.source.reset_mock()
                pending=[]
                def checkpoint(data):
                    pending.append(sum(1 for o in data["outcomes"].values()
                                       if o.get("publishing") and not o.get("outcome")))
                self.job.checkpoint.side_effect=checkpoint
                def publish(row,local,child,existing):
                    local["outcomes"][row["id"]]["outcome"]="created"
                with patch.object(LibraryJob,"optional_item",return_value=None) as path,patch.object(
                        LibraryJob,"publish",side_effect=publish),patch("dispatch_check.monotonic",return_value=100):
                    self.assertEqual(publish_queue(self.job,progress),0)
                self.source.metadata.assert_called_once()
                self.source.independent_reader.return_value.metadata.assert_not_called()
                self.assertEqual(max(pending),cap)
                self.assertEqual(path.call_count,6)
                self.assertEqual(progress["package"]["publicationSource"],dict(requests=1,used=6))
                self.assertNotIn("private",str(progress))

    def test_expired_queue_read_gets_a_new_observation_after_checkpoint(self):
        self.job.state["parallel"]="3"
        self.progress["batch"]=dict(documents=self.rows[:6])
        newer=deepcopy(self.files)
        newer[4]["eTag"]="changed"
        self.source.metadata.side_effect=[{"value":self.files},{"value":newer}]
        reader=self.source.independent_reader.return_value
        reader.pressure=None
        reader.metadata.return_value=newer[4]
        def publish(row,local,child,existing):
            local["outcomes"][row["id"]]["outcome"]="created"
        with patch.object(LibraryJob,"optional_item",return_value=None) as path,patch.object(
                LibraryJob,"publish",side_effect=publish),patch("dispatch_check.monotonic",return_value=100) as clock:
            def checkpoint(progress):
                if self.progress["outcomes"]["2"].get("outcome"):
                    clock.return_value=102
            self.job.checkpoint.side_effect=checkpoint
            self.assertEqual(publish_queue(self.job,self.progress),0)
        self.assertEqual(self.source.metadata.call_count,2)
        reader.metadata.assert_called_once()
        self.assertEqual(path.call_count,5)
        self.assertEqual(self.progress["outcomes"]["4"]["reason"],"SourceChangedSincePreview")
        self.assertEqual(self.progress["package"]["publicationSource"],dict(requests=2,used=5))

    def test_small_sparse_groups_have_no_extra_request(self):
        for count,folder in ((2,10),(3,150),(8,509)):
            for row in self.rows:
                row["parentcount"]=folder
            self.assertFalse(publication_group(self.source,"src",self.progress,self.rows[:count]))
        self.source.metadata.assert_not_called()

    def paired(self,count=66):
        self.job.state.update(parallel="3",sourcetenant="origin",desttenant="destination")
        pressure=Pressure()
        pressure.publishing=True
        pressure.destination_reads=Mock()
        pressure.source_reads=Mock()
        self.job.guard.pressure=self.source.pressure=self.source.independent_reader.return_value.pressure=pressure
        pack=self.progress["package"]
        for n in range(10,count):
            key=str(n)
            self.rows.append(dict(self.rows[0],id=key,etag=key,path="dir/"+key+".txt"))
            self.files.append(dict(self.files[0],id=key,eTag=key,name=key+".txt"))
            ident=str(uuid5(UUID(self.job.job),key))
            member=dict(self.progress["outcomes"]["0"]["import"],sourceitem=key,sourceetag=key,job=ident)
            self.progress["outcomes"][key]={"child":ident,"import":member}
            pack["ids"].append(key)
        for row in self.rows:
            row["parentcount"]=2000
        self.progress["batch"]=dict(documents=self.rows)
        self.progress["sync"]["timing"]={}
        return pressure

    def recovering(self):
        pressure=self.paired(228)
        self.job.state["parallel"]="1"
        for i,(row,item) in enumerate(zip(self.rows,self.files)):
            row["path"]=f"dir/{i}.eml"
            item["name"]=f"{i}.eml"
            member=self.progress["outcomes"][str(i)]
            member["import"]["cleaned"]="yes"
            member["import"]["lastInPackage"]=i==227
            if i<200:
                member["outcome"]="created"
        pressure.source_reads.metadata.side_effect=lambda _,url:self.files[int(url.split("?")[0].rsplit("/",1)[1])]
        return pressure

    @staticmethod
    def record_move(row,local,child,found):
        local["outcomes"][row["id"]]["outcome"]="conflicted" if found else "created"

    def test_one_move_only_after_24_new_successes_pairs_reads_and_excludes_cleanup(self):
        pressure=self.recovering()
        gates={i:Barrier(2,timeout=4) for i in range(224,227)}
        def metadata(reader,url):
            i=int(url.split("?")[0].rsplit("/",1)[1])
            self.assertEqual("paired_reads" in vars(self.job),i in gates)
            if i in gates:
                gates[i].wait()
            return self.files[i]
        def path(name):
            i=int(name.split("/")[1].split(".")[0])
            if i in gates:
                gates[i].wait()
        pressure.source_reads.metadata.side_effect=metadata
        with patch("pipeline_store.download_pause",return_value=0) as check,patch.object(
                self.job,"optional_item",side_effect=path) as paths,patch.object(
                self.job,"publish",side_effect=self.record_move) as moves:
            self.assertEqual(publish_queue(self.job,self.progress),0)
        check.assert_called_once_with(self.job)
        self.assertEqual((moves.call_count,paths.call_count,pressure.source_reads.metadata.call_count),(28,28,28))
        self.assertEqual([int(call.args[0]["id"]) for call in moves.call_args_list],list(range(200,228)))
        self.assertEqual(self.job.state["parallel"],"1")
        self.assertEqual(self.job.checkpoint.call_count,56)
        report=self.progress["package"]["singleLaneReads"]
        self.assertEqual((report["sequential"]["count"],report["overlap"]["count"]),(24,3))
        self.assertFalse({"publication_times","paired_reads","publication_reader_pool"} & vars(self.job).keys())
        self.assertNotIn("private",str(self.progress))

    def test_single_move_source_change_resets_streak_and_never_ignores_a_collision(self):
        self.recovering()
        self.files[224]["eTag"]="changed"
        def path(name):
            self.assertEqual("paired_reads" in vars(self.job),name=="dir/224.eml")
            return {"id":"other"} if name=="dir/225.eml" else None
        with patch("pipeline_store.download_pause",return_value=0),patch.object(
                self.job,"optional_item",side_effect=path),patch.object(self.job,"publish",side_effect=self.record_move):
            self.assertEqual(publish_queue(self.job,self.progress),0)
        self.assertEqual(self.progress["outcomes"]["224"]["reason"],"SourceChangedSincePreview")
        self.assertEqual(self.progress["outcomes"]["225"]["outcome"],"conflicted")
        self.assertNotIn("overlap",self.progress["package"]["singleLaneReads"])

    def test_no_single_lane_pair_on_outstanding_intent_low_quota_or_active_advisory(self):
        pressure=self.recovering()
        for kind in ("intent","low","advisory","soft","other"):
            with self.subTest(kind=kind):
                local=deepcopy(self.progress)
                pressure.low=kind=="low"
                if kind=="intent":
                    local["outcomes"]["224"]["publishing"]=True
                if kind=="other":
                    local["outcomes"]["224"]["import"]["package"]="foreign"
                if kind=="soft":
                    self.job.resume_publication_at=10**11
                with patch("pipeline_store.download_pause",return_value=10**11 if kind=="advisory" else 0),patch.object(
                        self.job,"optional_item",return_value=None),patch.object(self.job,"publish",side_effect=self.record_move):
                    self.assertEqual(publish_queue(self.job,local),0)
                self.assertNotIn("overlap",local["package"].get("singleLaneReads",{}))
                vars(self.job).pop("resume_publication_at",None)

    def test_single_lane_checks_join_on_pressure_and_leave_no_live_reader(self):
        pressure=self.recovering()
        target=Event()
        def path(name):
            if name=="dir/224.eml":
                target.set()
                raise ImportFailure("HTTP403")
        def metadata(reader,url):
            i=int(url.split("?")[0].rsplit("/",1)[1])
            if i==224:
                self.assertTrue(target.wait(3))
                pressure.observe(503,{"Retry-After":"120"},"source-info")
                raise HTTPError("",503,"",{},None)
            return self.files[i]
        pressure.source_reads.metadata.side_effect=metadata
        with patch("pipeline_store.download_pause",return_value=0),patch.object(
                self.job,"optional_item",side_effect=path),patch.object(self.job,"publish",side_effect=self.record_move) as moves:
            with self.assertRaises(LocalBackoff):
                publish_queue(self.job,self.progress)
        self.assertEqual((moves.call_count,pressure.status,pressure.delay),(24,503,120))
        self.assertFalse({"publication_times","paired_reads","publication_reader_pool"} & vars(self.job).keys())
        self.assertNotIn("publishing",self.progress["outcomes"]["224"])

    def test_expired_503_needs_a_later_clean_owner_sample_after_new_progress(self):
        self.recovering()
        self.job.state.update(kind="library",phase="preparing",submitter="owner",limited="HTTP503",downloadsample="900")
        fresh=dict(self.job.state,limited="",downloadsample="980",pipelinestages="verify,readback")
        for change in ({},dict(limited="HTTP503"),dict(downloadsample="900"),dict(downloadsample="9971"),
                       dict(retryafter="pending"),dict(pipelinestages="verify,verify"),
                       dict(sync="history"),dict(job="other"),dict(destdrive="other"),dict(submitter="other"),
                       dict(diagnostics='{"flowpause":"shared"}'),dict(diagnostics="invalid")):
            local=deepcopy(self.progress)
            with self.subTest(change=change),patch("pipeline_steps.time",return_value=1000),patch(
                    "pipeline_store.download_pause",return_value=0),patch("job_worker.control_properties") as control,patch.object(
                    self.job,"optional_item",return_value=None),patch.object(self.job,"publish",side_effect=self.record_move):
                control.return_value.metadata=dict(fresh,**change)
                self.assertEqual(publish_queue(self.job,local),0)
                control.assert_called_once()
            self.assertEqual("overlap" in local["package"]["singleLaneReads"],not change)
            self.assertEqual(self.job.state["limited"],"HTTP503")
        self.job.state["limited"]="HTTP429"
        with patch("job_worker.control_properties") as control,patch.object(
                self.job,"optional_item",return_value=None),patch.object(self.job,"publish",side_effect=self.record_move):
            self.assertEqual(publish_queue(self.job,self.progress),0)
        control.assert_not_called()
        self.assertNotIn("singleLaneReads",self.progress["package"])

    def test_forced_provider_check_honors_a_new_pause_before_any_more_work(self):
        from pipeline_worker import SharedPressure
        previous=self.recovering()
        pressure=SharedPressure(self.job)
        pressure.refresh=10**11
        pressure.publishing=True
        pressure.source_reads=previous.source_reads
        pressure.destination_reads=previous.destination_reads
        self.job.guard.pressure=self.source.pressure=pressure
        for hard in (True,False):
            local=deepcopy(self.progress)
            with self.subTest(hard=hard),patch("pipeline_store.deadline",side_effect=[10**11] if hard else [0,10**11]),patch.object(
                    self.job,"optional_item",return_value=None),patch.object(self.job,"publish",side_effect=self.record_move) as moves:
                if hard:
                    with self.assertRaises(LocalBackoff):
                        publish_queue(self.job,local)
                    pressure.status=pressure.shared_until=0
                else:
                    self.assertGreater(publish_queue(self.job,local),0)
                self.assertEqual(moves.call_count,24)
                self.assertNotIn("publishing",local["outcomes"]["224"])

    def test_pair_both_reads_per_member_and_preserve_collisions_and_source_changes(self):
        pressure=self.paired()
        gates=[Barrier(2,timeout=4) for _ in self.rows]
        existing={"id":"external"}
        def metadata(reader,url):
            index=int(url.split("?")[0].rsplit("/",1)[1])
            gates[index].wait()
            return self.files[index] if index!=7 else dict(self.files[index],eTag="new")
        def path(name):
            index=int(name.split("/")[1].split(".")[0])
            gates[index].wait()
            return existing if index==15 else None
        def publish(row,local,child,found):
            self.assertNotEqual(row["id"],"7")
            self.assertIs(found,existing if row["id"]=="15" else None)
            local["outcomes"][row["id"]]["outcome"]="conflicted" if found else "created"
        pressure.source_reads.metadata.side_effect=metadata
        with patch.object(LibraryJob,"optional_item",side_effect=path) as paths,patch.object(
                LibraryJob,"publish",side_effect=publish) as moves:
            self.assertEqual(publish_queue(self.job,self.progress),0)
        self.assertEqual((paths.call_count,pressure.source_reads.metadata.call_count,moves.call_count),(66,66,65))
        self.assertEqual(self.progress["outcomes"]["7"]["reason"],"SourceChangedSincePreview")
        self.assertEqual(self.progress["outcomes"]["15"]["outcome"],"conflicted")
        self.assertNotIn("publication_reader_pool",vars(self.job))
        self.assertNotIn("private",str(self.progress))

    def test_path_error_drains_the_reader_and_does_not_ignore_remote_backoff(self):
        pressure=self.paired()
        failed=Event()
        def metadata(reader,url):
            self.assertTrue(failed.wait(3))
            pressure.observe(429,{"Retry-After":"17"},"source-info")
            raise HTTPError("",429,"",{},None)
        def path(name):
            failed.set()
            raise ImportFailure("HTTP403")
        pressure.source_reads.metadata.side_effect=metadata
        with patch.object(LibraryJob,"optional_item",side_effect=path),patch.object(LibraryJob,"publish") as moves:
            with self.assertRaises(LocalBackoff):
                publish_queue(self.job,self.progress)
        moves.assert_not_called()
        self.assertEqual(pressure.status,429)
        self.assertGreaterEqual(pressure.delay,17)
        self.assertNotIn("publication_reader_pool",vars(self.job))

    def test_pressure_keeps_the_serial_source_check_first(self):
        pressure=self.paired()
        pressure.low=True
        pressure.source_reads.metadata.return_value=dict(self.files[0],eTag="changed")
        with patch.object(LibraryJob,"optional_item") as paths,patch.object(LibraryJob,"publish") as moves:
            self.assertEqual(publish_queue(self.job,self.progress),0)
        paths.assert_not_called()
        moves.assert_not_called()

    def test_slow_source_discards_an_early_absence_and_retains_a_visible_collision(self):
        pressure=self.paired()
        self.job.publication_times={}
        pressure.source_reads.metadata.return_value=self.files[0]
        from concurrent.futures import ThreadPoolExecutor
        seen={"id":"external"}
        with ThreadPoolExecutor(max_workers=1) as self.job.paired_reads,patch.object(
                self.job,"optional_item",side_effect=[None,seen]),patch(
                    "library_job.time.perf_counter_ns",side_effect=[0,1_000_000_001,0,1_000_000_001]):
            self.assertEqual(self.job.publication_reads(self.source,"url",self.rows[0]),(self.files[0],False,None))
            self.assertEqual(self.job.publication_reads(self.source,"url",self.rows[0]),(self.files[0],True,seen))

    def test_skip_parallel_reads_for_same_tenant_or_outside_fresh_current_groups(self):
        self.paired()
        for state,work,changes in ((dict(desttenant="ORIGIN"),{},{}), (dict(sync="history"),{},{}),
                ({},dict(historyStaging=True),{}), ({},dict(deferred={"k":"failed"}),{}),
                ({},dict(ids=["k"]),{}), ({},{},dict(partial=True)), ({},{},dict(trustImport=False))):
            def serial(job,progress):
                self.assertNotIn("publication_reader_pool",vars(job))
            pack=self.progress["package"]
            with self.subTest(state=state,work=work,changes=changes),patch.dict(self.job.state,state), \
                    patch.dict(pack,work),patch.dict(pack["import"],changes),patch("pipeline_steps.publish_groups",serial):
                publish_queue(self.job,self.progress)
