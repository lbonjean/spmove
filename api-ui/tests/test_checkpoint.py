import hashlib
import io
import unittest
from types import SimpleNamespace
from azure.core.exceptions import ResourceNotFoundError
from checkpoint import BLOCK, stage_revision


class CheckpointTests(unittest.TestCase):
    def test_interruption_restages_only_missing_range(self):
        payload = b"a"*BLOCK + b"b"*BLOCK + b"tail"
        row = dict(bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest())
        parts, offsets = {}, []

        class Blob:
            def get_blob_properties(self):
                raise ResourceNotFoundError()
            def get_block_list(self, **kw):
                return [], [SimpleNamespace(id=k, size=len(v)) for k,v in parts.items()]
            def stage_block(self, block_id, data):
                if parts and len(offsets) == 1:
                    raise ConnectionError
                parts[block_id] = data
            def commit_block_list(self, blocks, **kwargs):
                self.final = b"".join(parts[b.id] for b in blocks)

        class Source:
            def open(self, url, offset=0):
                offsets.append(offset)
                stream=io.BytesIO(payload[offset:])
                stream.status=206 if offset else 200
                stream.headers={"Content-Range":f"bytes {offset}-{len(payload)-1}/{len(payload)}"}
                return stream

        blob, source = Blob(), Source()
        with self.assertRaises(ConnectionError):
            stage_revision(blob, source, "file", row, {})
        stage_revision(blob, source, "file", row, {})
        self.assertEqual(offsets, [0,BLOCK])
        self.assertEqual(blob.final,payload)

    def test_inventory_stages_large_current_file_once_before_conditional_commit(self):
        from unittest.mock import Mock
        from checkpoint import InventoryBlocks
        from source_inventory import inventory
        payload=b"a"*BLOCK+b"b"*BLOCK+b"tail"
        parts={}
        blob=Mock()
        blob.get_blob_properties.side_effect=ResourceNotFoundError()
        blob.stage_block.side_effect=lambda block_id,data:parts.update({block_id:data})
        blob.get_block_list.side_effect=lambda **kw:([],[SimpleNamespace(id=k,size=len(v)) for k,v in parts.items()])
        source=Mock()
        source.metadata.return_value={"file":{},"eTag":"same","size":len(payload)}
        source.collection.side_effect=[[{"id":"drive"}],[dict(id="1.0",size=len(payload),
                lastModifiedBy={"user":{"id":"user"}},lastModifiedDateTime="2026-03-01T10:00:00Z")]]
        source.open.return_value=io.BytesIO(payload)
        guard=Mock()
        rows=inventory(source,"site","drive","file",mode="current",expected_etag="same",
                       current_blocks=InventoryBlocks(blob,guard),buffer={"remaining":1024,"payloads":{}})
        blob.commit_block_list.assert_not_called()
        self.assertEqual(guard.call_count,3)
        row=rows["revisions"][0]
        self.assertEqual(row["sha256"],hashlib.sha256(payload).hexdigest())
        stage_revision(blob,source,"url",row,{"job":"id"})
        source.open.assert_called_once()
        call=blob.commit_block_list.call_args
        self.assertEqual(b"".join(parts[b.id] for b in call.args[0]),payload)
        self.assertEqual(call.kwargs["if_none_match"],"*")
        self.assertEqual(call.kwargs["metadata"],{"job":"id","sha256":row["sha256"]})

    def test_changed_source_never_seals_partial_block_or_commits(self):
        from unittest.mock import Mock
        from checkpoint import InventoryBlocks
        from source_inventory import inventory
        from test_source_inventory import Source
        source=Source()
        source.etags=iter(["same","changed"])
        blob=Mock()
        with self.assertRaisesRegex(ValueError,"Source file changed"):
            inventory(source,"site","library","item",mode="current",expected_etag="same",
                      current_blocks=InventoryBlocks(blob,Mock()))
        blob.stage_block.assert_not_called()
        blob.commit_block_list.assert_not_called()


class InflightBlockTests(unittest.TestCase):
    def test_only_one_block_per_file_can_be_in_flight_and_finish_joins_the_tail(self):
        from checkpoint import InventoryBlocks
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import Mock
        blob=Mock()
        waiting=Event()
        release=Event()
        parts=[]
        def stage(block_id,data):
            waiting.set()
            if not release.wait(5):
                raise TimeoutError
            parts.append((block_id,len(data)))
        blob.stage_block.side_effect=stage
        with ThreadPoolExecutor(max_workers=1) as uploads:
            sink=InventoryBlocks(blob,Mock(),uploads)
            sink.write(b"x"*BLOCK)
            self.assertTrue(waiting.wait(5))
            sink.write(b"tail")
            self.assertEqual(parts,[])
            release.set()
            sink.finish()
        self.assertEqual(parts,[("0000000000000000",BLOCK),(f"{BLOCK:016x}",4)])
        blob.commit_block_list.assert_not_called()

    def test_background_failure_surfaces_before_inventory_can_be_saved(self):
        from checkpoint import InventoryBlocks
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import Mock
        blob=Mock()
        blob.stage_block.side_effect=ConnectionError()
        with ThreadPoolExecutor(max_workers=1) as uploads:
            sink=InventoryBlocks(blob,Mock(),uploads)
            sink.write(b"x"*BLOCK)
            with self.assertRaises(ConnectionError):
                sink.finish()
        blob.commit_block_list.assert_not_called()
