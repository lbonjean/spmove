import base64
import hashlib
import unittest

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from document_import import DocumentImport, ImportFailure, package_container, snapshot_stream, upload_encrypted


class Blob:
    def upload_blob(self, ciphertext, *, metadata, overwrite):
        self.payload = b"".join(ciphertext)
        self.iv = base64.b64decode(metadata["IV"], validate=True)
        self.overwrite = overwrite

    def set_http_headers(self, settings):
        self.md5 = settings.content_md5

    def create_snapshot(self):
        self.snapshot_size = len(self.payload)


class Container:
    def get_blob_client(self, name):
        self.blob = Blob()
        return self.blob


class PackageEncryptionTests(unittest.TestCase):
    def test_changed_job_identity_stops_before_a_runtime_request(self):
        import os
        from unittest.mock import Mock, patch
        from uuid import uuid4
        credential=Mock()
        state={"job":str(uuid4()),"site":"https://target.sharepoint.com/sites/trial","sourceclient":str(uuid4())}
        importer=DocumentImport(state,Mock(),credential)
        with patch.dict(os.environ,SOURCE_CLIENT_ID=str(uuid4())),self.assertRaises(ImportFailure) as error:
            importer.request("graph-site","https://graph.microsoft.com/v1.0/sites/target")
        self.assertEqual(error.exception.code,"JobIdentityConfigurationChanged")
        credential.get_token.assert_not_called()

    def test_destination_site_path_case_preserves_exact_id_and_origin(self):
        from unittest.mock import Mock
        from uuid import uuid4
        state = dict(job=str(uuid4()), site="https://target.sharepoint.com/sites/Trial", destsite="site-ID")
        worker = DocumentImport(state, Mock(), Mock())
        response = dict(webUrl="https://target.sharepoint.com/sites/trial/", id="site-ID")
        worker.request = Mock(return_value=response)
        self.assertEqual(worker.destination_drive()[0], response)
        for wrong in (dict(id="site-id"), dict(webUrl="https://other.sharepoint.com/sites/TRIAL"),
                      dict(webUrl=state["site"]+"-another")):
            worker.request.return_value = dict(response, **wrong)
            with self.assertRaisesRegex(ImportFailure, "SiteMismatch"):
                worker.destination_drive()

    def test_missing_source_binding_never_scans_other_libraries(self):
        from unittest.mock import Mock
        from uuid import uuid4
        state = dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",sourcesite="src",
                     sourcedrive="drive",sourceitem="item",file="duplicate.txt")
        for field in ("sourcesite","sourcedrive","sourceitem"):
            with self.subTest(field=field):
                source = Mock()
                member = DocumentImport(dict(state, **{field:""}), Mock(), Mock())
                with self.assertRaisesRegex(ImportFailure, "MissingSourceBinding"):
                    member.prepare_source(source, "api", {}, Mock())
                self.assertEqual(source.mock_calls, [])

    def test_roundtrip_and_snapshot_for_each_file(self):
        key = bytes(range(32))
        for parts in ([b""], [b"1234", b"567890abcdef", b"abcdefg"]):
            container = Container()
            digest = hashlib.sha256()
            upload_encrypted(container, "r0.dat", parts, key, digest)
            blob = container.blob
            decryptor = Cipher(algorithms.AES(key), modes.CBC(blob.iv)).decryptor()
            padded = decryptor.update(blob.payload) + decryptor.finalize()
            unpadder = padding.PKCS7(128).unpadder()
            self.assertEqual(unpadder.update(padded) + unpadder.finalize(), b"".join(parts))
            self.assertEqual(digest.digest(), hashlib.sha256(b"".join(parts)).digest())
            self.assertEqual(blob.snapshot_size, len(blob.payload))
            self.assertEqual(blob.md5, hashlib.md5(blob.payload, usedforsecurity=False).digest())
            self.assertFalse(blob.overwrite)

    def test_container_requires_trusted_https_storage_origin(self):
        with self.assertRaises(ImportFailure):
            package_container("https://example.com/manifest")

    def test_small_snapshots_upload_ciphertext_and_md5_atomically(self):
        from unittest.mock import Mock
        for payload in (b"",b"0123456789abcdef",b"x"*(4*1024*1024)):
            container=Mock()
            digest=hashlib.sha256()
            upload_encrypted(container,"file",[payload],bytes(32),digest,size=len(payload))
            blob=container.get_blob_client.return_value
            blob.upload_blob.assert_called_once()
            args,options=blob.upload_blob.call_args
            self.assertIsInstance(args[0],bytes)
            self.assertEqual(options["content_settings"].content_md5,hashlib.md5(args[0],usedforsecurity=False).digest())
            self.assertFalse(options["overwrite"])
            self.assertEqual(digest.digest(),hashlib.sha256(payload).digest())
            blob.set_http_headers.assert_not_called()
            blob.create_snapshot.assert_called_once()

    def test_large_snapshot_keeps_streaming_upload(self):
        container=Container()
        data=b"x"*(4*1024*1024+1)
        upload_encrypted(container,"file",[data],bytes(32),size=len(data))
        self.assertEqual(container.blob.md5,hashlib.md5(container.blob.payload,usedforsecurity=False).digest())

    def test_sdk_sends_one_conditional_put_then_snapshot_for_small_ciphertext(self):
        from azure.core.pipeline.transport import HttpResponse, RequestsTransport
        from azure.storage.blob import ContainerClient
        calls=[]
        class Capture(RequestsTransport):
            def send(self,request,**kwargs):
                calls.append(request)
                response=HttpResponse(request,None)
                response.body=lambda: b""
                response.status_code=201
                response.headers={"x-ms-snapshot":"2026-01-01T00:00:00.0000000Z"}
                return response
        with ContainerClient("https://example.blob.core.windows.net","test",transport=Capture()) as container:
            upload_encrypted(container,"file",[b"abc"],bytes(32),size=3)
        self.assertEqual(len(calls),2)
        upload,snapshot=calls
        self.assertEqual(upload.method,"PUT")
        self.assertEqual(upload.headers["If-None-Match"],"*")
        self.assertIn("x-ms-meta-IV",upload.headers)
        self.assertEqual(base64.b64decode(upload.headers["x-ms-blob-content-md5"]),
                         hashlib.md5(upload.body,usedforsecurity=False).digest())
        self.assertIn("comp=snapshot",snapshot.url)

    def test_evidence_keeps_member_order_and_aborts_on_missing_record(self):
        from unittest.mock import Mock
        from document_import import prepared_evidence
        children=[Mock() for _ in range(10)]
        for i,child in enumerate(children):
            child.saved.side_effect=lambda name,index=i:(index,name)
        self.assertEqual(prepared_evidence(children),[
            ((i,"inventory.json"),(i,"resolutions.json")) for i in range(10)])
        children[4].saved.side_effect=ImportFailure("missing")
        with self.assertRaises(ImportFailure):
            prepared_evidence(children)

    def test_mixed_staging_limits_large_files_to_two(self):
        from threading import Barrier, Lock
        from unittest.mock import Mock
        from document_import import stage_current
        members=[Mock(job=str(i)) for i in range(6)]
        sizes=[5,5,1,1,5,5]
        prepared=[(dict(revisions=[dict(bytes=n*1024*1024)]),None) for n in sizes]
        first=Barrier(4,timeout=3)
        second=Barrier(2,timeout=3)
        lock=Lock()
        active=peak=0
        def stage(source,rows,content,key,drive,package,prefix):
            nonlocal active,peak
            index=int(prefix[:-1])
            large=sizes[index]>4
            with lock:
                active+=int(large)
                peak=max(active,peak)
            (first if index<4 else second).wait()
            with lock:
                active-=int(large)
            return index
        for member in members:
            member.stage_content.side_effect=stage
        result=stage_current(Mock(job="p"),members,prepared,Mock(),Mock(),b"",{})
        self.assertEqual([x[1] for x in result],list(range(6)))
        self.assertEqual(peak,2)


class ParallelTransferTests(unittest.TestCase):
    def test_snapshot_stream_allows_one_pending_chunk_and_joins_on_abort(self):
        from threading import Event, current_thread
        read=[]
        ready=Event()
        threads=set()
        def chunks():
            for n in range(10):
                threads.add(current_thread())
                read.append(n)
                if n==1:
                    ready.set()
                yield bytes([n])
        stats={}
        with self.assertRaisesRegex(RuntimeError,"abort"):
            with snapshot_stream(chunks(),10,stats) as stream:
                self.assertEqual(next(stream),b"\x00")
                self.assertTrue(ready.wait(3))
                raise RuntimeError("abort")
        self.assertEqual(read,[0,1])
        self.assertEqual(len(threads),1)
        self.assertFalse(threads.pop().is_alive())
        self.assertIn("privatewait",stats)

    def test_snapshot_stream_propagates_read_fault_and_invalid_counts_before_commit(self):
        def interrupted():
            yield b"aa"
            raise OSError("read interrupted")
        for chunks,error in (([b"a"],ImportFailure),([b"abc",b"x"],ImportFailure),
                             ([b"ab",b"",b"c"],ImportFailure),(interrupted(),OSError)):
            container=Container()
            with self.assertRaises(error),snapshot_stream(chunks,3,None) as stream:
                upload_encrypted(container,"file",stream,bytes(32))
            self.assertFalse(hasattr(container.blob,"payload"))
            self.assertFalse(hasattr(container.blob,"snapshot_size"))

    def test_snapshot_overlap_requires_large_trusted_current_package(self):
        from unittest.mock import Mock, patch
        minimum=96*1024*1024
        state=dict(sync="current",versionmode="current",package="group",trustImport=True)
        for changes,size,expected in (({},minimum,True),({},minimum-1,False),
                                      (dict(sync="changes"),minimum,False),
                                      (dict(versionmode="history"),minimum,False),
                                      (dict(package=""),minimum,False),
                                      (dict(trustImport=False),minimum,False)):
            child=Mock(state=dict(state,**changes),job="child",timing={},cipher_ns=0)
            blob=child.blobs.get_blob_client.return_value
            blob.create_snapshot.return_value={"snapshot":"frozen"}
            download=blob.download_blob.return_value
            download.size=size
            revision=dict(bytes=size,trustImport=child.state["trustImport"],label="1.0",
                          sha256=hashlib.sha256().hexdigest())
            source_rows=dict(siteId="site",driveId="src",itemId="item",revisions=[revision])
            child.state["sourceetag"]="original"
            with patch("document_import.upload_encrypted",return_value=0),patch("document_import.snapshot_stream") as reader:
                DocumentImport.stage_content(child,None,source_rows,None,None,{"id":"dst"},"group","")
            self.assertEqual(reader.called,expected)
            self.assertEqual(child.blobs.get_blob_client.call_args.kwargs["snapshot"],"frozen")
            download.chunks.assert_called_once()

    def test_sdk_parallel_blocks_keep_digest_order_and_conditional_commit(self):
        from azure.core.pipeline.transport import HttpResponse, RequestsTransport
        from azure.storage.blob import ContainerClient
        from threading import Barrier, Lock
        from urllib.parse import parse_qs,urlsplit
        from xml.etree import ElementTree
        import time

        blocks={}
        calls=[]
        rendezvous=Barrier(3,timeout=5)
        lock=Lock()
        class Capture(RequestsTransport):
            def send(self,request,**kwargs):
                params=parse_qs(urlsplit(request.url).query)
                op=params["comp"][0]
                with lock:
                    calls.append((op,request))
                    if op=="block":
                        seq=len(blocks)
                        blocks[params["blockid"][0]]=request.body
                if op=="block" and seq<3:
                    rendezvous.wait()
                    if seq==0:
                        time.sleep(0.02)
                response=HttpResponse(request,None)
                response.body=lambda:b""
                response.status_code=200 if op=="properties" else 201
                response.headers={"x-ms-snapshot":"2026-01-01T00:00:00.0000000Z"}
                return response
        digest=hashlib.sha256()
        payload=b"".join(bytes([n])*1024**2 for n in range(16))+b"tail"
        # A private read can span two encrypted upload blocks. Finish with
        # smaller, uneven chunks to exercise both sides of the block boundary.
        chunks=(payload[:8*1024**2], payload[8*1024**2:9*1024**2], payload[9*1024**2:])
        with ContainerClient("https://example.blob.core.windows.net","test",transport=Capture()) as container:
            with snapshot_stream(chunks,len(payload),{}) as stream:
                upload_encrypted(container,"file",stream,bytes(32),digest,size=len(payload))
        self.assertEqual([op for op,_ in calls],["block"]*5+["blocklist","properties","snapshot"])
        commit=calls[-3][1]
        self.assertEqual(commit.headers["If-None-Match"],"*")
        encrypted=b"".join(blocks[n.text] for n in ElementTree.fromstring(commit.body))
        self.assertEqual(base64.b64decode(calls[-2][1].headers["x-ms-blob-content-md5"]),
                         hashlib.md5(encrypted,usedforsecurity=False).digest())
        iv=base64.b64decode(commit.headers["x-ms-meta-IV"])
        decryptor=Cipher(algorithms.AES(bytes(32)),modes.CBC(iv)).decryptor()
        decoded=decryptor.update(encrypted)+decryptor.finalize()
        unpadder=padding.PKCS7(128).unpadder()
        self.assertEqual(unpadder.update(decoded)+unpadder.finalize(),payload)
        self.assertEqual(digest.digest(),hashlib.sha256(payload).digest())
