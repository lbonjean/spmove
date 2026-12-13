import hashlib
import io
import os
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4

import download_check
import pipeline_steps
from library_job import LibraryJob
from library_package import Package, initialize
from test_library_copy import Blobs
from trial_import import Trial


class Source:
    def __init__(self):
        self.items = [dict(id=str(n),eTag="tag",size=3,file={}) for n in range(40)]
        self.opened = []
        self.after = []
        self.listing = self.items
        self.pressure = None

    def collection(self,url):
        if "/drives?" in url:
            return [dict(id="src")]
        assert url.endswith("/versions")
        return [dict(id="1.0",size=3,lastModifiedBy=dict(user=dict(id="author")),
                     lastModifiedDateTime="2026-01-02T03:04:05Z")]

    def independent_reader(self):
        return self

    def open(self,url):
        assert url.endswith("/content")
        self.opened.append(url)
        return io.BytesIO(b"abc")

    def metadata(self,url):
        self.after.append(url)
        if "/children?" in url:
            return dict(value=self.listing)
        return self.items[int(url.split("/items/")[1].split("?")[0])]


@patch.dict(os.environ,SOURCE_TENANT_ID="tenant")
class DownloadCheckTests(TestCase):
    def setUp(self):
        self.source = Source()
        self.blobs = Blobs()
        self.rows = [dict(id=str(n),path=f"dir/{n}.txt",etag="tag",workid=f"0/{n}",
                          versions=[dict(bytes=3)],deltaparent="folder",parentcount=40) for n in range(40)]
        job = LibraryJob(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",
            sync="current",versionmode="current",sourcesite="site",sourcedrive="src",destdrive="dst"),
            self.blobs,Mock())
        job._source = self.source
        job.guard = Mock(pressure=None)
        job.transfer_limits = dict(trustImport=True)
        self.progress = dict(batch=dict(documents=self.rows),outcomes={},sync=dict(mode="current"))
        initialize(job,self.progress,self.rows)
        self.work = self.progress["package"]
        self.package = Package(dict(job.state,job=self.work["child"],phase="preparing"),job,self.progress)

    def test_one_postcheck_after_all_reads_before_any_commit(self):
        lookup = self.source.metadata
        def verify(url):
            self.assertEqual(len(self.source.opened),40)
            self.assertTrue(all(b.data is None for b in self.blobs.blobs.values()))
            return lookup(url)
        self.source.metadata = verify
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.source.after),1)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=40))
        for child in self.package.members:
            evidence = child.saved("inventory.json")["revisions"][0]
            self.assertNotIn("sha256",evidence)
            self.assertTrue(evidence["trustImport"])
            self.assertFalse(child.buffer)
            blob = self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat")
            self.assertEqual(blob.data,b"abc")

    def test_published_projection_is_measured_but_does_not_replace_versions_or_persist_raw_fields(self):
        for n in range(40,70):
            self.rows.append(dict(self.rows[0],id=str(n),workid=f"0/{n}",path=f"dir/{n}.txt"))
            self.source.items.append(dict(self.source.items[0],id=str(n)))
        for row,item in zip(self.rows,self.source.items):
            row["parentcount"]=70
            item.update(name=row["path"].split("/")[-1],parentReference=dict(id="folder",driveId="src"),
                        lastModifiedBy=dict(user=dict(id="author")),lastModifiedDateTime="2026-01-02T03:04:05Z",
                        publication=dict(level="published",versionId="1.0"))
            item["@microsoft.graph.downloadUrl"]="private-value"
        self.source.items[0]["publication"]["level"]="checkout"
        self.source.items[1]["publication"]["versionId"]="2.0"
        self.source.items[2]["lastModifiedDateTime"]="2026-01-02T03:04:06Z"
        self.source.items[3]["lastModifiedBy"]["user"]["id"]="other"
        del self.source.items[4]["publication"]
        self.source.items[5]["parentReference"]["driveId"]="foreign"
        self.source.items[6]["lastModifiedBy"]="malformed"
        job=self.package.job_owner
        self.progress["outcomes"]={}
        initialize(job,self.progress,self.rows)
        work=self.progress["package"]
        package=Package(dict(job.state,job=work["child"],phase="preparing",trustImport=True),job,self.progress)
        self.assertEqual(pipeline_steps.download(package),0)
        self.assertEqual(len(self.source.opened),70)
        self.assertEqual(len(self.source.after),1)
        self.assertIn("publication",self.source.after[0])
        self.assertEqual(work["revisioncheck"],dict(draft=1,label=1,time=1,author=1,missing=1,
                                                    identity=1,incomplete=1,match=63))
        self.assertNotIn("private-value",str(self.progress))
        self.assertNotIn("private-value",str([b.data for b in self.blobs.blobs.values()]))
        for child in package.members:
            revision=child.saved("inventory.json")["revisions"][0]
            self.assertEqual(revision["authorId"],"author")
            self.assertEqual(revision["label"],"1.0")

    def test_changed_omitted_and_partial_observations_require_direct_check(self):
        self.source.items[1]["eTag"]="changed"
        self.source.items[2]["size"]=4
        self.source.listing = [dict(r) for r in self.source.items[1:]]
        del self.source.listing[2]["file"]
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=36))
        self.assertEqual(len(self.source.after),5)
        self.assertEqual(self.work["deferred"],{"1":"RevisionChanged","2":"RevisionChanged"})
        self.assertEqual(len(self.work["ids"]),38)
        for child in self.package.members[1:3]:
            self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)

    def test_untrusted_continuation_does_not_authorize_any_group_member(self):
        lookup = self.source.metadata
        def fetch(url):
            result = lookup(url)
            if "/children?" in url:
                result["@odata.nextLink"]="https://other.invalid/private"
            return result
        self.source.metadata = fetch
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=0))
        self.assertEqual(len(self.source.after),41)

    def test_throttle_cannot_commit_buffered_bytes_or_fall_back_to_individual_reads(self):
        self.source.metadata=Mock(side_effect=HTTPError("test",429,"",{},None))
        with self.assertRaises(HTTPError),patch.object(Trial,"report") as report:
            pipeline_steps.download(self.package)
        report.assert_not_called()
        self.source.metadata.assert_called_once()
        self.assertTrue(all(b.data is None for b in self.blobs.blobs.values()))

    def test_file_read_errors_before_dispatch_keep_healthy_members_and_never_log_the_url(self):
        open_content=self.source.open
        versions=self.source.collection
        metadata=self.source.metadata
        self.source.listing=self.source.items[1:]
        def direct(url):
            if "/items/0?" in url:
                raise HTTPError("private",404,"private",{},None)
            return metadata(url)
        def body(url):
            if "/items/1/" in url:
                raise HTTPError("private",403,"private",{},None)
            return open_content(url)
        def collection(url):
            if "/items/2/" in url:
                return []
            if "/items/3/" in url:
                raise HTTPError("private",410,"private",{},None)
            return versions(url)
        self.source.open=body
        self.source.collection=collection
        self.source.metadata=direct
        assigned=list(self.work["ids"])
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertTrue(pipeline_steps.selection_valid(self.progress,assigned))
        self.assertEqual(self.work["ids"],assigned[4:])
        self.assertEqual(self.work["deferred"],{"0":"SourceItemNotFound","1":"SourceItemForbidden",
                                                "2":"InvalidRevisionList","3":"SourceItemGone"})
        self.assertNotIn("private",str(self.progress))
        for i,child in enumerate(self.package.members):
            blob=self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat")
            self.assertEqual(blob.data,None if i<4 else b"abc")

    def test_file_level_throttle_and_transient_errors_never_exclude_a_member(self):
        for code in (401,429,500,503):
            self.source.open=Mock(side_effect=HTTPError("private",code,"",{},None))
            with self.assertRaises(HTTPError) as err:
                pipeline_steps.download(self.package)
            self.assertEqual(err.exception.code,code)
            self.assertNotIn("deferred",self.work)
            self.assertEqual(len(self.work["ids"]),40)

    def test_bad_version_link_isolates_only_the_affected_member_before_dispatch(self):
        fetch=self.source.collection
        def versions(url):
            if "/items/9/" in url:
                raise ValueError("IncompleteEnumeration")
            return fetch(url)
        self.source.collection=versions
        assignment=list(self.work["ids"])
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertTrue(pipeline_steps.selection_valid(self.progress,assignment))
        self.assertEqual(self.work["deferred"],{"9":"IncompleteVersionPage"})
        self.assertEqual(len(self.work["ids"]),39)
        self.assertEqual(len(self.source.opened),39)
        self.assertNotIn("9",self.work["ids"])

    def test_hash_mode_and_existing_download_checkpoint(self):
        for child in self.package.members:
            child.state["trustImport"]=False
        self.work["downloaded"]={"1":"staged","2":"IncompleteRevision"}
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=38))
        self.assertEqual(len(self.source.opened),38)
        self.assertEqual(self.work["deferred"],{"2":"IncompleteRevision"})
        evidence=self.package.members[0].saved("inventory.json")["revisions"][0]
        self.assertEqual(evidence["sha256"],hashlib.sha256(b"abc").hexdigest())

    def test_large_sparse_and_unbound_rows_keep_original_reads(self):
        rows={r["id"]:r for r in self.rows}
        rows["1"]["versions"][0]["bytes"]=download_check.MAX_FILE+1
        rows["2"].pop("deltaparent")
        rows["3"]["parentcount"]=20000
        rows["4"]["serial"]=True
        self.assertEqual(download_check.candidates(rows,{}),set(rows)-{"1","2","3","4"})
        self.assertEqual(download_check.candidates(rows,{str(i) for i in range(33)}),set())

    def test_small_tail_requires_enough_members_per_page_and_checks_size_before_commit(self):
        rows={r["id"]:r for r in self.rows}
        self.work["downloaded"]={str(i):"staged" for i in range(32)}
        for row in self.rows:
            row["parentcount"]=1000
        self.assertEqual(download_check.candidates(rows,self.work["downloaded"]),set())
        for row in self.rows:
            row["parentcount"]=999
        self.source.items[33]["size"]=4
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=7))
        self.assertEqual(len(self.source.after),2)
        self.assertEqual(self.work["deferred"],{"33":"RevisionChanged"})
        child=self.package.members[33]
        self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)
