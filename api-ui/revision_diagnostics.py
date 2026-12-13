"""One bounded read-only size check per extension on deferred current files."""
from hashlib import sha256
from urllib.error import HTTPError, URLError

from source_inventory import GRAPH, segment, validate_drive


def observe(reader,drive,row):
    item=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(row["id"])
    url=item+"?$select=id,eTag,file,remoteItem,size"
    before=reader.metadata(url)
    if (before.get("id")!=row["id"] or before.get("eTag")!=row["etag"]
            or before.get("remoteItem") or "file" not in before):
        return "changed"
    current=next(iter(reader.collection(item+"/versions")),None)
    if not current or not current.get("id"):
        return "no-version"
    size=before["size"]
    version=current["size"]
    if size!=row["versions"][0]["bytes"]:
        return "scan-size"
    if not (0<size<=1024*1024 and 0<version<=1024*1024):
        return "outside-budget"
    previous=None
    for _ in range(2):
        with reader.open(item+"/content") as body:
            if body.status!=200 or body.headers.get("Content-Range"):
                return "partial"
            data=body.read(1024*1024+1)
            if len(data)>1024*1024:
                return "outside-budget"
            if str(len(data))!=body.headers.get("Content-Length"):
                return "unconfirmed-length"
            digest=sha256(data).digest()
        if previous is not None and digest!=previous:
            return "unstable"
        previous=digest
    after=reader.metadata(url)
    if (after.get("id")!=row["id"] or after.get("eTag")!=row["etag"]
            or after.get("size")!=size or "file" not in after or after.get("remoteItem")):
        return "changed"
    if len(data)==size:
        return "all-match" if size==version else "item-only"
    if len(data)==version:
        return "version-only"
    return "neither-shorter" if len(data)<min(size,version) else "neither-other"


def inspect_deferred(job,progress):
    if job.state.get("sync")!="current":
        return
    results=progress["sync"].get("sizechecks",{})
    if len(results)>=4:
        return
    for row in progress["batch"]["documents"]:
        ext=row["path"].casefold().rsplit(".",1)[-1]
        if (ext not in ("docx","xlsx","xlsm","msg") or ext in results
                or not row.get("workid","").endswith("/individual")
                or not row.get("serial") or progress["outcomes"].get(row["id"])
                or len(row["versions"])!=1 or not 0<row["versions"][0]["bytes"]<=1024*1024):
            continue
        try:
            source=job.source()
            validate_drive(source,job.state["sourcesite"],job.state["sourcedrive"])
            result=observe(source,job.state["sourcedrive"],row)
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            result="unavailable"
        except (KeyError,ValueError,TypeError,IndexError,URLError,TimeoutError):
            result="unknown"
        progress["sync"].setdefault("sizechecks",{})[ext]=result
        job.checkpoint(progress)
        return
