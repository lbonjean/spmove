"""Initial drive enumeration and incremental, selection-aware Graph delta handling."""
import re
from urllib.parse import urlsplit

from azure.core.exceptions import ResourceExistsError

import pipeline_buffer
from selection_browse import identity
from selection_membership import Index, member, pages
from selection_pages import CHUNK, read, store, tree_page
import selection_profiles as profiles
from selection_rules import Drive, digest
import selection_scope as scope
from source_inventory import GRAPH, segment
from trial_import import TrialError


BATCH = 100


def checked_link(drive, link):
    """Allow Graph's two drive-root delta spellings, including function-style tokens."""
    from library_sync import checked_link as checked
    checked(drive,link)
    if len(link)>16384 or any(ord(c)<33 or ord(c)==127 or c=="\\" for c in link):
        raise TrialError("InvalidDeltaLink")
    parsed = urlsplit(link)
    prefix = "/v1.0/drives/"+drive+"/"
    path = parsed.path.replace("%21","!")
    route = path.removeprefix(prefix)
    if (not path.startswith(prefix) or not re.fullmatch(r"root/(?:microsoft\.graph\.)?delta(?:\(token='[^'()/]+'\))?",route,re.I)
            or not parsed.query and "(" not in route or parsed.query.casefold()=="token=latest"):
        raise TrialError("InvalidDeltaLink")
    return link


def start(job):
    mode,profile = job.state["versionmode"],job.scope_profile
    changes = job.state["sync"]=="changes"
    if (not profile or job.state.get("limit") or mode not in profiles.POLICIES
            or not changes and job.state["sync"]!=mode):
        raise TrialError("InvalidSelection")
    origin = None
    if changes:
        origin,prior = profiles.checkpoint(job.blobs,job.state,profile,mode)
        url = origin["link"]
    else:
        _,prior = profiles.download(profiles.checkpoint_blob(job.blobs,job.state,profile,mode))
        url = GRAPH+"/drives/"+segment(job.scope.drive)+"/root/delta"
    state = dict(format=1,profile=profile,mode=mode,root=job.scope_source.root()["id"],prior=prior,
                 origin=origin,graph=url,publish=None,visited=[],events=[],walk=None,parts=[],tail=[])
    return store(job,"cursor",state)


def invalidate(job, state):
    """Keep the original checkpoint intact while hiding an unusable changes option."""
    if state["origin"]:
        try:
            profiles.expiry(job.blobs,state["origin"]).upload_blob(b"true",overwrite=False)
        except ResourceExistsError:
            pass


def delta(job, state, link, *, files=None):
    from library_sync import read_delta
    try:
        events,field,following = read_delta(job.source(),job.scope.drive,dict(link=link),files=files)
    except TrialError as error:
        if error.code!="DeltaExpiredFullSyncRequired":
            raise
        invalidate(job,state)
        raise TrialError("SelectionBaselineRequired") from None
    return events,field,checked_link(job.scope.drive,following)


def read_events(job, state):
    """Stream a baseline. For changes, process pages backwards after observing the final link."""
    changes = bool(state["origin"])
    url = state["graph"]
    if not changes and not state["publish"]:
        # This earlier change point covers edits made while the baseline is running.
        empty,field,point = delta(job,state,url+"?token=latest")
        if empty or field!="end":
            raise TrialError("IncompleteDelta")
        state["publish"] = point
    files = {} if not changes else None
    events,field,following = delta(job,state,url,files=files)
    state["visited"].append(digest(url))
    if field=="next" and digest(following) in state["visited"]:
        raise TrialError("IncompleteDelta")
    state["graph"] = following if field=="next" else None
    if changes and field=="end":
        state["publish"] = following
    try:
        # A complete native file facet can rule out an unrelated parent in the
        # initial enumeration. Keep IDs only, including for large Graph pages.
        pairs = [[identity(key),deleted,identity(files[key]["parentReference"]["id"]) if files and key in files else None]
                 for key,deleted in events.items()]
    except ValueError:
        raise TrialError("IncompleteDelta") from None
    chunks = [store(job,"events",pairs[offset:offset+BATCH]) for offset in range(0,len(pairs),BATCH)]
    state["events"].extend(chunks if changes else reversed(chunks))


def visit(job, source, index, state):
    """Resolve current ancestry before any version work. Walk only newly affected subtrees."""
    changes = bool(state["origin"])
    roots,rows = [],[]

    def admit(entry, *, walking=False):
        if not entry["path"]:
            return
        key = entry["id"]
        folder = entry["kind"]=="folder"
        shell = not job.scope.matches(entry)
        first = key not in index.emitted
        if not entry["etag"]:
            raise TrialError("SelectionReviewRequired")
        if shell:
            if not folder or not any(r["include"] and key in r["ancestors"] for r in job.scope.rules):
                raise TrialError("SelectionReviewRequired")
            if first:
                index.change("shell",key)
        else:
            row = member(entry)
            old = index.rows.get(key)
            if changes and not first and index.emitted[key]!=digest(row):
                # The last observations could not be reconciled in this pass.
                raise TrialError("SelectionReviewRequired")
            if folder and (not old or old["path"]!=row["path"] or old["ancestors"]!=row["ancestors"]):
                if old:
                    index.change("drop",key)
                if changes and not walking and first and not any(root["id"] in entry["ancestors"] for root in roots):
                    roots.append(dict(id=key,path=entry["path"],ancestors=entry["ancestors"]))
            if first or index.rows.get(key)!=row:
                index.change("member",row)
        if first:
            extra = dict(ancestors=entry["ancestors"])
            if shell:
                extra["shell"] = True
            if not folder:
                extra["size"] = entry.get("size")
            rows.append([key,"/".join(entry["path"]),entry["etag"],folder,extra])

    if state["walk"]:
        token = state["walk"]
        block,_,field,following = tree_page(job,read(job,"cursor",token),token)
        state["walk"] = None if field=="end" else following
        for key,path,etag,folder,extra in block:
            admit(dict(id=key,path=path.split("/"),etag=etag,kind="folder" if folder else "file",**extra),walking=True)
        return rows

    if state["graph"] and (changes or not state["events"]):
        read_events(job,state)
    if changes and state["graph"] or not state["events"]:
        return rows
    for key,deleted,parent_hint in read(job,"events",state["events"].pop()):
        if changes:
            if key in index.events:
                continue
            index.change("event",key)
        if deleted:
            if key==state["root"] or key in job.scope.locations:
                raise TrialError("SelectionReviewRequired")
            if key in index.rows:
                index.change("drop",key)
            continue
        if (not changes and parent_hint and key not in job.scope.locations and key not in index.rows
                and not job.scope.matches(source.resolve(parent_hint))):
            continue
        entry = source.resolve(key)
        if not job.scope.matches(entry):
            if key in index.rows:
                index.change("drop",key)
            continue
        for parent in entry["ancestors"]:
            admit(source.resolve(parent))
        admit(entry)
    if roots:
        from library_inventory import start_scan
        scan = start_scan(job.scope.drive,job.scope)
        scan["pending"] = roots
        state["walk"] = store(job,"cursor",dict(scan=scan,pages=[],tail=[]))
    return rows


def page(job, state, token):
    if (state["format"]!=1 or state["profile"]!=job.scope_profile or state["mode"]!=job.state["versionmode"]
            or bool(state["origin"])!=(job.state["sync"]=="changes")):
        raise TrialError("InvalidSelection")
    if "members" in state:
        return departures(job,state,[])
    source = Drive(job.scope.drive,job.source().metadata)
    if source.root()["id"]!=state["root"]:
        raise TrialError("SelectionReviewRequired")
    job.scope.verify(source)
    job.scope_source = source
    cache = vars(job).setdefault("_feed_index",{})
    index = cache.pop("index",None) if cache.get("token")==token else None
    if index is None:
        try:
            index = Index(job,state)
        except TrialError as error:
            if error.code=="SelectionBaselineRequired":
                invalidate(job,state)
            raise
    rows = visit(job,source,index,state)
    if state["graph"] or state["walk"] or state["events"]:
        index.checkpoint(job,state)
        following = store(job,"cursor",state)
        cache.update(token=following,index=index)
        return rows,[],"next",following

    # Only known members that are still absent after all branch updates depart.
    removed = sorted(index.prior.keys()-index.rows.keys())
    state["departures"] = [store(job,"departures",removed[i:i+CHUNK]) for i in range(0,len(removed),CHUNK)]
    state.update(members=index.snapshot(job,state["root"]),admitted=len(index.files))
    for field in ("visited","parts","tail"):
        del state[field]
    return departures(job,state,rows)


def departures(job, state, rows):
    removed = read(job,"departures",state["departures"].pop()) if state["departures"] else []
    phase = "next" if state["departures"] else "end"
    return rows,removed,phase,store(job,"cursor",state)


def promote(job, cursor):
    """One conditional write publishes the link together with its verified membership."""
    import job_gate
    gate = job_gate.of(job)
    closed = job.state.get("phase") == "completed"
    replay = (closed and gate and gate.value["status"]=="completing"
              and gate.value["result"]["promote"] and job.state.get("checkpoint")=="saved")
    if (not job.scope_profile or not job.state.get("sync") or job.state.get("limit")
            or job.state.get("phase") not in ("requested","preparing") and not replay
            or pipeline_buffer.withheld(cursor)
            or cursor.get("failed") or cursor.get("conflicted") or cursor.get("blockedfolders")
            or cursor.get("scopedigest")!=job.state.get("scopedigest") or cursor.get("mode")!=job.state["versionmode"]
            or not cursor.get("end")):
        return False
    saved = job.progress()
    complete = saved.get("sync",{})
    fields = ("mode","scopedigest","end","page","created","updated","skipped","failed","conflicted","blockedfolders")
    if (any(complete.get(k)!=cursor.get(k) for k in fields) or pipeline_buffer.withheld(complete)
            or any(k in saved for k in ("batch","package","pipeline")) or saved.get("outcomes")):
        return False
    state = read(job,"cursor",cursor["end"])
    ref,mode = job.scope_profile,cursor["mode"]
    if (state.get("profile")!=ref or state.get("mode")!=mode or not state.get("members")
            or state["graph"] or state["events"] or state["walk"] or state["departures"]
            or state["admitted"]!=sum(cursor[k] for k in ("created","updated","skipped"))):
        return False
    value = dict(format=1,binding=profiles.checkpoint_binding(job.state,ref,mode),job=job.job,
                 scopedigest=job.state["scopedigest"],members=state["members"],
                 link=checked_link(job.state["sourcedrive"],state["publish"]))
    blob = profiles.checkpoint_blob(job.blobs,job.state,ref,mode)
    existing,etag = profiles.download(blob)
    if existing==value:
        return True
    # A previous delivery can have published the checkpoint and terminal
    # metadata before losing the response to the conditional claim release.
    # A terminal parent can only recognize its exact prior promotion.
    if closed or etag!=state["prior"]:
        raise TrialError("DeltaCheckpointChanged")
    scope.load(job,verify=True)
    pages(job,job,state["members"],job.scope_source.root()["id"])
    _,catalog,_ = profiles.catalog(job.blobs,job.state)
    if profiles.reference(ref["id"],profiles.record_for(catalog,ref["id"]))!=ref:
        return False
    job.guard()
    if gate:
        gate.completing("completed", promote=True)
    try:
        profiles.write(blob,value,etag,"DeltaCheckpointChanged")
    except TrialError as error:
        if error.code!="DeltaCheckpointChanged" or profiles.download(blob)[0]!=value:
            raise
    return True
