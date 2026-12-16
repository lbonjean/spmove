"""Combine small, absent documents in a single isolated Migration API submission."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import quote
from uuid import UUID, uuid5

from document_import import DocumentImport, ImportFailure
import destination_location
import library_document
import selection_scope
from copy_timing import timed
from copy_pressure import width
from staging_names import notebook


# Stay strictly below both Migration API package recommendations.
CURRENT_BYTES=249_999_999
CURRENT_ITEMS=249
FILL_TARGET=225_000_000


def volume(row):
    return sum(v["bytes"] for v in row["versions"])


def candidates(rows, limit=16):
    names, chosen = set(), []
    count = size = 0
    for row in rows:
        name = row["path"].split("/")[-1].casefold()
        count += len(row["versions"])
        size += volume(row)
        if name in names or count > max(100,limit) or size > 100_000_000 or len(chosen) == limit:
            break
        if notebook(name):
            return chosen or [row]
        chosen.append(row)
        names.add(name)
    return chosen


def current_candidates(rows,accept=lambda row: True,limit=CURRENT_ITEMS):
    """Keep the oldest file first, then fill its remaining space with a close fit.

    Only accepted rows consume space. A rejected destination leaves the byte
    and revision budgets available for the next eligible document.
    """
    if not rows:
        return []
    # An existing path cannot reserve capacity or anchor the calculation.
    lead=next((i for i,row in enumerate(rows) if volume(row)<=CURRENT_BYTES
               and len(row["versions"])<=CURRENT_ITEMS and accept(row)),None)
    if lead is None:
        return []
    rows=rows[lead:]
    # Bound the impact of a rejected notebook component to that one file.
    # Other components stay available for subsequent selections.
    if notebook(rows[0]["path"]):
        return [rows[0]] if limit else []
    ordered=sorted((r for r in rows[1:] if not notebook(r["path"])),key=volume,reverse=True)
    room=CURRENT_BYTES-volume(rows[0])
    # Look for a pair that uses more space than the largest single fit.
    left,right=0,len(ordered)-1
    best=0
    pair=None
    while left<right:
        size=volume(ordered[left])+volume(ordered[right])
        if size>room:
            left+=1
        else:
            if size>best:
                best,pair=size,(left,right)
            right-=1
    largest=next((volume(r) for r in ordered if volume(r)<=room),0)
    checked={rows[0]["path"]:True}
    def eligible(row):
        path=row["path"]
        if path not in checked:
            checked[path]=accept(row)
        return checked[path]

    if pair and best>largest and best>=FILL_TARGET-volume(rows[0]):
        i,j=pair
        if eligible(ordered[i]) and eligible(ordered[j]):
            ordered=[ordered[i],ordered[j]]+[r for pos,r in enumerate(ordered) if pos not in pair]
    names=set()
    paths=set()
    accepted=[]
    size=count=0
    for row in [rows[0],*ordered]:
        if count>=CURRENT_ITEMS or len(accepted)>=limit:
            break
        name=row["path"].rsplit("/",1)[-1].casefold()
        n=len(row["versions"])
        amount=volume(row)
        if row["path"].casefold() in paths or name in names:
            continue
        if size+amount>CURRENT_BYTES or count+n>CURRENT_ITEMS:
            continue
        if eligible(row):
            accepted.append(row)
            names.add(name)
            paths.add(row["path"].casefold())
            size+=amount
            count+=n
    return accepted


class Package(DocumentImport):
    def __init__(self, state, job, progress):
        super().__init__(state, job.blobs, job.credential)
        self.guard = getattr(job, "guard", None)
        self.progress = progress
        self.lanes = width(job.state)
        self.timing = progress.get("sync",{}).get("timing")
        self.job_owner = job
        destination_location.check_import(job.state, state)
        self.members = []
        for identity in progress["package"]["ids"]:
            child = DocumentImport(progress["outcomes"][identity]["import"], job.blobs, job.credential)
            destination_location.check_import(job.state, child.state)
            child.guard = self.guard
            if (state["phase"] == "preparing" and state.get("versionmode") == "current"
                    and getattr(job,"next_files",None)):
                from next_reads import key
                child.prefetched = job.next_files.pop(key(child.state),None)
            self.members.append(child)

    def read_back(self, save, recovering=False):
        pending = [(self.progress["outcomes"][identity]["import"], child)
                   for identity,child in zip(self.progress["package"]["ids"],self.members)
                   if self.progress["outcomes"][identity]["import"]["phase"] not in ("verified","mismatch","failed")]
        if recovering:
            # Unknown dispatch status requires the original serial evidence trail.
            for state,child in pending:
                def record(phase, **data):
                    state.update(data, phase=phase)
                    self.job_owner.checkpoint(self.progress)
                child.read_back(record,recovering=True)
        elif pending:
            from staging_index import attach
            if not self.state.get("copyflow"):
                attach(self,pending)
            if (self.state.get("serviceConfirmed") is True or vars(self).get("service_confirmed") is True):
                for _, member in pending:
                    result = self.progress["outcomes"][member.state["sourceitem"]]
                    if (not result.get("previous") and not self.state.get("partial")
                            and self.state.get("importid") and member.state.get("package") == self.state["job"]):
                        member.service_confirmed = True
            # Only after JobEnd. Each child has its own HTTP opener and evidence
            # prefix. The lease owner alone updates the durable checkpoint.
            lanes = vars(self).get("lanes",4)
            # Only read-only observations after a clean JobEnd may be grouped.
            # Drain and checkpoint any completed peers before propagating errors.
            state=self.progress["package"].get("import",{})
            grouped=(vars(self).get("prepared_package") and state.get("phase")=="imported"
                     and state.get("sync")=="current" and state.get("trustImport") is True
                     and state.get("importid") and not state.get("partial"))
            interval=24 if grouped else lanes
            last=monotonic()
            with ThreadPoolExecutor(max_workers=lanes) as pool:
                queue = iter(pending)
                active = {}
                errors = []
                completed = 0
                while True:
                    # Refill only free slots. On error drain the peers already
                    # reading, persist their results and leave the rest for retry.
                    while not errors and len(active) < lanes:
                        member = next(queue, None)
                        if member is None:
                            break
                        state,child = member
                        active[pool.submit(verify_member,child)] = state
                    if not active:
                        break
                    done,_ = wait(active,return_when=FIRST_COMPLETED)
                    for future in done:
                        state = active.pop(future)
                        error = future.exception()
                        if error is not None:
                            errors.append(error)
                        else:
                            values=future.result()
                            if values.pop("listed",False):
                                work=self.progress["package"]
                                work["listed"]=work.get("listed",0)+1
                            state.update(values)
                        completed += 1
                        if completed == interval or (grouped and monotonic()-last>=10):
                            self.job_owner.checkpoint(self.progress)
                            completed = 0
                            last=monotonic()
                if completed:
                    self.job_owner.checkpoint(self.progress)
                if errors:
                    raise errors[0]
        save("verified")


def verify_member(child):
    result = {}
    def record(phase, **data):
        result.update(data,phase=phase)
    try:
        child.read_back(record,recovering=False)
        if vars(child).get("used_listing") is True:
            result["listed"]=True
    except ImportFailure as error:
        if error.code != "HTTP404" or child.operation != "destination-item":
            raise
        if getattr(child,"partial_import",False) is True:
            record("failed",error="ImportErrors")
        elif getattr(child,"confirmed_current_import",False) is True:
            record("failed",error="StagedItemNotFound")
        else:
            raise
    except HTTPError as error:
        if error.code != 409 or child.operation != "destination-readback":
            raise
        error.close()
        record("failed",error="HTTP409")
    except ValueError as error:
        if (child.operation != "destination-readback" or str(error) not in
                ("Revision size changed or transfer was incomplete","Source file changed during inventory")):
            raise
        record("failed",error="UnstableStagingRead")
    if result.get("phase") not in ("verified","mismatch","failed"):
        raise ImportFailure("IncompletePackageReadback")
    return result


def start(job, progress, rows, *, limit=None,skip_existing=False):
    from job_gate import check
    minimum=1 if limit is not None else 2
    if len(rows) < minimum:
        return False
    current=job.state.get("sync") and job.state.get("versionmode")=="current"
    probe=None
    if limit and skip_existing and job.state.get("sync")=="current" and getattr(job,"pipeline_enabled",False) is True:
        from planning_index import absence_probe, planning_paused
        probe=absence_probe(job,rows,progress["folders"])

    def absent(row):
        check(job)
        if row["id"] in progress["outcomes"] or (probe and planning_paused(job)):
            return False
        parent = row["path"].rpartition("/")[0]
        if parent not in progress["folders"] or progress["folders"][parent].get("blocked"):
            return False
        try:
            if probe and probe(row["path"]):
                return True
            if probe and planning_paused(job):
                return False
            if not job.optional_item(row["path"]):
                return True
        except ImportFailure as error:
            if error.code not in ("HTTP400","HTTP403","DestinationParentMismatch"):
                raise
        if skip_existing:
            row["serial"]=True
        return False

    if limit and current and job.state.get("sync")=="current":
        first=rows[0]
        if volume(first)>CURRENT_BYTES:
            # Large current files travel alone, with the same absence check.
            members=[first] if len(first["versions"])==1 and absent(first) else []
        else:
            members=current_candidates(rows,absent,limit)
    else:
        proposed=candidates(rows,limit or (32 if current else 16))
        if len(proposed)<minimum:
            return False
        members=[]
        for row in proposed:
            if absent(row):
                members.append(row)
            elif not skip_existing:
                break
    if len(members) < minimum:
        return False
    initialize(job,progress,members)
    job.checkpoint(progress)
    return True


def initialize(job,progress,members):
    if selection_scope.selected(job.state):
        source = vars(job).get("scope_source") if not job.state.get("sync") else None
        for row in members:
            selection_scope.member(job,row,current=source)
    context=library_document.import_context(job.state)
    ids = [row["id"] for row in members]
    key = str(uuid5(UUID(job.job), "package/" + members[0].get("workid", ids[0])))
    for row in members:
        identity = row["id"]
        child = str(uuid5(UUID(job.job), row.get("workid", identity)))
        state = dict(context, job=child, parent=job.job, kind="library-document", phase="preparing",
                     sourceitem=identity, sourceetag=row["etag"], encodedfile="yes",
                     file=quote(row["path"].split("/")[-1],safe=""), package=key)
        selection_scope.bind_child(job,row,state)
        state.pop("cleaned",None)
        state.pop("ratewindow",None)
        if state.get("copyflow") or vars(job).get("transfer_limits",{}).get("trustImport") is True:
            state["trustImport"]=True
        progress["outcomes"][identity] = {"child":child, "import":state}
    progress["package"] = {"ids":ids, "child":key}


def advance(job, progress, *, reviewed=None):
    selection_scope.inline(job,progress,reviewed)
    package = progress["package"]
    outcomes = progress["outcomes"]
    initial = dict(outcomes[package["ids"][0]]["import"], job=package["child"], phase="requested")
    try:
        with timed(progress.get("sync",{}).get("timing"),"package"):
            state = library_document.advance(job, progress, package, initial,
                factory=lambda state:Package(state,job,progress))
    except (ValueError, HTTPError, ImportFailure) as error:
        # Split only before durable dispatch. Keep the old evidence and never
        # reuse member identities or staging folders for a different manifest.
        if (package.get("import",{}).get("phase") != "preparing" or "batch" not in progress
                or any(outcomes[key]["import"]["phase"] != "preparing" for key in package["ids"])):
            raise
        if isinstance(error,HTTPError) and error.code in (403,404,409):
            error.close()
        elif isinstance(error,ImportFailure) and error.code == "SourceChangedSincePreview":
            pass
        elif str(error) not in ("Revision size changed or transfer was incomplete","Source file changed during inventory"):
            raise
        job.report("sync/split/"+package["child"]+".json",dict(package=package,
                   members=[outcomes[key] for key in package["ids"]]))
        library_document.retain(job,package)
        index = getattr(error,"member_index",None)
        isolated = package["ids"][index] if index is not None else None
        for row in progress["batch"]["documents"]:
            key = row["id"]
            if key in package["ids"]:
                library_document.retain(job,outcomes[key])
                if isolated is None or key == isolated:
                    row["workid"] = row.get("workid",key)+"/individual"
                    outcomes[key] = {}
                else:
                    row["workid"] = row.get("workid",key)+"/regroup"
                    del outcomes[key]
        del progress["package"]
        job.checkpoint(progress)
        return True
    phase = state["phase"]
    if phase in ("requested", "preparing", "dispatching", "submitted"):
        return False
    if phase != "verified":
        library_document.retain(job, package)
        for identity in package["ids"]:
            outcome = outcomes[identity]
            outcome["import"].update(phase=phase)
            outcome.update(outcome="indeterminate" if phase == "indeterminate" else "failed",
                           reason=state.get("error") or "PackageImportFailed")
    else:
        for index, identity in enumerate(package["ids"]):
            child = outcomes[identity]["import"]
            child["lastInPackage"] = index == len(package["ids"]) - 1
            if child["phase"] not in ("verified","mismatch","failed"):
                raise ValueError("Incomplete package verification")
    del progress["package"]
    job.checkpoint(progress)
    return phase != "indeterminate"


def first_publication(job,progress,row):
    """Only a verified, untouched member of this invocation's assignment."""
    result=progress["outcomes"].get(row["id"],{})
    state=result.get("import",{})
    parent=progress["folders"].get(row["path"].rpartition("/")[0],{})
    return (state.get("phase")=="verified" and state.get("package") and not state.get("lastInPackage",True)
            and state.get("sourceitem")==row["id"] and state.get("sourceetag")==row["etag"]
            and state.get("parent")==job.job and result.get("child")==state.get("job")
            and state.get("job")==str(uuid5(UUID(job.job),row.get("workid",row["id"])))
            and all(state.get(k)==job.state.get(k) for k in ("site","destdrive","sourcedrive"))
            and not result.get("previous") and not result.get("publishing") and not result.get("outcome")
            and bool(parent.get("id")))


def publish_ready(job,progress,rows,*,source_window=None):
    """Publish distinct, already verified new files. Keep replacements and cleanup serial."""
    if not progress.get("inline") or progress["sync"]["mode"] != "current":
        return False
    package=progress.get("package")
    if package is not None:
        # Only the leased queue verifier has a closed package at publication.
        state=package.get("import",{})
        if (state.get("phase")!="verified" or state.get("cleaned")!="yes"
                or state.get("job")!=package.get("child") or state.get("parent")!=job.job):
            return False
    from library_job import LibraryJob
    outcomes = progress["outcomes"]
    candidates = []
    paths = set()
    lanes=width(job.state)
    if source_window is not None:
        lanes=min(3,lanes)
    if lanes<2:
        return False
    for row in rows[:10 if source_window is not None else lanes]:
        result = outcomes.get(row["id"],{})
        state = result.get("import",{})
        if package is not None and (state.get("package")!=package["child"] or row["id"] not in package["ids"]):
            if len(candidates)>=lanes:
                break
            return False
        if not first_publication(job,progress,row) or row["path"].casefold() in paths:
            break
        candidates.append(row)
        paths.add(row["path"].casefold())
    chosen=candidates[:lanes]
    if len(chosen)<2:
        return False

    if "destfolder" in job.state:
        from destination_location import verify_parent
        for directory in {row["path"].rpartition("/")[0] for row in chosen}:
            verify_parent(job, directory, progress["folders"][directory]["id"])
    source = job.source()
    for row in chosen:
        outcomes[row["id"]]["publishing"] = True
    job.checkpoint(progress)

    metrics = {row["id"]:{} for row in chosen}
    from dispatch_check import publication_window
    with timed(progress["sync"].get("timing"),"pubsourcegroup"):
        observations={} if job.state.get("copyflow") else publication_window(source,job.state["sourcedrive"],progress,candidates,chosen,
                                        source_window if source_window is not None else {})
    used={}

    def publish(row):
        from job_worker import cleanup
        identity = row["id"]
        result = outcomes[identity]
        state = result["import"]
        worker = LibraryJob(job.state,job.blobs,job.credential)
        worker.guard = job.guard
        if "destfolder" in job.state:
            worker.verified_parents = vars(job).get("verified_parents", {})
        if selection_scope.selected(job.state):
            worker.scope = job.scope
        worker.first_placement = bool(job.state.get("copyflow"))
        worker.publication_times = metrics[identity]
        worker.publication_index = vars(job).get("publication_index")
        worker.version_checks = vars(job).get("version_checks")
        worker._source = source.independent_reader()
        worker.source_publication=observations.get(identity)
        if source_window is not None and state.get("trustImport") is True:
            worker.paired_reads=vars(job).get("publication_reader_pool")
        # The owner already persisted all publication intents. This path can
        # only publish the verified child and never submit or park another file.
        if not state.get("cleaned"):
            worker.guard()
            cleanup(job.blobs,state["job"])
            state["cleaned"] = "yes"
        worker.process_document(row,progress)
        if vars(worker).get("used_publication_source"):
            used[identity]=True
        # A fresh group member can only report this reason before its first move.
        if result.get("reason") == "SourceChangedSincePreview":
            result.pop("publishing",None)

    with ThreadPoolExecutor(max_workers=width(job.state)) as pool:
        futures = [pool.submit(publish,row) for row in chosen]
    if used:
        progress["package"]["publicationSource"]["used"]+=len(used)
    # Merge thread-local durations only after joining. These are aggregate
    # request times and overlap across concurrent publication lanes.
    stats = progress["sync"].get("timing")
    if stats is not None:
        for durations in metrics.values():
            for key,elapsed in durations.items():
                stats[key]=stats.get(key,0)+elapsed
    # The caller checkpoints a successful group after recording elapsed time.
    # On error, save completed peers here before propagating a retry.
    for future in futures:
        if future.exception() is not None:
            job.checkpoint(progress)
            future.result()
    return True
