"""Use a long, confirmed number hold to stage large current files privately."""
from collections import Counter
from time import time
from uuid import UUID, uuid5

from library_package import volume
import job_gate
from staging_names import notebook
from document_import import ImportFailure


MIN_BYTES=500_000_000
FIRST_BYTES=12_000_000_000
FIRST_FILES=2
MAX_FILES=8


def eligible(job,progress,pending):
    from pipeline_buffer import long_wait_only, download_limit
    active=[d for d in pending if d["step"]=="status"]
    if (len(active)!=1 or not active[0].get("protectNumbers") or not active[0].get("stagingOpened")
            or not active[0].get("serviceClock",{}).get("JobStart")
            or any(active[0].get("serviceReport",{}).get(k) for k in ("retries","sqlWaitMs"))
            or not vars(job).get("defer_folders") or job.state.get("versionmode")!="current"
            or job.state["sourcedrive"]==job.state["destdrive"] or job.state["sourcesite"]==job.state["destsite"]
            or progress["sync"].get("mode")!="current" or not progress["sync"].get("largesuccess")
            or not long_wait_only(job,pending,time()) or not active[0]["local"]["package"].get("firstNumber")
            or sum(d["step"]=="download" for d in pending)>=download_limit(job)):
        return False
    for data in pending:
        # Ignore only historical low-water marks of the long-acknowledged
        # group. Never override current pauses or another transfer's pressure.
        if any(v and (data is not active[0] or k not in ("download-source-content-low","download-source-info-low"))
               for k,v in data.get("pressurecounts",{}).items()):
            return False
    return True


def candidate(row,cursor):
    return (not row.get("serial") and not row.get("omission") and not row.get("pendingLength")
            and row.get("deltaparent") and row.get("etag") and len(row.get("versions",[]))==1
            and row["id"] not in cursor.get("closedIds",{}) and not notebook(row["path"])
            and row.get("workid")==str(cursor["page"])+"/"+row["id"]
            and type(row["versions"][0].get("bytes")) is int and MIN_BYTES<=volume(row)<=FIRST_BYTES)


def budget(ahead,pending):
    """After half an hour, extend only a fully prepared set, one assignment at a time."""
    from pipeline_buffer import MAX_PACKAGES
    if len(pending)>=MAX_PACKAGES-4 or len(ahead)>=MAX_FILES:
        return 0
    if len(ahead)<FIRST_FILES:
        return FIRST_BYTES
    waiting=next(d for d in pending if d["step"]=="status")
    if waiting["submittedAt"]>time()-1800:
        return 0
    records={d.get("key"):d for d in pending}
    for group in ahead:
        data=records.get(group["child"],{})
        work=data.get("local",{}).get("package",{})
        state=work.get("import",{})
        if (data.get("step")!="prepared" or not data.get("preparedAt")
                or not work.get("parentPending") or work.get("ids")!=group["ids"]
                or len(group["ids"])!=1 or work.get("deferred") or work.get("pausedReads")
                or state.get("phase")!="preparing" or state.get("trustImport") is not True
                or state.get("importid") or state.get("error")):
            return 0
    return 2*FIRST_BYTES


def plan(job,progress,pending):
    """Reserve ordinary child identities. No folder, manifest or upload is allowed here."""
    if not eligible(job,progress,pending):
        return False
    job_gate.check(job, force=True)
    groups=progress["pipeline"]
    ahead=[g for g in groups if g.get("downloadAhead")]
    ceiling=budget(ahead,pending)
    if not ceiling:
        return False
    rows=progress["batch"]["documents"]
    active={k for group in groups for k in group["ids"]}
    held={k for group in ahead for k in group["ids"]}
    room=ceiling-sum(volume(r) for r in rows if r["id"] in held)
    paths=Counter(r["path"].casefold() for r in rows)
    choices=[]
    for row in rows:
        if (row["id"] in active or row["id"] in progress["outcomes"] or paths[row["path"].casefold()]!=1
                or not candidate(row,progress["sync"]) or volume(row)>room):
            continue
        parent=row["path"].rpartition("/")[0]
        ancestor=parent
        for _ in range(4):
            if not ancestor or ancestor in progress["folders"]:
                break
            ancestor=ancestor.rpartition("/")[0]
        folder=progress["folders"].get(ancestor,{})
        if parent!=ancestor and folder.get("id") and not folder.get("blocked"):
            choices.append(row)
    if not choices:
        return False
    row=max(choices,key=volume)
    try:
        existing=job.optional_item(row["path"]) is not None
    except ImportFailure as error:
        if error.code not in ("HTTP400","HTTP403","DestinationParentMismatch"):
            raise
        existing=True
    if existing:
        # Preserve the same serial owner as the ordinary absence check.
        row["serial"]=True
        job.checkpoint(progress)
        return False
    if vars(job).get("destination_paused"):
        return False
    key=str(uuid5(UUID(job.job),"package/"+row["workid"]))
    groups.append(dict(ids=[row["id"]],child=key,downloadAhead=True))
    job.checkpoint(progress)
    return True


def bind(job,progress,data,guard):
    """Resolve the actual parent and recheck absence under both leases before admission."""
    from library_sync import ensure_folder
    from pipeline_worker import bound
    local=data["local"]
    work=local["package"]
    state=work["import"]
    group=next((g for g in progress["pipeline"] if g["child"]==data["key"]),{})
    rows=local["batch"]["documents"]
    if (not group.get("downloadAhead") or data["step"]!="prepared" or work.get("parentPending") is not True
            or len(rows)!=1 or group["ids"]!=[rows[0]["id"]] or work["ids"]!=group["ids"]
            or job.state.get("sync")!="current" or state.get("versionmode")!="current"
            or work.get("historyStaging") or work.get("deferred") or data.get("stagingOpened")
            or state.get("job")!=data["key"] or state.get("parent")!=job.job
            or any(state.get(k)!=job.state.get(k) for k in ("site","destdrive","sourcedrive","sourcesite",
                        "destsite","sourcetenant","desttenant","submitter","sync"))
            or state.get("phase")!="preparing" or state.get("importid") or state.get("partial")
            or not bound(job,data,data["key"]) or not candidate(rows[0],progress["sync"])):
        raise ImportFailure("PackageIdentityMismatch")
    row=rows[0]
    original=next((r for r in progress["batch"]["documents"] if r["id"]==row["id"]),None)
    result=local["outcomes"][row["id"]]
    if (not original or not candidate(original,progress["sync"])
            or any(original.get(k)!=row.get(k) for k in ("path","etag","workid","versions","deltaparent"))
            or row["id"] in progress["outcomes"] or result.get("publishing") or result.get("outcome")
            or result["import"].get("phase")!="preparing" or local["folders"]):
        raise ImportFailure("PackageIdentityMismatch")
    guard()
    job.guard()
    parent=row["path"].rpartition("/")[0]
    ensure_folder(job,progress,parent)
    folder=progress["folders"][parent]
    guard()
    job.guard()
    if vars(job).get("destination_paused"):
        return False
    conflict="DestinationFolderConflict" if folder.get("blocked") or not folder.get("id") else None
    if not conflict:
        try:
            if job.optional_item(row["path"]) is not None:
                conflict="DestinationChangedBeforePublish"
        except ImportFailure as error:
            if error.code not in ("HTTP400","HTTP403","DestinationParentMismatch"):
                raise
            conflict="DestinationFolderConflict"
    guard()
    job.guard()
    if conflict:
        result.update(outcome="conflicted",reason=conflict)
        data["step"]="done"
        return False
    if vars(job).get("destination_paused"):
        return False
    local["folders"][parent]=folder
    del work["parentPending"]
    return True
