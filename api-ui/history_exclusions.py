"""Carry closed outcomes into the same operator's next matching history pass."""
from collections import Counter
from datetime import datetime
from time import monotonic
from uuid import UUID

from trial_import import TrialError
import job_control
import selection_scope


BINDING=("submitter","sourcetenant","sourcesite","sourcedrive","desttenant","destsite","destdrive")
CLOSED=("failed","conflicted")


def latest(job):
    """Select after claiming the library, never from a browser-supplied job ID."""
    latest_end=None
    previous=None
    for container in job.blobs.list_containers(name_starts_with="spmove-job-",include_metadata=True):
        state=container.metadata or {}
        if (state.get("kind")!="library" or state.get("phase") not in ("completed",selection_scope.PREFIX+"completed")
                or state.get("scopekey")!=job.state.get("scopekey")
                or state.get("sync") not in ("current","history")
                or not all(state.get(key) and state[key]==job.state.get(key) for key in BINDING)):
            continue
        state=job_control.control_state(state)
        if state.get("phase")!="completed":
            continue
        if container.name!="spmove-job-"+str(UUID(state["job"])):
            raise TrialError("InvalidPriorCopy")
        ended=datetime.fromisoformat(state["ended"])
        if latest_end is None or ended>latest_end:
            latest_end,previous=ended,state
    if previous is None or not any(int(previous[key]) for key in CLOSED):
        return None
    from library_job import LibraryJob
    prior_job=LibraryJob(previous,job.blobs,job.credential)
    selection_scope.load(prior_job)
    prior=prior_job.progress()
    cursor=prior["sync"]
    if ("end" not in cursor or "batch" in prior or "pipeline" in prior
            or cursor["mode"]!=previous["sync"] or type(cursor["page"]) is not int
            or any(int(previous[key])!=cursor[key] for key in CLOSED)):
        raise TrialError("InvalidPriorCopy")
    index=dict(job=previous["job"],pages=cursor["page"],next=0,items={},
               expected={key:cursor[key] for key in CLOSED})
    if selection_scope.selected(previous):
        if cursor.get("scopedigest")!=previous["scopedigest"]:
            raise TrialError("InvalidPriorCopy")
        index["scopedigest"]=previous["scopedigest"]
    # Only the immediate successor of the dedicated parser trial can use
    # that session. Never infer permission from a library name or a failure.
    if (previous["sync"]=="current" and previous.get("sealedpackage")
            and previous.get("parserretry")=="done" and previous.get("parserrestore")=="done"
            and previous.get("parsercontinuation")=="active"
            and previous.get("destname") and previous["destname"]==job.state.get("destname")):
        index["parserOrigin"]=previous["job"]
    return index


def collect(index,page):
    """Later sealed pages may supersede failures from older worker versions."""
    items=index["items"]
    for row in page["documents"]:
        key=row["id"]
        result=page["outcomes"][key]["outcome"]
        if result in CLOSED:
            items[key]=[result,row["path"]]
        elif result in ("created","updated","skipped"):
            items.pop(key,None)
        else:
            raise TrialError("InvalidPriorCopy")
    index["next"]+=1


def load(job,progress):
    cursor=progress["sync"]
    index=cursor.get("exclusions")
    if not index or index.get("ready"):
        return True
    if job.state.get("sync")!="history" or cursor["page"] or "batch" in progress:
        raise TrialError("InvalidPriorCopy")
    from library_job import LibraryJob
    previous=LibraryJob(dict(job.state,job=str(UUID(index["job"]))),job.blobs,job.credential)
    if selection_scope.selected(job.state) or "scopedigest" in index:
        original=previous.saved("scope.json")
        if (not selection_scope.selected(job.state) or selection_scope.digest(original)!=index.get("scopedigest")
                or original["binding"]["job"]!=previous.job or selection_scope.scope_key(original)!=job.state["scopekey"]):
            raise TrialError("InvalidPriorCopy")
        previous.state.update(original["binding"],scopedigest=index["scopedigest"],versionmode=original["mode"])
        selection_scope.load(previous)
    deadline=monotonic()+40
    while index["next"]<index["pages"]:
        job.guard()
        page=previous.saved(f"sync/results/{index['next']}.json")
        if selection_scope.selected(job.state):
            for row in page["documents"]:
                selection_scope.member(previous,row)
        collect(index,page)
        if monotonic()>=deadline:
            job.checkpoint(progress)
            job.exclusion_continue=True
            job.continue_ready=True
            return False
    counts=Counter(result for result,path in index["items"].values())
    if any(counts[key]!=index["expected"][key] for key in CLOSED):
        raise TrialError("InvalidPriorCopy")
    index["ready"]=True
    job.checkpoint(progress)
    return True


def exclude(cursor,events,progress):
    index=cursor.get("exclusions")
    if not index:
        return []
    if not index.get("ready") or cursor["mode"]!="history":
        raise TrialError("InvalidPriorCopy")
    closed=[]
    seen=index.setdefault("seen",{})
    for key in list(events):
        if events[key] or key not in index["items"]:
            continue
        outcome,path=index["items"][key]
        del events[key]
        if key in seen:
            continue
        seen[key]=True
        progress["outcomes"][key]=dict(outcome=outcome,reason="PreviouslyClosed")
        closed.append(dict(id=key,path=path,versions=[]))
    return closed
