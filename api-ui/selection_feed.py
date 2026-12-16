"""Initial drive enumeration and incremental, selection-aware Graph delta handling."""
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from azure.core.exceptions import ResourceExistsError

import job_gate
import pipeline_buffer
from selection_browse import identity
from selection_membership import Index, member, pages
from selection_pages import CHUNK, read, store, tree_page
import selection_profiles as profiles
from selection_rules import Drive, digest
import selection_scope as scope
from source_inventory import GRAPH, segment
from document_import import ImportFailure


BATCH = 100


def checked_link(drive, link):
    """Allow Graph's two drive-root delta spellings, including function-style tokens."""
    from library_sync import checked_link as checked
    checked(drive,link)
    if len(link)>16384 or any(ord(c)<33 or ord(c)==127 or c=="\\" for c in link):
        raise ImportFailure("InvalidDeltaLink")
    parsed = urlsplit(link)
    prefix = "/v1.0/drives/"+drive+"/"
    path = parsed.path.replace("%21","!")
    route = path.removeprefix(prefix)
    match = re.fullmatch(r"root/(?:microsoft\.graph\.)?delta(?:\(token='([^'()/]+)'\))?",route,re.I)
    if not path.startswith(prefix) or not match or not parsed.query and not match[1]:
        raise ImportFailure("InvalidDeltaLink")
    # Only the explicit pre-baseline request may ask Graph to skip all prior changes.
    tokens = [value for key,value in parse_qsl(parsed.query,keep_blank_values=True)
              if key.lstrip("$").casefold()=="token"]
    if match[1]:
        tokens.append(unquote(match[1]))
    if len(tokens)>1 or any(value.strip().casefold() in ("","latest") for value in tokens):
        raise ImportFailure("InvalidDeltaLink")
    return link


def start(job):
    mode,profile = job.state["versionmode"],job.scope_profile
    changes = job.state["sync"]=="changes"
    if (not profile or job.state.get("limit") or mode not in profiles.POLICIES
            or not changes and job.state["sync"]!=mode):
        raise ImportFailure("InvalidSelection")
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
    except ImportFailure as error:
        if error.code!="DeltaExpiredFullSyncRequired":
            raise
        invalidate(job,state)
        raise ImportFailure("SelectionBaselineRequired") from None
    return events,field,checked_link(job.scope.drive,following)


def read_events(job, state):
    """Stream a baseline. For changes, process pages backwards after observing the final link."""
    changes = bool(state["origin"])
    url = state["graph"]
    if not changes and not state["publish"]:
        # This earlier change point covers edits made while the baseline is running.
        empty,field,point = delta(job,state,url+"?token=latest")
        if empty or field!="end":
            raise ImportFailure("IncompleteDelta")
        state["publish"] = point
    files = {} if not changes else None
    events,field,following = delta(job,state,url,files=files)
    state["visited"].append(digest(url))
    if field=="next" and digest(following) in state["visited"]:
        raise ImportFailure("IncompleteDelta")
    state["graph"] = following if field=="next" else None
    if changes and field=="end":
        state["publish"] = following
    try:
        # A complete native file facet can rule out an unrelated parent in the
        # initial enumeration. Keep IDs only, including for large Graph pages.
        pairs = [[identity(key),deleted,identity(files[key]["parentReference"]["id"]) if files and key in files else None]
                 for key,deleted in events.items()]
    except ValueError:
        raise ImportFailure("IncompleteDelta") from None
    # Consume the next chunk in memory. Persist only deferred chunks so an
    # ordinary baseline page needs no event-blob write and immediate reread.
    chunks = [pairs[offset:offset+BATCH] for offset in range(0,len(pairs),BATCH)]
    if not changes:
        chunks.reverse()
    current = chunks.pop() if chunks and not (changes and state["graph"]) else None
    state["events"].extend(store(job,"events",chunk) for chunk in chunks)
    return current


def visit(job, index, state):
    """Resolve current ancestry before any version work. Walk only newly affected subtrees."""
    changes = bool(state["origin"])
    roots,rows = [],[]
    events = None
    if not state["walk"]:
        if state["graph"] and (changes or not state["events"]):
            events = read_events(job,state)
        if changes and state["graph"]:
            return rows
        if not events and state["events"]:
            events = read(job,"events",state["events"].pop())
        if not events:
            return rows

    # The Worker validates every explicit choice at delivery, dispatch and
    # promotion. A fresh reader checks the actual ancestry of this page.
    source = Drive.runtime(job.scope.drive,job.source(),lambda:job_gate.check(job))
    if source.root()["id"]!=state["root"]:
        raise ImportFailure("SelectionReviewRequired")

    def admit(entry, *, walking=False, observed=False):
        if not entry["path"]:
            return
        key = entry["id"]
        folder = entry["kind"]=="folder"
        shell = not job.scope.matches(entry)
        first = key not in index.emitted
        if not entry["etag"]:
            raise ImportFailure("SelectionReviewRequired")
        if shell:
            if not folder or not any(r["include"] and key in r["ancestors"] for r in job.scope.rules):
                raise ImportFailure("SelectionReviewRequired")
            if first:
                index.change("shell",key)
        else:
            row = member(entry)
            old = index.rows.get(key)
            if changes and (key in index.events and not old or not first and index.emitted[key]!=digest(row)):
                # The last observations could not be reconciled in this pass.
                raise ImportFailure("SelectionReviewRequired")
            if folder:
                moved = not old or old["path"]!=row["path"] or old["ancestors"]!=row["ancestors"]
                if moved and old:
                    index.change("drop",key)
                # The baseline can see the new folder location after it already
                # filtered the children at their old location. Replay this first
                # overlapping folder event even when its recorded path matches.
                overlap = observed and index.after_baseline and key not in job.scope.locations
                if (changes and not walking
                        and (moved or overlap and not index.walked.intersection([key,*entry["ancestors"]]))
                        and not any(root["id"] in entry["ancestors"] for root in roots)):
                    index.change("walked",key)
                    roots[:] = [root for root in roots if key not in root["ancestors"]]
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
        job.scope_source = source
        token = state["walk"]
        block,_,field,following = tree_page(job,read(job,"cursor",token),token)
        state["walk"] = None if field=="end" else following
        for key,path,etag,folder,extra in block:
            admit(dict(id=key,path=path.split("/"),etag=etag,kind="folder" if folder else "file",**extra),walking=True)
        return rows

    candidates = []
    for key,deleted,parent_hint in events:
        if changes and key in index.events:
            continue
        if (not changes and parent_hint and key not in job.scope.locations and key not in index.rows
                and not job.scope.matches(source.resolve(parent_hint))):
            continue
        candidates.append((key,deleted))
    source.prime(key for key,deleted in candidates if not deleted)
    for key,deleted in candidates:
        if deleted:
            if key==state["root"] or key in job.scope.locations:
                raise ImportFailure("SelectionReviewRequired")
            if key in index.rows:
                index.change("drop",key)
        else:
            entry = source.resolve(key)
            if job.scope.matches(entry):
                for parent in entry["ancestors"]:
                    admit(source.resolve(parent))
                admit(entry,observed=True)
            elif key in index.rows:
                index.change("drop",key)
        if changes:
            index.change("event",key)
    if roots:
        from library_inventory import start_scan
        scan = start_scan(job.scope.drive,job.scope)
        scan["pending"] = roots
        state["walk"] = store(job,"cursor",dict(scan=scan,pages=[],tail=[]))
    return rows


def page(job, state, token):
    if (state["format"]!=1 or state["profile"]!=job.scope_profile or state["mode"]!=job.state["versionmode"]
            or bool(state["origin"])!=(job.state["sync"]=="changes")):
        raise ImportFailure("InvalidSelection")
    if "members" in state:
        return departures(job,state,[])
    cache = vars(job).setdefault("_feed_index",{})
    index = cache.pop("index",None) if cache.get("token")==token else None
    if index is None:
        try:
            index = Index(job,state)
        except ImportFailure as error:
            if error.code=="SelectionBaselineRequired":
                invalidate(job,state)
            raise
    rows = visit(job,index,state)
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
        raise ImportFailure("DeltaCheckpointChanged")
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
    except ImportFailure as error:
        if error.code!="DeltaCheckpointChanged" or profiles.download(blob)[0]!=value:
            raise
    return True
