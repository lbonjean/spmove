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
