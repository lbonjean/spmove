"""Private page references for selective review, without a second source scan."""
from collections import Counter
import json
from time import monotonic
from azure.core.exceptions import ResourceNotFoundError
from staging_names import notebook


STAGES = ("download","package","import","preparing","service")
REASONS = ("HTTP403","HTTP404","HTTP409","HTTP429","HTTP503","TimeoutError","SourceChangedSincePreview",
           "JobEvidenceChanged","ImportErrors","FatalError","ValueError","StageError","ImportStatusUnavailable")

# The parent already retains these aggregate codes in diagnostics.issue.
# Never forward a provider message, path or an unrecognised value to the UI.
ISSUE_CODES=frozenset({"mismatch","ImportErrors","FatalError","ExistingDestinationUnverified",
    "SourceChangedSincePreview","PublishedVerificationMismatch","DestinationChangedBeforePublish",
    "VersionSettingsIncompatible","DestinationFolderConflict","HTTP403","HTTP404","HTTP409","HTTP412",
    "HTTP423","SourceMalwareFlag","SourcePendingOperations","IncompleteRevision","RevisionChanged",
    "PublishedIdentityMismatch","ImportStatusUnavailable","DispatchUnconfirmed"})


def public_causes(metadata):
    """Last reported group only. Sealed totals and package counts have different scopes."""
    if metadata.get("kind")!="library" or metadata.get("sync") not in ("current","changes","history"):
        return []
    try:
        if not any(int(metadata.get(k) or 0)>0 for k in ("failed","conflicted")):
            return []
        raw=json.loads(metadata.get("diagnostics") or "{}")["issue"]
        if isinstance(raw,str) and len(raw)<=512:
            return sorted(ISSUE_CODES.intersection(raw.split(",")))
    except (ValueError,TypeError,KeyError,RecursionError):
        pass
    return []


def package_issue(cursor,stage,reason,count):
    if stage in STAGES and 2 <= count <= 250:
        cursor["packageissue"] = [stage,reason if reason in REASONS else "StageError",count]


def package_summary(cursor,results):
    # Older workers retained each failure in the open page without a group summary.
    if "packageissue" not in cursor:
        groups = Counter()
        for result in results:
            if result.get("outcome") != "failed":
                continue
            child, reason = result.get("import",{}), result.get("reason")
            stage = ("preparing" if child.get("phase")=="preparing" and not child.get("importid")
                     else "service" if child.get("phase")=="failed" and reason in ("ImportErrors","FatalError") else None)
            if stage and child.get("package") and reason in REASONS:
                groups[child["package"],stage,reason] += 1
        for (_,stage,reason),count in groups.items():
            package_issue(cursor,stage,reason,count)
    return cursor.get("packageissue")


def public_issue(metadata):
    try:
        stage,reason,count = json.loads(metadata.get("diagnostics","{}"))["packageissue"]
        if (stage in STAGES and reason in REASONS and type(count) is int
                and 2 <= count <= min(int(metadata["failed"]),250)):
            return dict(stage=stage,reason=reason,count=count)
    except (ValueError,TypeError,KeyError):
        pass
    return None


def notebook_delta(documents,outcomes):
    count = 0
    for row in documents:
        if not notebook(row.get("path","")):
            continue
        result = outcomes.get(row["id"],{})
        # Only failed notebook rows can be carried from a sealed page. An
        # unresolved retry stays counted until its replacement outcome is saved.
        pending = result.get("retrying") and not result.get("outcome")
        count += int(bool(pending) or result.get("outcome") == "failed")
        count -= int("priorpage" in row)
    return count


def record(index,documents,outcomes):
    if any(item.get("outcome") in ("failed","conflicted","indeterminate") or item.get("observation")
           for item in outcomes.values()):
        index["pages"].append(index["next"])
    index["notes"] += notebook_delta(documents,outcomes)
    index["next"] += 1


def remember_closed(cursor,outcomes):
    """Keep terminal IDs across delta pages. A renamed file retains its ID."""
    closed=cursor.setdefault("closedIds",{})
    for key,result in outcomes.items():
        if result.get("outcome") in ("failed","conflicted"):
            closed[key]=True


def restore_closed(job,progress):
    """Upgrade an existing private checkpoint once, in sealed page order."""
    cursor=progress["sync"]
    if "closedIds" in cursor:
        return True
    if not cursor.get("failed") and not cursor.get("conflicted"):
        cursor["closedIds"]={}
        return True
    from history_exclusions import collect
    index=cursor.setdefault("closedScan",dict(next=0,items={}))
    stop=monotonic()+15
    while index["next"]<cursor["page"]:
        job.guard()
        collect(index,job.saved(f"sync/results/{index['next']}.json"))
        if monotonic()>=stop and index["next"]<cursor["page"]:
            job.checkpoint(progress)
            job.continue_ready=True
            job.pipeline_continue=True
            job.exclusion_continue=True
            return False
    cursor["closedIds"]=dict.fromkeys(index["items"],True)
    del cursor["closedScan"]
    job.checkpoint(progress)
    return True


def catch_up(job, cursor):
    """Bound legacy reads. Never block the copy on missing diagnostic evidence."""
    index = cursor.setdefault("review",dict(next=0,pages=[],notes=0))
    if index.get("incomplete"):
        return
    for page in range(index["next"],min(cursor["page"],index["next"]+8)):
        try:
            saved = job.saved(f"sync/results/{page}.json")
            record(index,saved["documents"],saved["outcomes"])
        except (KeyError,ValueError,ResourceNotFoundError):
            index["incomplete"] = True
            return


def count(progress,failed):
    cursor = progress["sync"]
    index = cursor.get("review",{})
    if index.get("incomplete") or index.get("next") != cursor["page"]:
        return ""
    total = index["notes"] + notebook_delta(progress.get("batch",{}).get("documents",[]),progress["outcomes"])
    return str(total) if 0 <= total <= failed else ""
