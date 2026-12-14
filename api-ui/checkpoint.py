"""Resume private block staging at the first missing block of an inventoried revision."""
import hashlib
from azure.core.exceptions import ResourceNotFoundError, ResourceExistsError
from azure.storage.blob import BlobBlock

BLOCK = 4 * 1024 * 1024


class InventoryBlocks:
    """Stage private blocks during hashing. Only stage_revision can commit them."""
    def __init__(self,blob,guard,executor=None):
        self.executor=executor
        self.inflight=None
        self.blob=blob
        self.guard=guard
        self.pending=bytearray()
        self.offset=0

    def write(self,chunk):
        self.pending.extend(chunk)
        while len(self.pending)>=BLOCK:
            self._stage(BLOCK)

    def pause(self,received):
        """Only fully staged, uncommitted blocks may survive a lost connection."""
        self._wait()
        if self.offset!=received//BLOCK*BLOCK or self.offset+len(self.pending)!=received:
            raise ValueError("Invalid source checkpoint")
        return self.offset

    def resume(self,offset,size):
        if (type(offset) is not int or type(size) is not int or not 0<=offset<size
                or offset%BLOCK or self.offset or self.pending or self.inflight is not None):
            raise ValueError("Invalid source checkpoint")
        if offset:
            self.guard()
            try:
                _,pending=self.blob.get_block_list(block_list_type="uncommitted")
            except ResourceNotFoundError:
                return False
            sizes={block.id:block.size for block in pending}
            if len(sizes)!=len(pending) or any(sizes.get(f"{n:016x}")!=BLOCK for n in range(0,offset,BLOCK)):
                return False
        self.offset=offset
        self.source_start=offset
        return True

    def finish(self):
        if self.pending:
            self._stage(len(self.pending))
        self._wait()

    def _wait(self):
        if self.inflight is not None:
            self.inflight.result()
            self.inflight=None

    def _stage(self,length):
        # Overlap one uncommitted block per file with the next source read.
        self._wait()
        self.guard()
        args=dict(block_id=f"{self.offset:016x}",data=bytes(self.pending[:length]))
        if self.executor is None:
            self.blob.stage_block(**args)
        else:
            self.inflight=self.executor.submit(self.blob.stage_block,**args)
        self.offset+=length
        del self.pending[:length]


def stage_revision(blob, source, url, row, metadata, payload=None):
    trusted = row.get("trustImport") is True
    expected = dict(metadata, verification="metadata") if trusted else dict(metadata, sha256=row["sha256"])
    if payload is not None:
        if len(payload) != row["bytes"] or (not trusted and hashlib.sha256(payload).hexdigest() != row["sha256"]):
            raise ValueError("Buffered revision differs")
        try:
            blob.upload_blob(payload, metadata=expected, overwrite=False)
            return
        except ResourceExistsError:
            pass  # A retry must match the existing private checkpoint exactly.
    try:
        props = blob.get_blob_properties()
    except ResourceNotFoundError:
        props = None
    if props:
        if props.metadata != expected or props.size != row["bytes"]:
            raise ValueError("Committed staging evidence differs")
        return
    try:
        _, pending = blob.get_block_list(block_list_type="uncommitted")
    except ResourceNotFoundError:
        pending = []
    sizes = {block.id: block.size for block in pending}
    blocks, offset = [], 0
    size = row["bytes"]
    while offset < size:
        block = f"{offset:016x}"
        length = min(BLOCK, size-offset)
        if sizes.get(block) != length:
            break
        blocks.append(BlobBlock(block_id=block))
        offset += length
    if offset < size:
        if source is None:
            raise ValueError("Missing checked revision blocks")
        boundary = getattr(source, "read_boundary", None)
        with source.open(url, offset=offset) as stream:
            if offset and (stream.status != 206 or not stream.headers.get("Content-Range","").startswith(f"bytes {offset}-")):
                raise ValueError("Source did not honor checkpoint range")
            while offset < size:
                if boundary:
                    boundary()
                length = min(BLOCK, size-offset)
                data = stream.read(length)
                if len(data) != length:
                    raise ValueError("Incomplete source block")
                block = f"{offset:016x}"
                blob.stage_block(block_id=block,data=data)
                blocks.append(BlobBlock(block_id=block))
                offset += length
            if stream.read(1):
                raise ValueError("Source grew during transfer")
    blob.commit_block_list(blocks, metadata=expected, if_none_match="*")
