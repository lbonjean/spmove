import hashlib
import io
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4

from azure.core.exceptions import ResourceNotFoundError

import download_check
import pipeline_steps
from library_job import LibraryJob
from library_package import Package, initialize
from test_library_copy import Blobs
from document_import import DocumentImport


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

    def mail_package(self,trust=True,extension="EML",count=100):
        for n in range(40,count):
            self.rows.append(dict(self.rows[0],id=str(n),workid=f"0/{n}"))
            self.source.items.append(dict(self.source.items[0],id=str(n)))
        for index,(row,item) in enumerate(zip(self.rows,self.source.items)):
            row.update(parentcount=count,path=f"dir/mail-{index}.{extension}")
            item.update(name=row["path"].split("/")[-1],parentReference=dict(id="folder",driveId="src"),
                        lastModifiedBy=dict(user=dict(id="author")),lastModifiedDateTime="2026-01-02T03:04:05Z",
                        publication=dict(level="published",versionId="1.0"))
        job=self.package.job_owner
        job.transfer_limits=dict(trustImport=trust)
        self.progress["outcomes"]={}
        initialize(job,self.progress,self.rows)
        self.work=self.progress["package"]
        self.package=Package(dict(job.state,job=self.work["child"],phase="preparing",trustImport=trust),
                             job,self.progress)
        self.source.collection=Mock(wraps=self.source.collection)

    def version_calls(self):
        return [c.args[0] for c in self.source.collection.call_args_list if c.args[0].endswith("/versions")]

    def interrupted_mail(self,*,storage_error=False,local=True):
        from contextlib import nullcontext
        from copy_pressure import LocalBackoff, Pressure
        from source_inventory import SourceGraph
        from test_buffered_content import Response,HOST,SITE
        from azure.core.exceptions import AzureError
        self.package.job_owner.state.update(sourcesite=SITE,sourcetenant="tenant",desttenant="destination")
        self.mail_package()
        self.work["import"]=dict(self.package.members[0].state,job=self.package.job)
        self.package.state=self.work["import"].copy()
        graph=SourceGraph.__new__(SourceGraph)
        graph.side="source"
        graph.token="fixture-token"
        graph._validated_drive=(SITE,"src")
        self.package.guard.pressure=Pressure()
        self.package.job_owner._source=graph
        self.package.buffer_lanes=1
        self.reads=[]
        self.stop_at=32
        def connect(origin,**kwargs):
            sock=Mock()
            def receive():
                self.assertEqual(origin,"graph.microsoft.com")
                n=int(sock.request.call_args.args[1].split("/items/")[1].split("/")[0])
                self.reads.append(n)
                if len(self.reads)==self.stop_at:
                    graph.pressure.status=429
                    if local:
                        graph.pressure.shared_until=100
                    else:
                        graph.pressure.signals["source-content-429"]=1
                return Response(200,f"{n:03}".encode())
            sock.getresponse.side_effect=receive
            return sock
        metadata=Mock()
        def read(url):
            if url.endswith("/versions"):
                return dict(value=self.source.collection(url))
            return self.source.metadata(url)
        metadata.metadata.side_effect=read
        for context in (patch.object(pipeline_steps,"readers",return_value=nullcontext(metadata)),
                        patch("buffered_content.HTTPSConnection",side_effect=connect)):
            context.start()
            self.addCleanup(context.stop)
        self.blob=self.blobs.get_blob_client("content",self.package.job+"/paused-mail.dat")
        def upload(body,metadata,overwrite):
            self.assertFalse(overwrite)
            self.assertEqual(set(metadata),{"selection"})
            if storage_error:
                raise AzureError("private")
            self.blob.data=body
            self.props=SimpleNamespace(etag="version",metadata=metadata,size=len(body))
            return {"etag":"version"}
        def download(**kwargs):
            return SimpleNamespace(properties=self.props,size=len(self.blob.data),readall=lambda:self.blob.data)
        self.blob.upload_blob=Mock(side_effect=upload)
        self.blob.download_blob=Mock(side_effect=download)
        with self.assertRaises(LocalBackoff),patch.object(DocumentImport,"report") as report:
            pipeline_steps.download(self.package)
        report.assert_not_called()
        self.assertEqual(len(self.reads),32)
        self.assertTrue(all(b.data is None for b in self.blobs.blobs.values() if b is not self.blob))
        self.assertFalse(self.work.get("downloaded"))
        self.assertNotIn("fixture-token",str(self.progress))
        self.assertNotIn("/content",str(self.progress))
        self.assertNotIn("private",str(self.progress))
        self.package.guard.pressure=Pressure()
        self.stop_at=None
        # A new leased delivery has no previous thread, stream or member buffers.
        self.package=Package(self.work["import"],self.package.job_owner,self.progress)
        self.package.buffer_lanes=2

    def test_sibling_pause_preserves_bytes_and_rechecks_all_source_metadata(self):
        from azure.core import MatchConditions
        self.interrupted_mail()
        self.assertEqual(self.work["pausedMail"]["size"],96)
        self.assertEqual(len(self.work["pausedMail"]["positions"]),32)
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.blob.download_blob.assert_called_once_with(etag="version",match_condition=MatchConditions.IfNotModified,
                                                        offset=0,length=96)
        self.assertNotIn("pausedMail",self.work)
        self.assertEqual(sorted(self.reads),list(range(100)))
        self.assertEqual(self.work["transfers"]["carried"],32)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=100))
        self.assertEqual(len(self.version_calls()),6)
        for i,child in enumerate(self.package.members):
            staged=self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat")
            self.assertEqual(staged.data,f"{i:03}".encode())

    def test_carried_mail_cannot_skip_a_changed_etag_or_publish_a_partial_result(self):
        self.interrupted_mail()
        self.source.items[0]["eTag"]="changed"
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["deferred"],{"0":"RevisionChanged"})
        child=self.package.members[0]
        self.assertIsNone(self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat").data)
        self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)
        self.assertEqual(sorted(self.reads),list(range(100)))

    def test_mismatched_selection_or_blob_never_supplies_bytes(self):
        import mail_pause
        from source_inventory import GRAPH
        self.interrupted_mail()
        scanned={r["id"]:r for r in self.rows}
        allowed={GRAPH+"/drives/src/items/"+k+"/content":3 for k in scanned}
        record=self.work["pausedMail"]
        for obj,change in ((self.package.state,dict(trustImport=False)),(self.package.state,dict(sync="history")),
                (record,dict(positions=list(reversed(record["positions"])))),(record,dict(size=95)),
                (record,dict(binding="different")),(self.rows[0],dict(etag="changed")),
                (self.package.members[0].state,dict(desttenant="other")),(self.work,dict(historyStaging=True)),
                (self.work,dict(downloaded={"0":"staged"}))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertFalse(mail_pause.restore(self.package,scanned,allowed))
        self.blob.download_blob.assert_not_called()
        self.props.etag="changed"
        self.assertFalse(mail_pause.restore(self.package,scanned,allowed))
        self.props.etag="version"
        self.props.size+=1
        self.assertFalse(mail_pause.restore(self.package,scanned,allowed))
        self.props.size-=1
        self.props.metadata={"selection":"changed"}
        self.assertFalse(mail_pause.restore(self.package,scanned,allowed))
        self.blob.download_blob.side_effect=ResourceNotFoundError("gone")
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.reads),132)
        self.assertNotIn("carried",self.work["transfers"])

    def test_cache_write_failure_keeps_backoff_and_ordinary_download(self):
        self.interrupted_mail(storage_error=True)
        self.assertNotIn("pausedMail",self.work)
        self.assertEqual(self.work["pausedMailWrite"],"unavailable")
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.reads),132)

    def test_no_cache_on_a_source_throttle_inside_the_package(self):
        self.interrupted_mail(local=False)
        self.blob.upload_blob.assert_not_called()
        self.assertNotIn("pausedMail",self.work)

    def test_second_shared_pause_reuses_the_original_private_blob_without_overwriting(self):
        from copy_pressure import LocalBackoff, Pressure
        self.interrupted_mail()
        original=self.work["pausedMail"].copy()
        self.package.buffer_lanes=1
        self.stop_at=42
        with self.assertRaises(LocalBackoff):
            pipeline_steps.download(self.package)
        self.assertEqual(self.work["pausedMail"],original)
        self.blob.upload_blob.assert_called_once()
        self.package.guard.pressure=Pressure()
        self.stop_at=None
        self.package=Package(self.work["import"],self.package.job_owner,self.progress)
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.reads),110)
        self.assertEqual(self.work["downloadcheck"]["matched"],100)
        self.assertNotIn("pausedMail",self.work)

    def test_pooled_mail_keeps_postcheck_and_isolates_a_missing_member(self):
        from contextlib import nullcontext
        from source_inventory import SourceGraph
        from test_buffered_content import Response,HOST,LINK,SITE
        self.package.job_owner.state["sourcesite"]=SITE
        self.mail_package()
        graph=SourceGraph.__new__(SourceGraph)
        graph.side="source"
        graph.token="fixture-token"
        graph._validated_drive=(SITE,"src")
        self.package.job_owner._source=graph
        self.package.buffer_lanes=2
        sockets=[]
        def connect(origin,**kwargs):
            sock=Mock()
            sockets.append(sock)
            def receive():
                path=sock.request.call_args.args[1]
                if origin==HOST:
                    self.assertEqual(sock.request.call_args.kwargs["headers"],{"User-Agent":"NONISV|Lubon|SPMove/0.1"})
                    return Response(200,b"abc")
                self.assertEqual(origin,"graph.microsoft.com")
                if path.endswith("/9/content"):
                    return Response(404,b"private")
                return Response(302,location=LINK)
            sock.getresponse.side_effect=receive
            return sock
        metadata=Mock()
        def read(url):
            if url.endswith("/versions"):
                return dict(value=self.source.collection(url))
            return self.source.metadata(url)
        metadata.metadata.side_effect=read
        with patch.object(pipeline_steps,"readers",return_value=nullcontext(metadata)),patch(
                "buffered_content.HTTPSConnection",side_effect=connect):
            self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["bufferWidth"],2)
        self.assertEqual(self.work["transfers"]["redirected"],99)
        self.assertEqual(self.work["deferred"],{"9":"SourceItemNotFound"})
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=99))
        self.assertEqual(self.work["mailcheck"]["matched"],96)
        self.assertTrue(all(s.close.call_count==1 for s in sockets))
        self.assertLessEqual(len(sockets),5)
        for secret in ("ticket=temporary","fixture-token"):
            self.assertNotIn(secret,str(self.progress))
            self.assertNotIn(secret,str([b.data for b in self.blobs.blobs.values()]))

    def run_listed_mail(self,*,different_pilot=False,unsupported=False,throttle=False,changed=False):
        from contextlib import nullcontext
        from urllib.error import HTTPError
        from source_inventory import SourceGraph
        from test_buffered_content import Response,HOST,SITE
        from test_listed_content import path,item
        self.package.job_owner.state["sourcesite"]=SITE
        self.mail_package()
        graph=SourceGraph.__new__(SourceGraph)
        graph.side="source"
        graph.token="fixture-token"
        graph._validated_drive=(SITE,"src")
        self.package.job_owner._source=graph
        self.package.buffer_lanes=3
        metadata=Mock()
        metadata.collection=self.source.collection
        self.gets=[]
        self.payloads=[]
        def connect(origin,**kwargs):
            sock=Mock()
            def receive():
                request=sock.request.call_args
                address=request.args[1]
                if origin==HOST:
                    self.assertEqual(request.kwargs["headers"],{"User-Agent":"NONISV|Lubon|SPMove/0.1"})
                    self.payloads.append(address)
                    if throttle and "tempauth=temporary" in address:
                        failed=Response(429,b"never expose",location="https://invalid")
                        failed.headers.update({"Retry-After":"120"})
                        return failed
                    return Response(200,b"abc")
                self.assertEqual(origin,"graph.microsoft.com")
                self.assertNotIn("tempauth",address)
                key=address.split("/")[-2]
                self.gets.append(key)
                if different_pilot and key=="50":
                    key="49"
                return Response(302,location="https://"+HOST+path(key,"independent"))
            sock.getresponse.side_effect=receive
            return sock
        def read(url):
            if url.endswith("/versions"):
                return dict(value=self.source.collection(url))
            if "@microsoft.graph.downloadUrl" in url:
                if unsupported:
                    raise HTTPError("",400,"",{},None)
                return dict(value=[dict(row,**item(row["id"])) for row in self.source.items])
            if changed and "/children?" in url:
                self.source.items[22]["eTag"]="new"
            return self.source.metadata(url)
        metadata.metadata.side_effect=read
        with patch.object(pipeline_steps,"readers",return_value=nullcontext(metadata)),patch(
                "buffered_content.HTTPSConnection",side_effect=connect):
            return pipeline_steps.download(self.package)

    def test_verified_listing_removes_97_redirect_requests_without_exporting_secrets(self):
        self.assertEqual(self.run_listed_mail(),0)
        self.assertEqual(sorted(self.gets),["0","50","99"])
        self.assertEqual(len(self.version_calls()),3)
        self.assertEqual(len(self.payloads),100)
        self.assertEqual(self.work["transfers"]["listed"],97)
        self.assertEqual(self.work["mailcheck"]["matched"],97)
        self.assertEqual(self.work["downloadcheck"]["matched"],100)
        self.assertEqual(self.work["ids"],[str(i) for i in range(100)])
        for secret in ("tempauth","download.aspx","fixture-token","@microsoft.graph.downloadUrl"):
            self.assertNotIn(secret,str(self.progress))
            self.assertNotIn(secret,str([b.data for b in self.blobs.blobs.values()]))

    def test_nonmatching_pilot_keeps_all_content_gets_on_graph(self):
        self.assertEqual(self.run_listed_mail(different_pilot=True),0)
        self.assertEqual(len(self.gets),100)
        self.assertEqual(len(self.payloads),100)
        self.assertNotIn("listed",self.work["transfers"])

    def test_direct_transfer_still_holds_back_a_changed_member_before_staging(self):
        self.assertEqual(self.run_listed_mail(changed=True),0)
        self.assertEqual(self.work["transfers"]["listed"],97)
        self.assertEqual(self.work["deferred"],{"22":"RevisionChanged"})
        self.assertNotIn("22",self.work["ids"])

    def test_unsupported_content_projection_keeps_the_older_version_optimization(self):
        self.assertEqual(self.run_listed_mail(unsupported=True),0)
        self.assertEqual(self.work["mailcheck"]["requests"],2)
        self.assertEqual(len(self.gets),100)
        self.assertEqual(len(self.version_calls()),3)
        self.assertEqual(len(self.payloads),100)

    def test_direct_transfer_429_preserves_retry_after_without_reopening_a_graph_location(self):
        from urllib.error import HTTPError
        with self.assertRaises(HTTPError) as raised:
            self.run_listed_mail(throttle=True)
        self.assertEqual(raised.exception.code,429)
        self.assertEqual(raised.exception.headers,{"Retry-After":"120"})
        self.assertEqual(len(self.gets),3)
        self.assertNotIn("tempauth",str(raised.exception))
        self.assertNotIn("tempauth",str(self.progress))

    def test_mail_uses_two_exact_listings_and_three_independent_revisions_without_reordering(self):
        self.mail_package()
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.source.after),2)
        self.assertEqual(len(self.version_calls()),3)
        self.assertEqual(len(set(self.source.opened)),100)
        self.assertEqual(len(self.source.opened),100)
        self.assertEqual(self.work["ids"],[str(i) for i in range(100)])
        self.assertEqual(self.work["mailcheck"],dict(requests=1,eligible=100,matched=97))
        self.assertEqual(self.work["revisioncheck"],{"match":3})
        expected=self.package.members[0].saved("inventory.json")["revisions"]
        for child in self.package.members:
            self.assertEqual(child.saved("inventory.json")["revisions"],expected)

    def test_large_mail_parent_preserves_two_complete_listings_and_dispatch_observation(self):
        self.check_mail_listings(100,11867,12)

    def test_compression_only_applies_to_the_eligible_large_mail_projection(self):
        from graph_metadata import Reader
        from mail_page import PageReader
        self.mail_package()
        scanned={row["id"]:row for row in self.rows}
        reader=Reader(self.source)
        for count,probe in ((7900,False),(11867,True),(22000,False)):
            for row in self.rows:
                row["parentcount"]=count
            with patch("download_check.folder_items",return_value={}) as fetch:
                self.assertFalse(download_check.published_versions(self.package,reader,scanned,set(scanned)))
            if count==22000:
                fetch.assert_not_called()
                continue
            self.assertEqual(isinstance(fetch.call_args.args[0],PageReader),probe)
            self.assertNotIn("downloadUrl",fetch.call_args.args[-1])

    def test_dense_mail_keeps_three_observations_past_the_sixteenth_page(self):
        self.check_mail_listings(200,22837,23)

    def test_interrupted_projection_counts_only_the_reads_needed_for_buffered_members(self):
        # 94 buffered messages with three independent pilots would require
        # 185 direct checks. They still justify 23 complete pages.
        self.check_interrupted_projection(94,23)

    def test_interrupted_projection_below_the_break_even_point_uses_individual_checks(self):
        self.check_interrupted_projection(93,0)

    def test_interrupted_projection_rejects_an_incomplete_second_listing(self):
        self.check_interrupted_projection(94,23,incomplete=True)

    def check_interrupted_projection(self,received,expected_pages,*,incomplete=False):
        self.mail_package(count=206)
        for row in self.rows:
            row["parentcount"]=22837
        calls=[]
        direct=self.source.metadata
        def page(url):
            if "/children?" not in url:
                return direct(url)
            root,query=url.split("?")
            n=int(query.split("=")[-1]) if query.startswith("page=") else 0
            calls.append(n)
            data=dict(value=self.source.items[n::23])
            if n<22 or (incomplete and len(calls)>23):
                data["@odata.nextLink"]=root+"?page="+str(n+1)
            return data
        self.source.metadata=page
        self.package.lanes=1
        self.package.job_owner.guard.pressure=SimpleNamespace(advisory_until=0)
        read=self.source.open
        def pause(url):
            payload=read(url)
            if len(self.source.opened)==received:
                self.source.pressure.advisory_until=10**11
            return payload
        self.source.open=pause
        self.assertGreater(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.work["downloaded"]),received)
        self.assertEqual(len(self.source.opened),received)
        self.assertEqual(calls,list(range(23))+list(range(expected_pages)))
        grouped=expected_pages and not incomplete
        self.assertEqual(len(self.version_calls()),3 if grouped else received)
        self.assertEqual(len(self.source.after),0 if grouped else received)
        self.assertEqual(self.work["mailcheck"]["matched"],received-3 if grouped else 0)
        # The remaining members need fresh checks. Never carry projection
        # data or offer the unbuffered members for submission.
        self.source.pressure.advisory_until=0
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(set(self.source.opened)),206)
        self.assertEqual(len(self.source.opened),206)
        self.assertEqual(len(self.source.after),206-received if grouped else 206)

    def test_full_mail_package_never_extends_beyond_31_pages(self):
        self.check_mail_listings(249,31*999,31)
        rows={r["id"]:r for r in self.rows}
        self.assertFalse(download_check.candidates(rows,{"0":"staged","1":"staged"},expand=True))
        for row in self.rows:
            row["parentcount"]+=1
        self.assertFalse(download_check.candidates(rows,{},expand=True))

    def check_mail_listings(self,count,children,pages):
        from document_import import verify_before_dispatch
        self.mail_package(count=count)
        for row in self.rows:
            row["parentcount"]=children
        calls=[]
        def page(url):
            root,query=url.split("?")
            self.assertTrue(root.endswith("/items/folder/children"))
            self.assertNotIn("downloadUrl",query)
            n=int(query.split("=")[-1]) if query.startswith("page=") else 0
            calls.append(n)
            data=dict(value=self.source.items[n::pages])
            if n<pages-1:
                data["@odata.nextLink"]=root+"?page="+str(n+1)
            return data
        self.source.metadata=page
        self.assertEqual(pipeline_steps.download(self.package),0)
        verify_before_dispatch(self.source,self.package.members,self.progress)
        self.assertEqual(calls,list(range(pages))*3)
        self.assertEqual(self.work["mailcheck"],dict(requests=pages,eligible=count,matched=count-3))
        for field in ("sourcecheck","downloadcheck"):
            self.assertEqual(self.work[field],dict(requests=pages,matched=count))
        self.assertEqual(len(self.version_calls()),3)
        self.assertEqual(len(set(self.source.opened)),count)

    def test_large_mail_buffer_needs_the_same_density_and_bounds(self):
        self.mail_package()
        rows={r["id"]:r for r in self.rows}
        for row in self.rows:
            row["parentcount"]=11867
        self.assertFalse(download_check.candidates(rows,{}))
        self.assertEqual(len(download_check.candidates(rows,{},expand=True)),100)
        resumed={str(i):"staged" for i in range(5)}
        self.assertFalse(download_check.candidates(rows,resumed,expand=True))
        for row in self.rows:
            row["path"]="dir/file.txt"
        self.assertFalse(download_check.candidates(rows,{},expand=True))

    def test_84_remaining_mail_files_still_fit_two_complete_eight_page_checks(self):
        self.mail_package()
        for row in self.rows:
            row["parentcount"]=7975
        self.work["downloaded"]={str(i):"staged" for i in range(16)}
        calls=[]
        def page(url):
            root,query=url.split("?")
            self.assertTrue(root.endswith("/items/folder/children"))
            n=int(query.split("=")[-1]) if query.startswith("page=") else 0
            calls.append(n)
            data=dict(value=self.source.items[n::8])
            if n<7:
                data["@odata.nextLink"]=root+"?page="+str(n+1)
            return data
        self.source.metadata=page
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(calls,list(range(8))*2)
        self.assertEqual(self.work["mailcheck"],dict(requests=8,eligible=84,matched=81))
        self.assertEqual(self.work["downloadcheck"],dict(requests=8,matched=84))
        self.assertEqual(len(self.version_calls()),3)
        self.assertEqual(len(set(self.source.opened)),84)
        self.assertEqual(self.work["revisioncheck"],{"match":3})
        self.assertFalse(any("/items/"+str(i)+"/content" in url for i in range(16) for url in self.source.opened))

    def test_published_png_group_keeps_normal_content_and_independent_version_pilots(self):
        self.mail_package(extension="PnG")
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["pngcheck"],dict(requests=1,eligible=100,matched=97))
        self.assertNotIn("mailcheck",self.work)
        self.assertEqual(len(self.version_calls()),3)
        self.assertEqual(len(self.source.opened),100)
        self.assertEqual(len(self.source.after),2)
        self.assertTrue(all("downloadUrl" not in url for url in self.source.after))
        self.assertEqual(self.work["revisioncheck"],{"match":3})

    def test_mixed_file_types_cannot_borrow_pilots_from_each_other(self):
        self.mail_package(extension="png")
        for row,item in zip(self.rows[:50],self.source.items):
            row["path"]=row["path"][:-3]+"htm"
            item["name"]=row["path"].split("/")[-1]
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertNotIn("pngcheck",self.work)
        self.assertNotIn("htmcheck",self.work)

    def test_dense_regular_files_keep_content_checks_and_fixed_statistics(self):
        self.mail_package(extension="Feat")
        self.source.items[19]["publication"]["versionId"]="2.0"
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),4)
        self.assertEqual(len(self.source.opened),100)
        self.assertEqual(self.work["filecheck"],dict(requests=1,eligible=99,matched=96))
        self.assertEqual(self.work["revisioncheck"],{"match":3,"label":1})
        self.assertFalse(any("feat" in k.lower() for k in self.work))
        self.assertFalse(any("downloadUrl" in url for url in self.source.after))

    def test_general_statistics_never_pool_pilots_across_different_extensions(self):
        self.mail_package(extension="dll")
        for row,item in zip(self.rows[:50],self.source.items):
            row["path"]=row["path"][:-3]+"dic"
            item["name"]=row["path"].split("/")[-1]
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertNotIn("filecheck",self.work)

    def test_no_version_projection_for_special_or_ambiguous_suffixes(self):
        from download_check import version_extension
        for leaf in ("x.One","x.onetoc2","x.ONETEMP","x.onepkg","x.url","x.lnk","x.aspx",
                     "x","x.",".conf","x.001","x.jß","x.part-one","x."+"n"*17):
            self.assertIsNone(version_extension({"path":"dir.with.dot/"+leaf}))

    def test_ordinary_file_pilot_disagreement_leaves_each_version_call_intact(self):
        self.mail_package(extension="iid")
        self.source.items[99]["lastModifiedDateTime"]="2026-01-03T03:04:05Z"
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertEqual(self.work["filecheck"],dict(requests=1,eligible=100))
        self.assertEqual(self.work["revisioncheck"],{"match":99,"time":1})

    def test_legacy_manifest_order_has_no_new_png_optimization(self):
        self.mail_package(extension="png")
        self.work["orderTrial"]=True
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertNotIn("pngcheck",self.work)

    def test_html_pilot_disagreement_keeps_all_version_reads(self):
        self.mail_package(extension="htm")
        self.source.items[50]["lastModifiedBy"]={"user":{"id":"other"}}
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertEqual(self.work["htmcheck"],dict(requests=1,eligible=100))
        self.assertEqual(self.work["revisioncheck"],{"match":99,"author":1})

    def test_ninth_page_never_authorizes_a_shortcut_for_a_remaining_group(self):
        self.mail_package()
        for row in self.rows:
            row["parentcount"]=7975
        self.work["downloaded"]={str(i):"staged" for i in range(16)}
        lookup=self.source.metadata
        calls=[]
        def too_many(url):
            if "/children?" not in url:
                return lookup(url)
            root,query=url.split("?")
            n=int(query.split("=")[-1]) if query.startswith("page=") else 0
            calls.append(n)
            return {"value":self.source.items[n::8],"@odata.nextLink":root+"?page="+str(n+1)}
        self.source.metadata=too_many
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(calls,list(range(8))*2)
        self.assertEqual(self.work["mailcheck"],dict(requests=8,eligible=0))
        self.assertEqual(self.work["downloadcheck"],dict(requests=8,matched=0))
        self.assertEqual(len(self.version_calls()),84)

    def test_wrong_pilot_author_forces_normal_version_reads_for_whole_mail_group(self):
        self.mail_package()
        self.source.items[50]["lastModifiedBy"]={"user":{"id":"other"}}
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertEqual(len(self.source.opened),100)
        self.assertEqual(self.work["revisioncheck"],{"match":99,"author":1})
        self.assertNotIn("matched",self.work["mailcheck"])

    def test_drafts_unsigned_or_changed_mail_never_rely_on_a_single_observation(self):
        self.mail_package()
        self.source.items[7]["publication"]["level"]="checkout"
        self.source.items[8]["publication"]["versionId"]="2.0"
        self.source.items[9]["parentReference"]["driveId"]="other"
        lookup=self.source.metadata
        def metadata(url):
            if len(self.source.opened)==100:
                self.source.items[14]["lastModifiedBy"]={"user":{"id":"other"}}
                self.source.items[15]["eTag"]="changed"
                self.source.listing=self.source.items[:16]+self.source.items[17:]
            return lookup(url)
        self.source.metadata=metadata
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["deferred"],{"15":"RevisionChanged"})
        self.assertEqual(len(self.version_calls()),9)
        self.assertEqual(self.work["mailcheck"]["matched"],91)
        for i in (7,8,9,14,16):
            self.assertTrue(any(f"/items/{i}/versions" in url for url in self.version_calls()))
            self.assertEqual(self.package.members[i].saved("inventory.json")["revisions"][0]["authorId"],"author")
        self.assertEqual(len(self.source.opened),100)

    def test_staged_errors_and_earlier_successes_are_excluded_from_mail_group(self):
        self.mail_package()
        self.work["downloaded"]={"1":"staged","8":"IncompleteRevision"}
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.source.opened),98)
        self.assertEqual(self.work["deferred"],{"8":"IncompleteRevision"})
        self.assertEqual(self.work["mailcheck"]["matched"],95)
        self.assertFalse(any(url.endswith(("/items/8/content","/items/1/content")) for url in self.source.opened))

    def test_no_mail_shortcut_when_strict(self):
        self.mail_package(trust=False)
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(len(self.version_calls()),100)
        self.assertNotIn("mailcheck",self.work)
        self.assertEqual(self.package.members[8].saved("inventory.json")["revisions"][0]["sha256"],hashlib.sha256(b"abc").hexdigest())

    def test_mail_listing_rejection_does_not_start_individual_downloads(self):
        self.mail_package()
        self.source.metadata=Mock(side_effect=HTTPError("test",429,"",{},None))
        with self.assertRaises(HTTPError):
            pipeline_steps.download(self.package)
        self.source.metadata.assert_called_once()
        self.assertFalse(self.source.opened)
        self.assertFalse(self.version_calls())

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

    def test_unreliable_projection_keeps_all_version_reads_and_never_persists_raw_fields(self):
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
        self.source.collection=Mock(wraps=self.source.collection)
        self.assertEqual(pipeline_steps.download(package),0)
        self.assertEqual(len(self.source.opened),70)
        self.assertEqual(len(self.version_calls()),70)
        self.assertEqual(work["filecheck"],dict(requests=1,eligible=65))
        self.assertEqual(len(self.source.after),2)
        self.assertTrue(all("publication" in url for url in self.source.after))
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
        with self.assertRaises(HTTPError),patch.object(DocumentImport,"report") as report:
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

    def single_block_group(self,count):
        size=3653632
        data=b"x"*size
        self.source.items=[dict(id=str(n),eTag="tag",size=size,file={}) for n in range(count)]
        self.rows[:]=[dict(id=str(n),path=f"dir/{n}.bin",etag="tag",workid=f"0/{n}",
                            versions=[dict(bytes=size)],deltaparent="folder",parentcount=1200)
                      for n in range(count)]
        job=self.package.job_owner
        self.progress["outcomes"]={}
        initialize(job,self.progress,self.rows)
        self.work=self.progress["package"]
        self.package=Package(dict(job.state,job=self.work["child"],phase="preparing",trustImport=True),
                             job,self.progress)
        self.source.open=Mock(side_effect=lambda url:io.BytesIO(data))
        original=self.source.collection
        self.source.collection=Mock(side_effect=lambda url:[dict(original(url)[0],size=size)]
                                    if url.endswith("/versions") else original(url))
        staged,committed={},set()
        def part(blob,key):
            def put(block_id,data):
                self.assertEqual(len(data),size)
                staged[key]=SimpleNamespace(id=block_id,size=len(data))
            def commit(blocks,**options):
                self.assertEqual(options["if_none_match"],"*")
                self.assertEqual(options["metadata"]["verification"],"metadata")
                self.assertEqual([b.id for b in blocks],[staged[key].id])
                self.assertGreaterEqual(len(self.source.after),2)
                committed.add(key)
            blob.stage_block=put
            blob.get_blob_properties=Mock(side_effect=ResourceNotFoundError())
            blob.get_block_list=lambda **kw:([],[staged[key]])
            blob.commit_block_list=commit
        for child in self.package.members:
            part(self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat"),
                 child.state["sourceitem"])
        lookup=self.source.metadata
        def pages(url):
            if "/children?" not in url:
                return lookup(url)
            self.assertEqual(len(staged),count)
            self.assertFalse(committed)
            self.assertTrue(all(b.data is None for b in self.blobs.blobs.values()))
            self.source.after.append(url)
            if url.endswith("?page=2"):
                return dict(value=self.source.items[1::2])
            return {"value":self.source.items[::2],"@odata.nextLink":url.split("?")[0]+"?page=2"}
        self.source.metadata=pages
        return staged,committed

    def test_68_streamed_revisions_need_only_two_postchecks_and_no_payload_cache(self):
        staged,committed=self.single_block_group(68)
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["downloadcheck"],dict(requests=2,matched=68))
        self.assertEqual(len(self.source.after),2)
        self.assertEqual(self.source.open.call_count,68)
        self.assertEqual(len(self.version_calls()),68)
        self.assertEqual(len(committed),68)
        self.assertEqual(set(staged),committed)
        self.assertTrue(all(not child.buffer for child in self.package.members))

    def test_changed_streamed_item_never_commits_or_creates_an_inventory(self):
        staged,committed=self.single_block_group(16)
        self.source.items[1]["eTag"]="changed"
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["deferred"],{"1":"RevisionChanged"})
        self.assertEqual(len(self.source.after),3)
        self.assertEqual(set(staged)-committed,{"1"})
        child=self.package.members[1]
        self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)

    def test_throttled_postcheck_leaves_blocks_uncommitted(self):
        staged,committed=self.single_block_group(16)
        self.source.metadata=Mock(side_effect=HTTPError("test",429,"",{},None))
        with self.assertRaises(HTTPError),patch.object(DocumentImport,"report") as report:
            pipeline_steps.download(self.package)
        self.assertEqual(len(staged),16)
        report.assert_not_called()
        self.assertFalse(committed)
        self.source.metadata.assert_called_once()

    def test_lost_uncommitted_block_never_reopens_a_checked_source(self):
        self.single_block_group(16)
        child=self.package.members[1]
        blob=self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat")
        blob.get_block_list=lambda **kw:([],[])
        with self.assertRaisesRegex(ValueError,"Missing checked revision blocks"):
            pipeline_steps.download(self.package)
        self.assertEqual(self.source.open.call_count,16)
        self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)

    def test_block_candidates_leave_small_sparse_ranged_and_resumed_items_untouched(self):
        self.single_block_group(20)
        rows={r["id"]:r for r in self.rows}
        rows["1"]["versions"][0]["bytes"]=download_check.ITEM_BUFFER
        rows["2"]["versions"][0]["bytes"]=4194305
        rows["3"]["versions"][0]["bytes"]=4194304
        rows["4"]["parentcount"]=7993
        self.assertEqual(download_check.candidates(rows,{"5":"staged"},blocks=True),
                         set(rows)-{"1","2","4","5"})
        self.assertFalse(download_check.candidates(rows,{"5":"staged","6":"staged"},blocks=True))

    def test_expanded_buffer_preserves_the_small_group_and_never_exceeds_budget(self):
        rows={r["id"]:r for r in self.rows}
        for i,row in enumerate(self.rows):
            row["versions"]=[dict(bytes=download_check.ITEM_BUFFER if i<20 else download_check.MAX_FILE)]
        before=download_check.candidates(rows,{})
        after=download_check.candidates(rows,{},expand=True)
        self.assertEqual(len(before),20)
        self.assertTrue(before<after)
        self.assertEqual(len(after),29)
        self.assertLessEqual(sum(rows[k]["versions"][0]["bytes"] for k in after),download_check.MAX_BUFFER)
        self.assertFalse(after & download_check.candidates(rows,{},blocks=True))
        removed=download_check.candidates(rows,{"0":"staged","21":"IncompleteRevision"},expand=True)
        self.assertFalse({"0","21"} & removed)

    def test_medium_buffered_members_still_need_a_fresh_post_download_check(self):
        payload=b"x"*(download_check.MAX_FILE+1)
        for row,item in zip(self.rows,self.source.items):
            row["versions"][0]["bytes"]=item["size"]=len(payload)
        self.source.items[1]["eTag"]="changed"
        self.source.open=Mock(side_effect=lambda url:io.BytesIO(payload))
        self.source.collection=Mock(side_effect=lambda url:[{"id":"src"}] if "/drives?" in url else [
            dict(id="1.0",size=len(payload),lastModifiedBy=dict(user=dict(id="author")),
                 lastModifiedDateTime="2026-01-02T03:04:05Z")])
        self.package.state["trustImport"]=True
        self.assertEqual(pipeline_steps.download(self.package),0)
        self.assertEqual(self.work["downloadcheck"],dict(requests=1,matched=39))
        self.assertEqual(self.work["deferred"],{"1":"RevisionChanged"})
        self.assertEqual(self.source.open.call_count,40)
        self.assertEqual(len(self.source.after),2)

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
