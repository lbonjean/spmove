"""Verify unchanged single-version neighbours in a full history pass."""
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from threading import Lock, local
from time import monotonic
from urllib.error import HTTPError

from import_metadata import expansion_ready
from library_inventory import compatible
import replacement
from source_inventory import GRAPH, segment, transfer_opener
from staging_names import notebook
from document_import import ImportFailure


def source_matches(job, source, row):
    """Always finish a skip with a fresh source observation."""
    url = (GRAPH + "/drives/" + segment(job.state["sourcedrive"]) + "/items/"
           + segment(row["id"]) + "?$select=id,eTag")
    pressure = getattr(source, "pressure", None)
    reads = vars(pressure).get("source_reads") if pressure else None
    item = reads.metadata(source, url) if reads else source.metadata(url)
    return bool(row.get("etag") and item.get("id") == row["id"] and item.get("eTag") == row["etag"])


def candidates(progress, rows, settings):
    """Preserve order and stay within the already prepared folder prefix."""
    paths = set()
    keys = set()
    cursor = progress["sync"]
    closed = cursor.get("exclusions", {}).get("items", {})
    for row in rows[:48]:
        key, path = row["id"], row["path"]
        parent, _, name = path.rpartition("/")
        folder = progress["folders"].get(parent, {})
        revisions = row.get("versions", [])
        if (key in keys or key in progress["outcomes"] or key in closed or key in cursor.get("closedIds", {})
                or not row.get("etag") or row.get("workid") != str(cursor["page"]) + "/" + key
                or row.get("serial") or row.get("omission") or row.get("deltaparent")
                or len(revisions) != 1 or revisions[0].get("label") != "1.0"
                or type(revisions[0].get("bytes")) is not int or not 0 <= revisions[0]["bytes"] <= 100_000_000
                or path.casefold() in paths or notebook(name.casefold())
                or not folder.get("id") or folder.get("blocked") or not compatible([row], settings, "history")):
            break
        paths.add(path.casefold())
        keys.add(key)
        yield row


def common_parent(rows):
    """Spend no more than one folder request per sixteen eligible neighbours."""
    if len(rows)<16:
        return None
    parent=rows[0].get("historyparent")
    if not isinstance(parent,str) or not parent:
        return None
    limit=999*(len(rows)//16)
    if all(r.get("historyparent")==parent and type(r.get("parentcount")) is int
           and len(rows)<=r["parentcount"]<=limit for r in rows):
        return parent


def confirm_source(job,source,rows,parent,pool,deadline):
    """Read the live folder after the target checks. Re-read uncertain items individually."""
    from history_snapshot import observe
    pressure=source.pressure
    if not rows or pressure.low or monotonic()>=deadline:
        return []
    job.guard()
    hints={r["id"]:dict(name=r["path"].rsplit("/",1)[-1],size=r["versions"][0]["bytes"],
                        eTag=r["etag"],parentReference=dict(id=parent)) for r in rows}
    confirmed=observe(source,job.state["sourcedrive"],hints,dict.fromkeys(hints,False))
    pressure.check()
    verified=[]
    def check(row):
        return row["id"] in confirmed or source_matches(job,source,row)
    for offset in range(0,len(rows),3):
        wave=rows[offset:offset+3]
        if (pressure.low or monotonic()>=deadline) and any(r["id"] not in confirmed for r in wave):
            break
        checks=list(pool.map(check,wave))
        pressure.check()
        for row,valid in zip(wave,checks,strict=True):
            if not valid:
                return verified
            verified.append(row["id"])
    return verified


def overlap_ready(job,probe):
    """Only independent tenants with three proven destination controls may overlap reads."""
    origin=job.state.get("sourcetenant")
    target=job.state.get("desttenant")
    return bool(isinstance(origin,str) and origin and isinstance(target,str) and target
                and origin.casefold()!=target.casefold() and probe and expansion_ready(probe))


def overlap_prefix(job,source,rows,check_target,pool,deadline,probe):
    """Keep up to three final source GETs in flight during just the next target wave."""
    pressure=source.pressure
    accepted=[]

    def confirm(row):
        try:
            return source_matches(job,source,row)
        except HTTPError as error:
            if error.code not in (400,403,404):
                raise
            error.close()
            return False
        except ImportFailure as error:
            if error.code not in ("HTTP400","HTTP403","HTTP404","DestinationParentMismatch"):
                raise
            return False

    def consume(tasks):
        # Drain the entire wave before accepting anything. A 429 on a later
        # identity takes precedence over an earlier ordinary mismatch.
        results=[(key,task.result()) for key,task in tasks]
        pressure.check()
        for key,ok in results:
            if not ok:
                return False
            accepted.append(key)
        return True

    pending=[]
    with ThreadPoolExecutor(max_workers=3) as reads:
        for offset in range(0,len(rows),3):
            if pressure.low or pressure.status or monotonic()>=deadline:
                break
            job.guard()
            wave=rows[offset:offset+3]
            verified=list(pool.map(check_target,wave))
            if not consume(pending):
                return accepted,False
            pending=[]
            if pressure.low or monotonic()>=deadline:
                break
            job.guard()
            for row,ok in zip(wave,verified,strict=True):
                if not ok:
                    break
                pending.append((row["id"],reads.submit(confirm,row)))
            if not all(verified):
                break
            if not expansion_ready(probe):
                # The combined read fell back to the full proof. Drain this
                # wave and return the next untouched row to the ordinary path.
                complete=consume(pending)
                return accepted,complete
        consume(pending)
    return accepted,False


def skip_prefix(job, progress, rows, settings, source, deadline):
    """Only the leased owner records skips. Never parallelize a replacement or import."""
    pressure = getattr(getattr(job, "guard", None), "pressure", None)
    if (job.state.get("sync") != "history" or job.state.get("versionmode") != "history"
            or progress["sync"].get("mode") != "history" or not progress.get("inline")
            or "pipeline" in progress or "package" in progress or job.state.get("limited")
            or vars(job).get("transfer_limits", {}).get("trustImport") is not True
            or not pressure or getattr(source, "pressure", None) is not pressure
            or not all(vars(pressure).get(k) for k in ("destination_reads", "source_reads"))
            or pressure.low or pressure.status or monotonic() >= deadline):
        return False
    group = list(candidates(progress, rows, settings))
    if len(group) < 3:
        return False
    thread = local()
    # This evidence is scoped to one read-only prefix. Never use a previous
    # invocation's favourable sample to authorize another combined observation.
    probe=(Lock(),{}) if len(group)>=9 else None
    source_parent=common_parent(group)

    def unchanged(row,*,target_only=False):
        if not hasattr(thread, "reader"):
            reader = thread.reader = copy(job)
            reader.state = dict(job.state)
            reader.http = transfer_opener()
        reader = thread.reader
        outcome = {}
        try:
            existing = reader.optional_item(row["path"])
            parent, _, name = row["path"].rpartition("/")
            ref = (existing or {}).get("parentReference") or {}
            if (not existing or existing.get("name") != name or not isinstance(existing.get("file"), dict)
                    or any(k in existing for k in ("remoteItem", "folder", "package", "deleted"))
                    or existing.get("size") != row["versions"][0]["bytes"]
                    or ref.get("driveId") != reader.state["destdrive"] or ref.get("id") != progress["folders"][parent]["id"]):
                return False
            replacement.classify(reader, row, existing, outcome, skip_probe=probe)
            return (outcome.get("outcome") == "skipped" and not outcome.get("previous")
                    and (target_only or bool(source_parent) or source_matches(reader, source, row)))
        except HTTPError as error:
            if error.code not in (400, 403, 404):
                raise
            error.close()
            return False
        except ImportFailure as error:
            if error.code not in ("HTTP400", "HTTP403", "HTTP404", "DestinationParentMismatch"):
                raise
            return False

    accepted = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        while len(accepted)<len(group):
            offset=len(accepted)
            if pressure.low or pressure.status or monotonic() >= deadline:
                break
            if not source_parent and offset>=3 and len(group)-offset>=6 and overlap_ready(job,probe):
                confirmed,resume=overlap_prefix(job,source,group[offset:],lambda row:unchanged(row,target_only=True),
                                                pool,deadline,probe)
                accepted.extend(confirmed)
                if resume:
                    continue
                break
            job.guard()
            wave = group[offset:offset+3]
            verified = list(pool.map(unchanged, wave))
            pressure.check()
            for row, same in zip(wave, verified, strict=True):
                if not same:
                    break
                accepted.append(row["id"])
            if not all(verified):
                break
        if source_parent:
            accepted=confirm_source(job,source,group[:len(accepted)],source_parent,pool,deadline)
    job.guard()
    if probe and probe[1]:
        totals=progress["sync"].setdefault("historyExpansion",{})
        for key,count in probe[1].items():
            totals[key]=totals.get(key,0)+count
    for key in accepted:
        progress["outcomes"][key] = dict(outcome="skipped", reason="")
    return bool(accepted)
