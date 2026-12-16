"""Bounded summaries of user-submitted parents for the private jobs index."""
from datetime import datetime
import json
import re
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
    if m.get("destfolder") and m.get("destpath"):
        item["destpath"] = unquote(m["destpath"])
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
          "stopping", "cancelling", *job_control.PAUSES, "indeterminate", "review")
COUNTS = (
    "available", "selected", "scanned", "scannedfolders", "foldercount", "itemhint",
    "selectedbytes", "writtenbytes", "versioncount", "created", "updated", "skipped",
    "failed", "conflicted", "deleted", "warnings", "notebookfailed", "fieldwarnings",
    "metadataonly", "sampled", "importactive", "importwaiting", "importlimit",
    "submitted", "uploading", "downloadactive", "awaitingverification", "unconfirmed",
    "withheldfiles", "withheldslots", "revisions", "differences", "remaining", "reported", "metadatabytes",
    "previouslyclosed", "downloaddepth", "downloadempty", "downloadsample", "downloadfiles", "downloadready",
    "packaging", "importidle", "limit", "currentbytes",
)


def file_log_stamp(item):
    """Only issue counts and settlement can require another table projection."""
    numbers = []
    for key in ("failed", "conflicted", "reported", "previouslyclosed"):
        value = str(item.get(key) or 0)
        if not re.fullmatch(r"[0-9]{1,20}", value):
            return ""
        numbers.append(int(value))
    if not any(numbers[:3]) and item.get("phase") not in ("review", "indeterminate"):
        return ""
    return "-".join(map(str, [*numbers, item["phase"]]))


def relative_path(value):
    # The only free text exposed is a relative library path. No provider text,
    # download locations, caller-supplied links or control characters.
    if (isinstance(value, str) and 0 < len(value) <= 2048 and not any(c in value for c in "\\?:")
            and all(c.isprintable() for c in value) and all(p not in ("", ".", "..") for p in value.split("/"))):
        return value
    return ""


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
    if state.get("copyflow"):
        item["copyflow"] = state["copyflow"]
    if control["stop"] or control["archived"] or control.get("release") or phase in ("stopping", *job_control.STOPPED, *job_control.PAUSES):
        for key in ("continueRemaining", "continueStatus", "limits"):
            item.pop(key, None)
    item.update(phase=phase, revision=control["revision"], archived=control["archived"],
                canStop=job_control.can_stop(state, control),
                canPause=job_control.can_pause(state, control),
                canResume=job_control.can_resume(state, control),
                canArchive=job_control.can_archive(state, control, blobs=blobs),
                submitter=control["submitter"], submitterLabel=_label(state.get("upn"), control["submitter"]),
                sourcename=_label(item.get("sourcename")), destname=_label(item.get("destname")),
                sourceTenant=_tenant(state.get("sourcetenant")), destinationTenant=control["tenant"],
                lastchange=last_changed.isoformat())
    if control.get("release"):
        if control["audit"] != control["release"]:
            item["released"] = True
    elif phase == "review" and control["archived"]:
        from review_release import available
        if available(blobs, state, control):
            item["canRelease"] = True
    if item["canArchive"] and phase == "review" and len(control["pending"]) == 1:
        item["canReadReceipt"] = True
    if state.get("kind") == "library" and state.get("filelog") == "1":
        item["fileLog"] = True
        item["reported"] = state.get("reported", "0")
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
    if item.get("copyflow") in ("whole", "folders"):
        result["copyflow"] = item["copyflow"]
    if item.get("destpath"):
        result["destpath"] = item["destpath"]
    if item.get("scopeformat") == "1":
        result["scopeformat"] = "1"
    if item.get("sync") in ("current", "history", "changes"):
        result["sync"] = item["sync"]
    if item.get("versionmode") in ("current", "history"):
        result["versionmode"] = item["versionmode"]
    if item.get("stage") in ("sync", "versions", "folders", "tree"):
        result["stage"] = item["stage"]
    if item.get("released") is True:
        result["released"] = True
    if item.get("canReadReceipt") is True:
        result["canReadReceipt"] = True
    if item.get("previewClosed") is True:
        result["previewClosed"] = True
    for key in COUNTS:
        value = item.get(key)
        if type(value) in (str, int) and str(value).isascii() and str(value).isdecimal() and len(str(value)) <= 20:
            result[key] = value
    if item.get("remaining") == "unknown":
        result["remaining"] = "unknown"
    if item.get("fileLog") is True and result["kind"] == "library":
        result["fileLog"] = True
    if result["kind"] == "document":
        if item.get("file"):
            result["file"] = relative_path(item["file"]) or UNKNOWN
        # A document records author mapping as version labels, not a count.
        for key in ("mapped", "fallback"):
            labels = item.get(key)
            if (isinstance(labels, str) and len(labels) <= 8192
                    and re.fullmatch(r"[0-9]{1,10}\.[0-9]{1,10}(?:,[0-9]{1,10}\.[0-9]{1,10})*", labels)):
                result[key] = labels
    # These are typed fields produced by _personal. Keep session, identity
    # credentials and all owner-only action capabilities out of this view.
    for key in ("transfer", "servicehour", "importwait", "verification", "packageissue", "reportedcauses"):
        if key in item:
            result[key] = item[key]
    if item.get("limits"):
        result["limits"] = {k: item["limits"][k] for k in ("download", "upload", "trustImport", "sampling")
                            if k in item["limits"]}
    for key, values in (("checkpoint", ("saved", "retained")), ("flowpause", ("source", "destination", "shared")),
                        ("cleaned", ("yes", "no")), ("sampledstopped", ("yes", "no"))):
        if item.get(key) in values:
            result[key] = item[key]
    if item.get("error"):
        code = item["error"]
        result["error"] = code if isinstance(code, str) and code.isalnum() and len(code) <= 64 else "Other"
    for key in ("jobrate", "hourrate"):
        rate = item.get(key)
        if isinstance(rate, dict) and all(type(rate.get(k)) in (int, float) and 0 <= rate[k] < 1e15
                                          for k in ("documents", "gb")):
            result[key] = {k: rate[k] for k in ("documents", "gb")}
    return result
