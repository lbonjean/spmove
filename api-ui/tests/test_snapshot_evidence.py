"""Use only synthetic snapshot data and an in-process Azure transport."""
from collections import Counter
from threading import Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit, parse_qs
from uuid import uuid4

from azure.core.exceptions import ResourceModifiedError, ResourceNotFoundError
from azure.core.pipeline.transport import HttpResponse, RequestsTransport
from azure.storage.blob import BlobClient

from copy_pressure import Pressure
from job_control import Stopping
from document_import import DocumentImport, ImportFailure, stage_current, snapshot_group


class SnapshotTests(TestCase):
    def setUp(self):
        self.lock=Lock()
        self.calls=Counter()
        self.changes={}
        self.size={}
        self.missing=set()
        self.omit=set()
        self.versions={}
        self.work=dict(singleRevisionBlobs=True)
        self.pressure=Pressure()
        self.source=SimpleNamespace(pressure=self.pressure)
        self.source.independent_reader=lambda:self.source
        self.state=dict(sync="current",versionmode="current",trustImport=True,phase="preparing")
        self.group=SimpleNamespace(state=self.state,job=str(uuid4()),blob_lanes=8,
                                   prepared_package=True,progress=dict(package=self.work))
        self.prepared=[]
        self.members=[]
        self.expected={}
        for i in range(228):
            job=str(uuid4())
            item=str(i)
            member=DocumentImport.__new__(DocumentImport)
            member.job=job
            member.guard=lambda:None
            member.blobs=self
            member.state=dict(self.state,package=self.group.job,sourceetag="approved",sourcesite="site",
                              sourceitem=item,sourcedrive="source",destdrive="target")
            self.members.append(member)
            self.prepared.append((dict(siteId="site",driveId="source",itemId=item,
                                       revisions=[dict(label="1.0",trustImport=True,bytes=5)]),i))
            self.expected[job]=dict(job=job,revision="1.0",item=item,library="source",sourcetenant="tenant",
                                    sourcesite="site",destinationlibrary="target",verification="metadata",
                                    destinationfolder="spmove-"+self.group.job)

    def count(self,key):
        with self.lock:
            self.calls[key]+=1

    def get_blob_client(self,container,name,snapshot=None):
        job,leaf=name.split("/")
        self.assertEqual((container,leaf),("content",job+"-revision-0.dat"))
        metadata=self.expected[job]
        index=int(metadata["item"])
        def properties():
            self.count("properties")
            return SimpleNamespace(metadata=metadata,size=5)
        def freeze():
            self.count("freeze")
            if index in self.missing:
                self.missing.remove(index)
                raise ResourceNotFoundError("unavailable")
            self.versions[job]=str(uuid4())
            return dict(snapshot=self.versions[job])
        def download():
            self.count("get")
            self.assertEqual(snapshot,self.versions[job])
            value=dict(metadata,**self.changes.get(index,{})) if index not in self.omit else None
            return SimpleNamespace(size=self.size.get(index,5),properties=SimpleNamespace(metadata=value),
                                   chunks=lambda:iter([b"hello"]))
        if snapshot is not None:
            return SimpleNamespace(snapshot=snapshot,download_blob=download)
        return SimpleNamespace(get_blob_properties=properties,create_snapshot=freeze)

    def upload(self,container,name,chunks,key,digest,*,size):
        self.assertEqual((size,list(chunks),digest),(5,[b"hello"],None))
        self.count("upload")
        return 0

    def stage(self):
        with patch.dict("os.environ",SOURCE_TENANT_ID="tenant"),patch("document_import.upload_encrypted",self.upload):
            return stage_current(self.group,self.members,self.prepared,self.source,Mock(),b"",dict(id="target"),workers=8)

    def test_three_controls_then_use_unchanged_immutable_snapshot_in_order(self):
        result=self.stage()
        self.assertEqual(self.calls,dict(properties=3,freeze=228,get=228,upload=228))
        self.assertEqual(self.work["snapshotReadsSaved"],225)
        self.assertEqual(self.work["snapshotMatches"],228)
        self.assertEqual([x[2] for x in result],list(range(228)))
        self.assertEqual([x[1]["1.0"]["snapshot"] for x in result],[self.versions[m.job] for m in self.members])

    def test_incomplete_control_keeps_every_head(self):
        self.omit.add(1)
        self.stage()
        self.assertEqual(self.calls["properties"],228)
        self.assertEqual(self.work["snapshotReadsSaved"],0)
        self.assertEqual(self.work["snapshotMatches"],227)

    def test_stop_before_direct_snapshot_does_not_freeze_member(self):
        member=self.members[3]
        member.guard.job_gate=SimpleNamespace(check=Mock(side_effect=Stopping))
        with self.assertRaises(Stopping):
            self.stage()
        self.assertNotIn(member.job,self.versions)
        self.assertNotIn("snapshotReadsSaved",self.work)

    def test_stop_during_direct_snapshot_interrupts_chunk_stream(self):
        member=self.members[3]
        def check(*args):
            if member.job in self.versions:
                raise Stopping
        member.guard.job_gate=SimpleNamespace(check=check)
        with self.assertRaises(Stopping):
            self.stage()
        self.assertEqual(member.snapshot_check,"direct")
        self.assertLess(self.calls["upload"],228)
        self.assertNotIn("snapshotReadsSaved",self.work)

    def test_missing_base_uses_the_same_ordinary_check_before_another_snapshot(self):
        self.missing.add(30)
        self.stage()
        self.assertEqual(self.calls,dict(properties=4,freeze=229,get=228,upload=228))
        self.assertEqual(self.work["snapshotReadsSaved"],224)

    def test_snapshot_identity_change_blocks_upload_even_when_original_head_passed(self):
        self.changes[0]=dict(destinationfolder="other")
        with self.assertRaisesRegex(ImportFailure,"StagedRevisionMismatch"):
            self.stage()
        self.assertLess(self.calls["upload"],3)

    def test_changed_metadata_after_controls_never_counts_as_a_match(self):
        self.changes[3]=dict(sourcetenant="other")
        with self.assertRaisesRegex(ImportFailure,"StagedRevisionMismatch"):
            self.stage()
        self.assertLess(self.calls["upload"],228)
        self.assertNotIn("snapshotReadsSaved",self.work)

    def test_no_metadata_on_a_direct_observation_cannot_authorize_upload(self):
        self.omit.add(3)
        with self.assertRaisesRegex(ImportFailure,"StagedRevisionMismatch"):
            self.stage()
        self.assertLess(self.calls["upload"],228)

    def test_wrong_snapshot_length_after_controls_prevents_upload(self):
        self.size[3]=4
        with self.assertRaisesRegex(ImportFailure,"StagedRevisionMismatch"):
            self.stage()
        self.assertLess(self.calls["upload"],228)

    def test_low_quota_during_controls_keeps_all_private_observations(self):
        self.members[0].guard=lambda:setattr(self.pressure,"low",True)
        self.stage()
        self.assertEqual(self.calls["properties"],228)
        self.assertEqual(self.work["snapshotReadsSaved"],0)

    def test_lease_loss_skips_snapshot_and_cannot_reach_encryption(self):
        self.members[0].guard=Mock(side_effect=[None,ResourceModifiedError("lost")])
        with self.assertRaises(ResourceModifiedError):
            self.stage()
        self.assertNotIn(self.members[0].job,self.versions)

    def test_only_unchanged_fresh_assignment_and_pressure_can_enable_the_read(self):
        def allowed():
            return snapshot_group(self.group,self.members,self.prepared,self.source,dict(id="target"),8)
        self.assertTrue(allowed())
        for obj,change in ((self.state,dict(sync="history")),(self.state,dict(phase="submitted")),
                (self.work,dict(singleRevisionBlobs=False)),(vars(self.pressure),dict(low=True)),
                (vars(self.pressure),dict(status=429)),(self.members[0].state,dict(sourceitem="other")),
                (self.members[0].state,dict(package="other")),(self.prepared[4][0],dict(siteId="other")),
                (self.prepared[0][0]["revisions"][0],dict(trustImport=False))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertFalse(allowed())

    def test_actual_sdk_exposes_snapshot_metadata_in_one_get(self):
        calls=[]
        class Stream:
            content_length=5
            def __init__(self,result):
                self.response=result
            def __iter__(self):
                yield b"hello"
        class Wire(RequestsTransport):
            def send(self,req,**kwargs):
                calls.append((req.method,parse_qs(urlsplit(req.url).query)))
                result=HttpResponse(req,None)
                result.status_code=206
                result.headers={"Content-Length":"5","Content-Range":"bytes 0-4/5","Content-Type":"application/octet-stream",
                                "ETag":'"example"',"x-ms-meta-item":"TEST","x-ms-meta-verification":"metadata",
                                "x-ms-blob-type":"BlockBlob"}
                result.body=lambda: b"hello"
                result.stream_download=lambda *args,**kwargs:Stream(result)
                return result
        frozen="2026-01-01T00:00:00.0000000Z"
        with BlobClient("https://example.blob.core.windows.net","content","x",snapshot=frozen,
                        transport=Wire(),retry_total=0) as client:
            download=client.download_blob()
            self.assertEqual(client.snapshot,frozen)
            self.assertEqual(download.properties.metadata,dict(item="TEST",verification="metadata"))
            self.assertEqual(list(download.chunks()),[b"hello"])
        self.assertEqual(calls,[("GET",{"snapshot":[frozen]})])
