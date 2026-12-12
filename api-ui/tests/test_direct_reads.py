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
        def read(reader,site,drive,item,mode,buffer,expected_etag):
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
