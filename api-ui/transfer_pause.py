"""One delayed continuation of a still-unpublished current revision."""
from checkpoint import BLOCK
from source_ranges import MAX_CONTINUATIONS, RevisionSizeMismatch
from document_import import ImportFailure


DELAY_SECONDS=30


def binding(child, row):
    state=child.state
    if (not row or state.get("trustImport") is not True or state.get("sync")!="current"
            or state.get("versionmode")!="current" or state.get("phase")!="preparing"
            or not state.get("package") or not row.get("etag") or state["sourceetag"]!=row["etag"]
            or state["sourceitem"]!=row["id"] or len(row["versions"])!=1):
        return None
    size=row["versions"][0]["bytes"]
    if type(size) is not int or size<=BLOCK:
        return None
    return dict(child=child.job, package=state["package"], site=state["sourcesite"],
                drive=state["sourcedrive"], item=row["id"], etag=row["etag"], size=size)


def pause(child,row,blocks,error):
    evidence=error.transfer
    if (not evidence or error.observation!="content" or evidence.get("reason") not in ("short","disconnected")
            or "source_start" in vars(blocks)):
        return None
    key=binding(child,row)
    received=evidence.get("received")
    if (not key or key["size"]!=evidence.get("expected") or type(received) is not int
            or not 0<=received<key["size"]):
        return None
    count=evidence.get("continuations",0)
    if type(count) is not int or not 0<=count<MAX_CONTINUATIONS:
        return None
    return dict(key,offset=blocks.pause(received),used=count)


def restore(child,row,blocks,record):
    key=binding(child,row)
    if (not key or not isinstance(record,dict) or type(record.get("used")) is not int
            or not 0<=record["used"]<MAX_CONTINUATIONS
            or record!=dict(key,offset=record.get("offset"),used=record["used"])):
        raise ImportFailure("InvalidPackageStage")
    if not blocks.resume(record["offset"],key["size"]):
        raise RevisionSizeMismatch(before_content=False,observation=dict(
            reason="missing-block",received=0,expected=key["size"],complete=0))
    blocks.source_used=record["used"]+1
