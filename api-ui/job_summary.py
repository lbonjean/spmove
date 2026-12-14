"""Bounded summaries of user-submitted parents for the private jobs index."""
from datetime import datetime
import json
from time import time
from urllib.parse import unquote
from uuid import UUID

import failure_index
from import_clock import public_hour, public_idle, public_wait
import job_control
import package_continuation
from publication_rate import rates
import transfer_limits

def flow_pause(metadata):
    try:
        pause=json.loads(metadata.get("diagnostics","{}"))["flowpause"]
        if pause in ("shared","source","destination"):
            return pause
    except (ValueError,TypeError,KeyError):
        pass
    return None


def verification_counts(metadata):
    try:
        counts=json.loads(metadata.get("diagnostics","{}"))["verifyprogress"]
        checked,total,finished=counts
        if all(type(n) is int for n in counts) and 0<=finished<=checked<=total<=4000 and total:
            return dict(checked=checked,total=total,finished=finished)
    except (ValueError,TypeError,KeyError):
        pass
    return None


def transfer_snapshot(metadata):
    """Return only totals by fixed stage from one existing coordinator sample."""
    if not metadata.get("downloadsample") or metadata.get("phase")!="preparing":
        return None
    try:
        stages=metadata["pipelinestages"].split(",")
        diagnostics=json.loads(metadata["diagnostics"])
        files=diagnostics["packagefiles"]
        sizes=diagnostics["packagebytes"]
        if (not isinstance(files,list) or not isinstance(sizes,list)
                or not 1<=len(stages)<=16 or len(files)!=len(stages) or len(sizes)!=len(stages)):
            return None
        totals={key:dict(packages=0,files=0,bytes=0)
                for key in ("download","package","prepared","import","status","verify")}
        for stage,count,size in zip(stages,files,sizes,strict=True):
            if type(count) is not int or not 1<=count<=249 or type(size) is not int or size<0:
                return None
            row=totals[{"ready":"package","readback":"verify"}.get(stage,stage)]
            row["packages"]+=1
            row["files"]+=count
            row["bytes"]+=size
            if row["bytes"]>2**53-1:
                return None
        held=(diagnostics.get("selection") or {}).get("folderhold") is True
        return dict(stages=totals,folderhold=held and bool(totals["import"]["packages"] or totals["status"]["packages"]))
    except (ValueError,TypeError,KeyError,AttributeError):
        return None


def _personal(blobs, m):
    item = {k: unquote(m.get(k,"")) if k in ("file", "sourcename", "destname") else m.get(k) for k in (
        "job","file","phase","kind","sync","deleted","checkpoint","sourcename","destname","versionmode","limit","selected","available",
        "currentbytes","currentcompatible","selectedbytes","writtenbytes","versioncount","foldercount","compatible","scanned","created","updated",
        "skipped","conflicted","failed","notebookfailed","warnings","fieldwarnings","cleaned","revisions","differences","mapped","fallback","operation","error",
        "metadataonly","metadatabytes","sampledstopped","sampled","importactive","importlimit","importwaiting","downloaddepth","downloadfiles","downloadready","downloadempty","downloadsample",
        "scannedfolders","stage","retryafter","itemhint","sourcedrive","previouslyclosed")}
    if m.get("scopeformat")=="1":
        item["scopeformat"]="1"
        item.pop("itemhint",None)
    if (m.get("kind")=="library" and m.get("sync") in ("current","changes","history")
            and m.get("phase") in ("requested","preparing")):
        item["limits"]=transfer_limits.load(blobs,m["job"])[0]
        stages=(m.get("pipelinestages") or "").split(",")
        item["downloadactive"]=stages.count("download")
        item["packaging"]=stages.count("package")
        if snapshot:=transfer_snapshot(m):
            item["transfer"]=snapshot
        if m.get("downloadsample") and (pause:=flow_pause(m)):
            item["flowpause"]=pause
        item["uploading"]=stages.count("import")
        item["submitted"]=stages.count("status")
        if not item["submitted"] and not item["uploading"] and (idle:=public_idle(m)):
            item["importidle"]=idle
        if item["submitted"] and (wait:=public_wait(m)):
            item["importwait"]=wait
        item["awaitingverification"]=stages.count("readback")
        if "verify" in stages:
            item["verification"]=verification_counts(m)
    if package_continuation.eligible(m):
        item["continueRemaining"]=True
    if package_continuation.status_eligible(m):
        item["continueStatus"]=True
    if m.get("unconfirmed"):
        item["unconfirmed"]=m["unconfirmed"]
    if m.get("withheldslots"):
        item["withheldslots"]=m["withheldslots"]
        item["withheldfiles"]=m.get("withheldfiles")
    if (m.get("phase") in ("preparing","completed") or item.get("continueRemaining")) and m.get("sync"):
        now = datetime.fromisoformat(m["ended"]).timestamp() if m.get("ended") else time()
        item.update(rates(m,int(now)))
        if info:=public_hour(m):
            item["servicehour"]=info
        if failure:=failure_index.public_issue(m):
            item["packageissue"]=failure
        if causes:=failure_index.public_causes(m):
            item["reportedcauses"]=causes
    return {key: value for key, value in item.items() if value is not None}


UNKNOWN = "Onbekend"
PHASES = (*job_control.ACTIVE, *job_control.FINAL, *job_control.STOPPED, "preview",
          "stopping", "cancelling", "indeterminate", "review")
COUNTS = (
    "available", "selected", "scanned", "scannedfolders", "foldercount", "itemhint",
    "selectedbytes", "writtenbytes", "versioncount", "created", "updated", "skipped",
    "failed", "conflicted", "deleted", "warnings", "notebookfailed", "fieldwarnings",
    "metadataonly", "sampled", "importactive", "importwaiting", "importlimit",
    "submitted", "uploading", "downloadactive", "awaitingverification", "unconfirmed",
    "withheldfiles", "revisions", "differences", "remaining",
)


def _label(value, fallback=UNKNOWN):
    if (isinstance(value, str) and value.strip() and len(value) <= 320
            and all(c.isprintable() and c not in "/\\" for c in value)):
        return value
    return fallback


def _tenant(value):
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        return UNKNOWN


def snapshot(blobs, state, last_changed, control):
    """Derive personal data once per progress sample. Never include a delegated cache."""
    phase = job_control.phase(state, control)
    if phase not in PHASES:
        raise job_control.Unavailable
    item = _personal(blobs, state)
    if control["stop"] or control["archived"] or phase in ("stopping", *job_control.STOPPED):
        for key in ("continueRemaining", "continueStatus", "limits"):
            item.pop(key, None)
    item.update(phase=phase, revision=control["revision"], archived=control["archived"],
                canStop=job_control.can_stop(state, control),
                canArchive=job_control.can_archive(state, control),
                submitter=control["submitter"], submitterLabel=_label(state.get("upn"), control["submitter"]),
                sourcename=_label(item.get("sourcename")), destname=_label(item.get("destname")),
                sourceTenant=_tenant(state.get("sourcetenant")), destinationTenant=control["tenant"],
                lastchange=last_changed.isoformat())
    if phase in ("stopping", "stopped", "review"):
        item["remaining"] = state.get("remaining") or "unknown"
    if phase == "cancelled" and state["phase"] == "preview":
        item["previewClosed"] = True
    return item


def overview(item):
    """Use a separate allowlist for administrators, even on their own rows."""
    result = {key: item[key] for key in (
        "job", "phase", "revision", "archived", "canStop", "canArchive", "lastchange",
        "submitter", "submitterLabel", "sourcename", "destname", "sourceTenant", "destinationTenant",
    )}
    result["kind"] = "library" if item.get("kind") == "library" else "document"
    if item.get("scopeformat") == "1":
        result["scopeformat"] = "1"
    if item.get("sync") in ("current", "history", "changes"):
        result["sync"] = item["sync"]
    if item.get("versionmode") in ("current", "history"):
        result["versionmode"] = item["versionmode"]
    if item.get("stage") in ("sync", "versions", "folders", "tree"):
        result["stage"] = item["stage"]
    if item.get("previewClosed") is True:
        result["previewClosed"] = True
    for key in COUNTS:
        value = item.get(key)
        if type(value) in (str, int) and str(value).isascii() and str(value).isdecimal() and len(str(value)) <= 20:
            result[key] = value
    if item.get("remaining") == "unknown":
        result["remaining"] = "unknown"
    for key in ("jobrate", "hourrate"):
        rate = item.get(key)
        if isinstance(rate, dict) and all(type(rate.get(k)) in (int, float) and 0 <= rate[k] < 1e15
                                          for k in ("documents", "gb")):
            result[key] = {k: rate[k] for k in ("documents", "gb")}
    return result
