from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4,uuid5,UUID

from dispatch_check import publication_group,fresh_publication
from library_job import LibraryJob
from library_package import publish_ready
from pipeline_steps import publish as publish_queue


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
