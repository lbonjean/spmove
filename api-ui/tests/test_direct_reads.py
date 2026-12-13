from unittest import TestCase
from unittest.mock import Mock, patch
from threading import Barrier

from notebook_check import classify
from trial_import import prepare_current


class DirectReadTests(TestCase):
    def test_candidate_requires_complete_subtree_and_exactly_one_index(self):
        source=Mock()
        def file(parent,name):
            return {"parentReference":{"id":parent},"file":{},"name":name}
        folder={"id":"nested","folder":{},"parentReference":{"id":"root"}}
        root=[folder,file("root","toc.onetoc2")]
        nested=[file("nested","section.one"),file("nested","index.onetoc2")]
        for children,expected in [(nested,"candidate"),(nested[:1],"mixed"),(nested+nested,"mixed"),
                                  (nested+[file("nested","extra.docx")],"mixed"),
                                  ([file("foreign","index.onetoc2")],"unknown")]:
            source.collection.side_effect=[root,children]
            self.assertEqual(classify(source,"drive","root",[3],set()),expected)
        source.collection.side_effect=[root]
        self.assertEqual(classify(source,"drive","root",[1],set()),"unknown")

    def test_current_reads_overlap_but_preserve_identity_and_buffer_bound(self):
        members=[Mock(state=dict(sourcesite="site",sourcedrive="drive",sourceitem=str(i),sourceetag=str(i)))
                 for i in range(9)]
        source=Mock()
        source.independent_reader.side_effect=lambda: object()
        barrier=Barrier(4,timeout=4)
        def read(reader,site,drive,item,mode,buffer,expected_etag,trust_import=False):
            self.assertEqual(expected_etag,item)
            if int(item)<4:
                barrier.wait()
            return item
        with patch("trial_import.inventory",side_effect=read):
            prepare_current(members,source,"api",{})
        self.assertEqual(source.independent_reader.call_count,4)
        self.assertEqual([m.prepare_source.call_args.args[-1] for m in members],list(map(str,range(9))))
        self.assertEqual(sum({id(m.buffer):m.buffer["remaining"] for m in members}.values()),16*1024*1024)
        for child in members:
            child.prepare_source.reset_mock()
        with patch("trial_import.inventory",side_effect=TimeoutError),self.assertRaises(TimeoutError):
            prepare_current(members,source,"api",{})
        for child in members:
            child.prepare_source.assert_not_called()

    def test_isolate_only_bad_read_before_dispatch_and_regroup_other_files(self):
        import library_package
        from uuid import uuid4
        members=[Mock(state=dict(sourcesite="site",sourcedrive="drive",sourceitem=str(i),sourceetag=str(i)))
                 for i in range(5)]
        def read(reader,site,drive,item,**kwargs):
            if item=="2":
                raise ValueError("Revision size changed or transfer was incomplete")
        with patch("trial_import.inventory",side_effect=read),self.assertRaises(ValueError) as failed:
            prepare_current(members,Mock(),"api",{})
        self.assertEqual(failed.exception.member_index,2)
        keys=[str(i) for i in range(5)]
        package={"ids":keys,"child":str(uuid4()),"import":{"phase":"preparing","job":str(uuid4())}}
        docs=[{"id":key} for key in keys]
        progress=dict(batch={"documents":docs},package=package,
                      outcomes={k:{"import":{"phase":"preparing","job":str(uuid4())}} for k in keys})
        with patch("library_document.advance",side_effect=failed.exception):
            library_package.advance(Mock(),progress)
        self.assertEqual(progress["outcomes"],{"2":{}})
        self.assertEqual(docs[2]["workid"],"2/individual")
        self.assertEqual(docs[0]["workid"],"0/regroup")

    def test_notebook_root_precedes_an_index_emitted_from_a_nested_group(self):
        from notebook_check import check
        job=Mock(state={"sourcedrive":"drive"})
        source=job.source.return_value
        source.metadata.side_effect=[
            dict(id="a",eTag="v",parentReference=dict(id="root",driveId="drive")),
            dict(id="root",package={"type":"oneNote"}),
            dict(id="b",eTag="v",parentReference=dict(id="child",driveId="drive"))]
        source.collection.side_effect=[
            [dict(id="child",folder={},parentReference={"id":"root"}),
             dict(name="a.onetoc2",file={},parentReference={"id":"root"})],
            [dict(name="b.onetoc2",file={},parentReference={"id":"child"})]]
        rows=[dict(path="book/group/b.onetoc2",id="b",etag="v"),dict(path="book/a.onetoc2",id="a",etag="v")]
        self.assertEqual(check(job,dict(documents=rows,outcomes={k:dict(outcome="failed") for k in ("a","b")})),
                         "candidate=1,tagged=1")

    def test_readback_refills_a_free_slot_before_the_slow_peer_finishes(self):
        from library_package import Package
        from threading import Event
        third = Event()
        ids = list("abc")
        states = {key:{"import":{"phase":"preparing"}} for key in ids}
        progress = dict(package={"ids":ids},outcomes=states)
        package = Mock(progress=progress,lanes=2,members=[Mock() for _ in ids])
        def read(key,record,recovering):
            if key=="a":
                self.assertTrue(third.wait(3))
            if key=="c":
                third.set()
            record("verified",destinationetag=key)
        for key,child in zip(ids,package.members):
            child.read_back.side_effect=lambda *a,key=key,**kw:read(key,*a,**kw)
        save=Mock()
        Package.read_back(package,save)
        save.assert_called_once_with("verified")
        self.assertEqual(package.job_owner.checkpoint.call_count,2)
        self.assertEqual([states[k]["import"]["destinationetag"] for k in ids],ids)

    def test_readback_stops_admission_on_error_and_preserves_successful_peers(self):
        from library_package import Package
        from trial_import import TrialError
        ids=list("abc")
        progress=dict(package={"ids":ids},outcomes={k:{"import":{"phase":"preparing"}} for k in ids})
        package=Mock(progress=progress,lanes=1,members=[Mock() for _ in ids])
        package.members[0].read_back.side_effect=lambda record,recovering:record("verified")
        package.members[1].read_back.side_effect=TrialError("HTTP429","120")
        save=Mock()
        with self.assertRaisesRegex(TrialError,"HTTP429"):
            Package.read_back(package,save)
        package.members[2].read_back.assert_not_called()
        self.assertEqual(progress["outcomes"]["a"]["import"]["phase"],"verified")
        save.assert_not_called()

    def test_completed_import_reads_four_at_once_and_resumes_only_incomplete_members(self):
        from library_package import Package
        from trial_import import TrialError
        from threading import get_ident
        owner=get_ident()
        barrier=Barrier(4,timeout=4)
        ids=list("abcd")
        states={key:{"import":{"phase":"preparing"}} for key in ids}
        progress=dict(package={"ids":ids},outcomes=states)
        package=Mock(progress=progress,members=[Mock() for _ in ids])
        package.job_owner.checkpoint.side_effect=lambda p:self.assertEqual(get_ident(),owner)
        def read(key,record,recovering):
            self.assertFalse(recovering)
            barrier.wait()
            if key=="b":
                raise TrialError("HTTP429","120")
            record("verified",destinationetag=key)
        for key,child in zip(ids,package.members):
            child.read_back.side_effect=lambda *a,key=key,**kw:read(key,*a,**kw)
        save=Mock()
        with self.assertRaisesRegex(TrialError,"HTTP429"):
            Package.read_back(package,save)
        save.assert_not_called()
        package.job_owner.checkpoint.assert_called_once()
        self.assertEqual(states["b"]["import"]["phase"],"preparing")
        package.members[1].read_back.side_effect=lambda record,recovering:record("verified",destinationetag="b")
        Package.read_back(package,save)
        save.assert_called_once_with("verified")
        self.assertEqual([states[k]["import"]["destinationetag"] for k in ids],ids)
        self.assertEqual([child.read_back.call_count for child in package.members],[1,2,1,1])

    def test_group_publication_preserves_unknown_target_and_retries_only_the_unfinished_member(self):
        from library_job import LibraryJob
        from library_package import publish_ready
        from uuid import uuid4,uuid5,UUID
        from trial_import import TrialError
        from threading import get_ident
        from copy import deepcopy
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",destdrive="dst",sourcedrive="src")
        job=LibraryJob(state,Mock(),Mock())
        job.guard=Mock()
        job.source=Mock(return_value=Mock())
        owner=get_ident()
        snapshots=[]
        def checkpoint(progress):
            self.assertEqual(get_ident(),owner)
            snapshots.append(deepcopy(progress))
        job.checkpoint=checkpoint
        rows=[dict(path=k+".txt",id=k,etag=k,versions=[dict(bytes=3)]) for k in "abcd"]
        progress=dict(inline=True,sync=dict(mode="current"),folders={"":{"id":"root"}},outcomes={},warnings={})
        for row in rows:
            key=row["id"]
            child=str(uuid5(UUID(job.job),key))
            data=dict(state,job=child,parent=job.job,phase="verified",sourceitem=key,sourceetag=key,
                      lastInPackage=key=="d",package="group",cleaned="yes",destinationetag="stable")
            progress["outcomes"][key]={"child":child,"import":data}
        readers=job.source.return_value.independent_reader
        barrier=Barrier(3,timeout=4)
        def read(url):
            barrier.wait()
            self.assertTrue(all(snapshots[0]["outcomes"][k]["publishing"] for k in "abc"))
            return {"eTag":url.split("/items/")[1].split("?")[0]}
        readers.return_value.metadata.side_effect=read
        def optional(worker,path):
            if path=="c.txt":
                raise TrialError("HTTP429","20")
            if path=="b.txt":
                return {"id":"unknown","sharepointIds":{"listItemUniqueId":"unrelated"}}
            return None
        with patch.object(LibraryJob,"optional_item",autospec=True,side_effect=optional), \
                patch("trial_import.Trial.saved",return_value=dict(target=dict(fileId="wanted"),name="a.txt",folderId="folder")), \
                patch.object(LibraryJob,"request",side_effect=[dict(sharepointIds=dict(listItemUniqueId="wanted"),
                    id="item",eTag="stable"),TrialError("HTTP412")]) as requests, \
                patch("trial_import.Trial.submit") as submit:
            with self.assertRaisesRegex(TrialError,"HTTP429"):
                publish_ready(job,progress,rows)
            submit.assert_not_called()
            self.assertEqual(requests.call_count,2)
            move=requests.call_args
            self.assertEqual(move.kwargs["etag"],"stable")
            self.assertIn("conflictBehavior=fail",move.args[1])
            self.assertEqual(len(snapshots),2)
            self.assertEqual([snapshots[1]["outcomes"][k].get("outcome") for k in "abcd"],
                             ["conflicted","conflicted",None,None])
            self.assertNotIn("publishing",progress["outcomes"]["d"])
            self.assertFalse(publish_ready(job,progress,rows[2:]))

    def test_encrypted_staging_preserves_order_identity_and_error_boundary(self):
        from trial_import import stage_current, TrialError
        barrier=Barrier(4,timeout=4)
        def stage(source,rows,container,key,drive,parent,prefix):
            barrier.wait()
            self.assertEqual(parent,"package")
            self.assertEqual(prefix,rows["itemId"]+"-")
            return prefix
        members=[Mock(job=str(i)) for i in range(4)]
        prepared=[(dict(itemId=m.job,revisions=[dict(bytes=3)]),m.job) for m in members]
        for m in members:
            m.stage_content.side_effect=stage
        args=(Mock(job="package"),members,prepared,Mock(),Mock(),b"",{})
        self.assertEqual([x[1] for x in stage_current(*args)],["0-","1-","2-","3-"])
        for m in members:
            m.guard.assert_called_once()
            m.stage_content.side_effect=None
        members[1].stage_content.side_effect=TrialError("StagedRevisionMismatch")
        with self.assertRaisesRegex(TrialError,"StagedRevisionMismatch"):
            stage_current(*args)
        members[1].job="0"
        with self.assertRaisesRegex(TrialError,"InvalidPackageMembers"):
            stage_current(*args)

    def test_pre_dispatch_check_identifies_the_changed_member(self):
        from trial_import import verify_before_dispatch,TrialError
        source=Mock()
        source.metadata.return_value={"eTag":"same"}
        members=[Mock(state=dict(sourcedrive="drive",sourceitem=str(i),sourceetag="same")) for i in range(5)]
        verify_before_dispatch(source,members)
        self.assertEqual(source.metadata.call_count,5)
        members[3].state["sourceetag"]="different"
        with self.assertRaisesRegex(TrialError,"SourceChangedSincePreview") as failed:
            verify_before_dispatch(source,members)
        self.assertEqual(failed.exception.member_index,3)

    def test_current_groups_keep_size_and_name_limits(self):
        from library_package import candidates
        small=[dict(path=str(i),versions=[dict(bytes=1024)]) for i in range(40)]
        self.assertEqual(len(candidates(small,32)),32)
        small[18]["path"]="other/0"
        self.assertEqual(len(candidates(small,32)),18)
        small[3]["versions"][0]["bytes"]=100_000_000
        self.assertEqual(len(candidates(small,32)),3)

    def test_timing_counts_cipher_cpu_only_while_encryption_runs(self):
        from trial_import import upload_encrypted
        from copy_timing import summary
        ticks=[0]
        def chunks():
            for chunk in (b"payload",b"data"):
                ticks[0]+=10_000_000_000
                yield chunk
        def clock():
            ticks[0]+=1_000_000
            return ticks[0]
        container=Mock()
        container.get_blob_client.return_value.upload_blob.side_effect=lambda stream,**kw:list(stream)
        with patch("trial_import.time.thread_time_ns",side_effect=clock):
            cost=upload_encrypted(container,"private",chunks(),bytes(32))
        self.assertEqual(summary({"timing":{"crypto":cost}}),"crypto=4")

    def test_prefetch_only_in_wait_and_reuse_only_the_bound_source_revision(self):
        import next_reads
        from library_package import Package
        from uuid import uuid4
        job=Mock(state={"sourcesite":"s","sourcedrive":"d"},read_deadline=float("inf"),job=str(uuid4()))
        job.next_for=None
        rows=[dict(path=i,id=i,etag="t",versions=[{"bytes":3}]) for i in "abc"]
        progress=dict(inline=True,sync=dict(mode="current",timing={}),folders={"":{"id":"root"}},
                      batch={"documents":rows},outcomes={"a":{}},package=dict(child="k",ids=["a"]))
        def read(source,site,drive,item,mode,buffer,expected_etag):
            buffer["payloads"]["url"]=b"abc"
            return {"itemId":item}
        with patch("next_reads.inventory",side_effect=read) as fetch:
            next_reads.read_ahead(job,progress,4)
            fetch.assert_not_called()
            progress["package"]["import"]=dict(phase="submitted",importid="ok")
            next_reads.read_ahead(job,progress,4)
            next_reads.read_ahead(job,progress,4)
            self.assertEqual(fetch.call_count,2)
        self.assertNotIn("payloads",str(progress))
        progress["package"]["ids"]=["b","c"]
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",phase="preparing",
                   versionmode="current",**job.state)
        for key in "bc":
            progress["outcomes"][key]={"import":dict(state,sourceitem=key,sourceetag="t" if key=="b" else "new")}
        package=Package(state,job,progress)
        for child in package.members:
            child.prepare_source=Mock(side_effect=lambda *a:a[-1])
        with patch("trial_import.inventory",return_value={"itemId":"fresh"}) as read_now:
            result=prepare_current(package.members,Mock(),"api",{},progress["sync"]["timing"])
            read_now.assert_called_once()
            self.assertEqual(read_now.call_args.kwargs["expected_etag"],"new")
        self.assertEqual(result,[{"itemId":"b"},{"itemId":"fresh"}])
        self.assertEqual(progress["sync"]["timing"]["reused"],1)
        self.assertEqual(package.members[0].buffer["payloads"]["url"],b"abc")
