"""Resume private block staging at the first missing block of an inventoried revision."""
from azure.core.exceptions import ResourceNotFoundError
from azure.storage.blob import BlobBlock

BLOCK = 4 * 1024 * 1024


def stage_revision(blob, source, url, row, metadata):
    expected = dict(metadata, sha256=row["sha256"])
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
        with source.open(url, offset=offset) as stream:
            if offset and (stream.status != 206 or not stream.headers.get("Content-Range","").startswith(f"bytes {offset}-")):
                raise ValueError("Source did not honor checkpoint range")
            while offset < size:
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
