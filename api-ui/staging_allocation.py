"""Keep Graph staging-folder allocation outside dense migration number ranges."""
from time import monotonic
from urllib.parse import unquote, urlsplit
from uuid import UUID

from source_inventory import GRAPH, segment
from document_import import DocumentImport, ImportFailure


def validate_folder(key,drive,folder,item):
    """Recheck the original, empty, job-specific folder just before writing its manifest."""
    root=urlsplit(drive["webUrl"])
    location=urlsplit(folder["webUrl"])
    name="spmove-"+str(UUID(key))
    children=(item.get("folder") or {}).get("childCount")
    if (item.get("id")!=folder["id"] or item.get("name")!=name
            or item.get("webUrl")!=folder["webUrl"] or item.get("remoteItem") is not None
            or (item.get("parentReference") or {}).get("driveId")!=drive["id"]
            or type(children) is not int or children!=0
            or root.scheme!="https" or location.scheme!="https" or location.netloc!=root.netloc
            or location.query or location.fragment
            or unquote(location.path)!=unquote(root.path).rstrip("/")+"/"+name):
        raise ImportFailure("StagedIdentityMismatch")


def release_empty(job, drive, folder_id, *, single=False):
    """Remove only an empty staging folder, conditional on its observed ETag."""
    base = GRAPH + "/drives/" + segment(drive)
    folder_url = base + "/items/" + segment(folder_id)
    try:
        if single:
            name = "spmove-" + str(UUID(job.job))
            if drive != job.state["destdrive"] or folder_id == job.state["destfolder"]:
                return "StagedIdentityMismatch"
            folder = job.request("staging-folder-etag", base + "/root:/" + name
                                 + "?$select=id,name,folder,eTag,parentReference,remoteItem,deleted,package")
            if (folder.get("id") != folder_id or folder.get("name") != name
                    or (folder.get("parentReference") or {}).get("driveId") != drive
                    or (folder.get("folder") or {}).get("childCount") != 0
                    or any(key in folder for key in ("remoteItem","deleted","package"))):
                return "StagedIdentityMismatch"
        else:
            folder = job.request("staging-folder-etag", folder_url + "?$select=eTag")
        if not folder.get("eTag"):
            return "FolderETagUnavailable"
        children = job.request("staging-folder-contents", folder_url + "/children?$top=1")
        if children.get("value") != [] or children.get("@odata.nextLink"):
            return "StagingFolderNotEmpty"
        job.request("remove-empty-staging-folder", folder_url, method="DELETE", etag=folder["eTag"])
    except ImportFailure as error:
        return error.code
    except (OSError, ValueError, TypeError, AttributeError):
        return "StagingFolderUnavailable"
    return None


def waiting_for_numbers(job,active):
    """Do not introduce a new list item while a dense range is still being filled."""
    last=0
    for data in active:
        work=data["local"]["package"]
        state=work["import"]
        if (data["step"]=="import" or state.get("phase")!="submitted" or not state.get("importid")
                or not work.get("firstNumber") or not work.get("ids")):
            return True
        last=max(last,work["firstNumber"]+len(work["ids"])-1)
    if not last:
        return False
    # A stale lower bound can only defer work. Reuse it inside this lease.
    if "observed_list_id" not in vars(job):
        drive=segment(job.state["destdrive"])
        listing=job.request("library-list",GRAPH+"/drives/"+drive+"/list?$select=id")
        url=job.site+"/_api/web/lists(guid'"+str(UUID(listing["id"]))+"')/items?$select=Id&$orderby=Id%20desc&$top=1"
        rows=job.request("destination-item-number",url)["value"]
        job.observed_list_id=max((int(r["Id"]) for r in rows),default=0)
    return job.observed_list_id<last


def active_ranges(pending):
    return [d for d in pending if d.get("protectNumbers") and d["step"] in ("import","status")]


def resume_parents(job,pending):
    """A download can need a folder when there is no prepared upload to run admission."""
    if (not vars(job).get("defer_folders") or job.state.get("sync")!="current"
            or job.state.get("limited") or vars(job).get("destination_paused")
            or vars(job).get("download_paused")):
        return False
    active=active_ranges(pending)
    if not active or waiting_for_numbers(job,active) or vars(job).get("destination_paused"):
        return False
    job.defer_folders=False
    return True


def next_parent(progress):
    """If every future download needs a new folder, select one direct child only."""
    active={k for group in progress["pipeline"] for k in group["ids"]}
    folders=progress["folders"]
    missing={}
    for row in progress["batch"]["documents"]:
        if (row["id"] in active or row["id"] in progress["outcomes"]
                or row.get("serial") or row.get("omission")):
            continue
        path=row["path"].rpartition("/")[0]
        if path in folders:
            if not folders[path].get("blocked"):
                return None
            continue
        parent=folders.get(path.rpartition("/")[0])
        if path and parent and parent.get("id") and not parent.get("blocked"):
            missing[path]=missing.get(path,0)+1
    return max(missing,key=missing.get,default=None)


def waiting_child(progress,rows,choices):
    """Resolve just the first missing folder on a known, unambiguous source path."""
    from collections import Counter
    sources=progress["batch"].get("folders",[])
    known=progress["folders"]
    paths=Counter(r["path"].casefold() for r in sources)
    paths.update(r["path"].casefold() for r in rows)
    existing={path.casefold() for path in known}
    by_name={r["path"]:r["id"] for r in sources if r.get("id") and r.get("etag")}
    for _,name,parent_id in sorted(choices,key=lambda item:item[0],reverse=True):
        path=name.rpartition("/")[0]
        if paths[name.casefold()]!=1 or by_name.get(path)!=parent_id:
            continue
        while path and path not in known:
            if path not in by_name or path.casefold() in existing or paths[path.casefold()]!=1:
                break
            ancestor=path.rpartition("/")[0]
            if ancestor in known:
                parent=known[ancestor]
                if parent.get("id") and not parent.get("blocked") and parent.get("nameverified",True):
                    return path
                break
            path=ancestor
    return None


def large_parent(progress,ordinary,*,waiting=False):
    """Find one direct child for an idle reader, excluding ambiguous and closed work."""
    from collections import Counter
    from staging_names import notebook
    from download_ahead import MIN_BYTES
    from source_ranges import MIN_SIZE
    rows=progress["batch"]["documents"]
    cursor=progress["sync"]
    latest=cursor.get("page",-1)-(2 if waiting else 0)
    active={key for group in progress["pipeline"] for key in group["ids"]}
    folders=progress["folders"]
    candidates=[]
    waiting_paths=[]
    minimum=MIN_SIZE if waiting else MIN_BYTES
    for row in rows:
        versions=row.get("versions",[])
        if (len(versions)!=1 or type(versions[0].get("bytes")) is not int
                or versions[0]["bytes"]<minimum):
            continue
        path=row["path"].rpartition("/")[0]
        if (row["id"] in active or (path==ordinary and row["id"] not in progress["outcomes"])):
            return None
        parent=folders.get(path.rpartition("/")[0])
        page,_,key=row.get("workid","").partition("/")
        if (row["id"] not in progress["outcomes"] and row["id"] not in cursor.get("closedIds",{})
                and key==row["id"] and page.isascii() and page.isdigit() and len(page)<=10
                and int(page)<=latest
                and not row.get("pendingLength") and not row.get("serial") and not row.get("omission")
                and row.get("etag") and row.get("deltaparent") and not notebook(row["path"])
                and path and path not in folders):
            size=versions[0]["bytes"]
            if size>=MIN_BYTES and parent and parent.get("id") and not parent.get("blocked"):
                candidates.append((size,row["path"]))
            elif waiting:
                waiting_paths.append((size,row["path"],row["deltaparent"]))
    if candidates:
        counts=Counter(r["path"].casefold() for r in rows)
        for _,name in sorted(candidates,reverse=True):
            if counts[name.casefold()]==1:
                return name.rpartition("/")[0]
    if waiting_paths:
        return waiting_child(progress,rows,waiting_paths)
    return None


def dense_current(data):
    """Keep the original current-only assignment intact through both admissions."""
    local=data.get("local",{})
    work=local.get("package",{})
    state=work.get("import",{})
    return (state.get("sync")=="current" and state.get("trustImport") is True
            and state.get("versionmode")=="current" and not work.get("historyStaging")
            and not work.get("pausedReads") and not work.get("deferred")
            and 64<=len(work.get("ids",[]))<=249 and len(work["ids"])==len(local.get("outcomes",{}))
            and all(not v.get("outcome") and not v.get("publishing") and not v.get("previous")
                    and v["import"].get("phase")=="preparing" and v["import"].get("trustImport") is True
                    for v in local["outcomes"].values()))


def staged_peer(data,*,ready=False):
    """Only an already assigned group with private payloads can use a spare folder."""
    stages=("prepared",) if ready else ("package","download")
    if (data["step"] not in stages or data.get("stagingOpened")
            or data.get("attempts") or data.get("error") or data.get("limited") or not dense_current(data)):
        return False
    if ready and (not data.get("protectNumbers") or not data.get("preparedAt")):
        return False
    work=data["local"]["package"]
    state=work["import"]
    if (state.get("phase")!="preparing" or state.get("importid") or state.get("error")
            or state.get("partial") or work.get("firstNumber")
            or work.get("folderReady") or data.get("reservedFor") or data.get("reservedPeer")):
        return False
    if data["step"]=="download":
        saved=work.get("downloaded",{})
        if not saved or any(k not in work["ids"] or v!="staged" for k,v in saved.items()):
            return False
    return True


def ordinary_mail(data):
    from import_clock import mail_group
    work=data["local"]["package"]
    return (not any(work.get(k) for k in ("orderTrial","preferredOrder","highestFirst","spacedOrder"))
            and mail_group(data["local"]))


def allows_waiting_parent(data):
    """Only acknowledged, protected imports can coexist with an extra folder."""
    if data["step"]=="status":
        if not data.get("protectNumbers") or not data.get("stagingOpened"):
            return False
    elif data["step"] not in ("download","package","prepared","verify","readback"):
        return False
    state=data.get("local",{}).get("package",{}).get("import",{})
    return (not any(data.get(k) for k in ("limited","error","pollFault","attempts","reservedFor","reservedPeer"))
            and not data.get("serviceClock",{}).get("ambiguous")
            and not state.get("partial") and state.get("phase") not in ("dispatching","indeterminate"))


def mail_review(job,pending,limit,verify_limit,now,previous):
    """Suggest one coordinator wake-up for a partially filled mail range, never an admission."""
    observed=vars(job).get("observed_list_id")
    limits=vars(job).get("transfer_limits",{})
    if (type(observed) is not int or not vars(job).get("defer_folders")
            or job.state.get("sync")!="current" or job.state.get("limited")
            or limits.get("trustImport") is not True or vars(job).get("destination_paused")
            or vars(job).get("download_paused") or type(previous) not in (int,float)
            or sum(d["step"]=="readback" for d in pending)>=verify_limit
            or not all(allows_waiting_parent(d) for d in pending)):
        return
    active=[d for d in pending if d["step"]=="status"]
    if (not 1<=len(active)<=3 or len(active)>=min(limit,limits.get("upload",0))
            or not any(d["step"]=="prepared" and d.get("local",{}).get("package")
                       and ordinary_mail(d) and staged_peer(d,ready=True)
                       and not d["local"]["package"].get("parentPending") for d in pending)):
        return
    latest=0
    due=[]
    partial=False
    for data in active:
        work=data.get("local",{}).get("package",{})
        state=work.get("import",{})
        first=work.get("firstNumber")
        accepted=data.get("submittedAt")
        if (type(first) is not int or first<=0 or type(accepted) not in (int,float)
                or not 0<accepted<=now or data.get("polls") or data.get("serviceClock")
                or data.get("overlapProbe") or data.get("rangeReview") or not ordinary_mail(data)
                or state.get("phase")!="submitted" or not state.get("importid")
                or not work.get("folderReady") or data.get("firstStatusDelay") not in (74,82,95)
                or type(data.get("due")) not in (int,float)):
            return
        latest=max(latest,accepted)
        due.append(data["due"])
        partial |= first<=observed<first+len(work["ids"])-1
    # Only use a list observation already made in this lease. The next
    # delivery must read it again, including all newer reservations.
    if partial and latest>previous and 20<=now-latest<=65 and min(due)>=latest+74:
        return latest


class Admission:
    """One leased coordinator pass. All new folder writes precede queue notifications."""

    def __init__(self,job,pending,*,backlog=None):
        self.job=job
        self.active=active_ranges(pending)
        self.single=sum(d["step"] in ("import","status") for d in pending)==1
        self.empty=not any(d["step"] in ("import","status","uncertain") for d in pending)
        self.pair_ready=(self.empty and len(pending)<=12
                         and all(d["step"] in ("prepared","verify","readback")
                                 and not d.get("limited") and not d.get("error")
                                 and not d.get("reservedFor") for d in pending))
        # A continuous stream of small files can keep one reader busy for
        # hours. A second reader may need an older file's direct parent.
        self.backlog=None
        if (backlog is not None and len(pending)<=12 and sum(d["step"]=="download" for d in pending)<2
                and all(allows_waiting_parent(d) for d in pending)):
            self.backlog=backlog
        self.batch=any(d.get("protectNumbers") and d["step"]=="prepared" for d in pending)
        self.older=any(d["step"]=="import" and not d.get("stagingOpened") for d in pending)
        self.checked=False
        self.blocked=None
        job.defer_folders=bool(self.active)

    def allow(self):
        if self.blocked is None:
            self.blocked=bool((self.batch and self.older) or
                              (self.active and waiting_for_numbers(self.job,self.active)))
            if not self.blocked:
                self.job.defer_folders=False
        return not self.blocked

    def owner(self,data):
        from pipeline_worker import bound
        job=self.job
        work=data["local"]["package"]
        state=work["import"]
        if (job.state.get("sync")!="current"
                or not job.state.get("destdrive") or not job.state.get("destsite")
                or job.state["destdrive"]==job.state.get("sourcedrive")
                or job.state["destsite"]==job.state.get("sourcesite")
                or work.get("historyStaging") or state.get("phase")!="preparing"
                or state.get("job")!=data["key"] or state.get("importid")
                or any(state.get(field)!=job.state.get(field) for field in ("site","destdrive","destsite","submitter"))
                or not bound(job,data,data["key"])):
            raise ImportFailure("PackageIdentityMismatch")
        owner=DocumentImport(state,job.blobs,job.credential)
        owner.guard=job.guard
        return owner

    def numbered_predecessor(self,leader,pending):
        """A normal admission already checked the live upper bound in this lease."""
        if (not self.single or len(self.active)!=1 or not ordinary_mail(leader)
                or not all(allows_waiting_parent(d) for d in pending)):
            return False
        prior=self.active[0]
        work=prior["local"]["package"]
        state=work["import"]
        first=work.get("firstNumber")
        observed=vars(self.job).get("observed_list_id")
        from pipeline_worker import bound
        # The original admission position can exceed one. The live window
        # above must still have only this single outstanding acknowledgement.
        return (prior["step"]=="status" and type(prior.get("admitted")) is int
                and 1<=prior["admitted"]<=self.job.transfer_limits.get("upload",0)
                and work.get("folderReady") is True
                and not prior.get("polls") and not prior.get("serviceClock")
                and prior.get("submittedAt") and state.get("phase")=="submitted" and state.get("importid")
                and type(first) is int and first>0 and type(observed) is int
                and first+len(work["ids"])-1<=observed and ordinary_mail(prior)
                and not set(work["ids"]).intersection(leader["local"]["outcomes"])
                and bound(self.job,prior,prior["key"]))

    def reserve_peer(self,leader,pending,guard,*,ready=False):
        """Create one peer's normal folder before any new uploads are notified."""
        import pipeline_store as store
        job=self.job
        if (not self.checked or self.blocked is not False or self.older
                or not leader.get("protectNumbers") or not leader.get("stagingOpened") or not dense_current(leader)
                or leader.get("limited") or leader.get("attempts") or leader.get("reservedFor")
                or vars(job).get("transfer_limits",{}).get("trustImport") is not True
                or vars(job).get("destination_paused") or job.state.get("limited")
                or (ready and vars(job).get("download_paused"))
                or (not ready and sum(d["step"]=="prepared" for d in pending)!=1)
                or any(d.get("reservedFor") for d in pending)
                or (not ready and self.active)
                or (ready and not self.empty and not self.numbered_predecessor(leader,pending))):
            return
        for peer in sorted(pending,key=lambda d:d["step"]!="package"):
            if not staged_peer(peer,ready=ready) or peer["key"]==leader["key"]:
                continue
            if self.active and not ordinary_mail(peer):
                continue
            blob=store.record(job.blobs,job.job,peer["key"])
            with store.locked(blob) as lock:
                if not lock:
                    continue
                protect,save=lock
                current=store.read(blob)
                if current["key"]!=peer["key"]:
                    raise ImportFailure("PackageIdentityMismatch")
                if current["step"]!=peer["step"] or not staged_peer(current,ready=ready):
                    continue
                work=current["local"]["package"]
                if self.active and (not ordinary_mail(current) or
                        set(work["ids"]).intersection(self.active[0]["local"]["outcomes"])):
                    continue
                if (work["ids"]!=peer["local"]["package"]["ids"]
                        or set(work["ids"]).intersection(leader["local"]["outcomes"])):
                    raise ImportFailure("PackageIdentityMismatch")
                owner=self.owner(current)
                guard()
                protect()
                job.guard()
                folder=owner.staging_folder(job.state["destdrive"])
                # The destination list may lag the new Graph folder. Establish
                # the lower bound in the normal CAS before *either* upload.
                drive=segment(job.state["destdrive"])
                url=GRAPH+"/drives/"+drive+"/items/"+segment(folder["id"])
                item=owner.request("resolve-staging-folder",url+"?$select=id,sharepointIds")
                value=(item.get("sharepointIds") or {}).get("listItemId")
                if (not folder["id"] or item.get("id")!=folder["id"] or not str(value).isascii()
                        or not str(value).isdigit() or len(str(value))>10 or not 0<int(value)<2147483647):
                    raise ImportFailure("StagedIdentityMismatch")
                guard()
                protect()
                job.guard()
                store.reserve(job,int(value)+1,0)
                if self.active and int(value)<=job.observed_list_id:
                    # A previously opened folder may have survived a lost
                    # checkpoint. Leave it to ordinary admission after the hold.
                    return
                work["folderReady"]=True
                current.update(stagingOpened=True,reservedFor=leader["key"],reservedFolder=folder["id"],
                               reservedNumber=int(value))
                save(current)
                peer.update(current)
                leader["reservedPeer"]=peer["key"]
                if self.active:
                    leader["precedingRangeReady"]=True
                return

    def can_use_reserved(self,data):
        """Only the paired, numbered acknowledgement may still hold this folder."""
        if (not self.single or len(self.active)!=1 or data["step"]!="prepared"
                or vars(self.job).get("transfer_limits",{}).get("trustImport") is not True
                or not data.get("protectNumbers") or not data.get("stagingOpened")
                or not data.get("reservedFolder") or data.get("limited") or data.get("error") or data.get("attempts")
                or type(data.get("reservedNumber")) is not int or not dense_current(data)):
            return False
        first=self.active[0]
        work=first["local"]["package"]
        state=work["import"]
        clock=first.get("serviceClock",{})
        peer=data["local"]["package"]
        if clock.get("issue"):
            # A single generic notice is common even on successful imports.
            # Require both partial observations and the full long-wait gate.
            from pipeline_buffer import long_wait_only
            from time import time
            report=first.get("serviceReport",{})
            if (not clock.get("JobStart") or clock.get("notices")!={"warning+none":1}
                    or report.get("retries") or report.get("sqlWaitMs")
                    or not long_wait_only(self.job,[first,data],time())):
                return False
        return (first["step"]=="status" and first.get("reservedPeer")==data["key"] and dense_current(first)
                and data.get("reservedFor")==first["key"] and first["key"]!=data["key"]
                and first.get("stagingOpened") and not first.get("error") and not first.get("limited")
                and not first.get("pollFault") and not first.get("attempts")
                and not any(clock.get(k) for k in ("JobEnd","ambiguous"))
                and not state.get("error") and not state.get("partial")
                and state.get("phase")=="submitted" and bool(state.get("importid"))
                and type(work.get("firstNumber")) is int and 0<data["reservedNumber"]<work["firstNumber"]
                and peer.get("folderReady") is True and not peer.get("firstNumber"))

    def open(self,data,guard,progress=None):
        if data["step"]!="prepared":
            raise ImportFailure("PackageIdentityMismatch")
        if not self.batch and not data.get("reservedFor"):
            return True
        if self.blocked and not self.can_use_reserved(data):
            return False
        job=self.job
        work=data["local"]["package"]
        owner=self.owner(data)
        if not self.checked:
            job.destination_drive()
            if not job.settings()["EnableVersioning"]:
                raise ImportFailure("VersioningDisabled")
            # Prepare the ordinary parent before any new number range exists.
            if ((progress is not None or self.backlog is not None)
                    and self.blocked is False and not vars(job).get("defer_folders")
                    and not vars(job).get("destination_paused") and not vars(job).get("download_paused")):
                from library_sync import ensure_folder
                path=next_parent(progress) if progress is not None else None
                limits=vars(job).get("transfer_limits",{})
                current=progress if progress is not None else self.backlog
                media=(data.get("protectNumbers") and dense_current(data)
                       and limits.get("trustImport") is True and limits.get("download",1)>=2
                       and current["sync"].get("mode")=="current" and current["sync"].get("largesuccess",0)>=2)
                if path:
                    spare=large_parent(progress,path) if media and self.pair_ready else None
                    guard()
                    job.guard()
                    started=monotonic()
                    ensure_folder(job,progress,path)
                    if (spare and monotonic()-started<=1 and progress["folders"].get(path,{}).get("id")
                            and not vars(job).get("destination_paused") and not vars(job).get("download_paused")):
                        guard()
                        job.guard()
                        ensure_folder(job,progress,spare)
                        if progress["folders"].get(spare,{}).get("id"):
                            data["largeParentReady"]=True
                elif media and self.backlog is not None:
                    # Admission.allow() has checked all protected ranges. Bind
                    # only a folder here. The next refill must plan the file.
                    aged=large_parent(self.backlog,None,waiting=True)
                    if aged:
                        guard()
                        job.guard()
                        ensure_folder(job,self.backlog,aged)
                        if self.backlog["folders"].get(aged,{}).get("id"):
                            data["waitingParentReady"]=True
            if vars(job).get("destination_paused"):
                return False
            self.checked=True
        guard()
        job.guard()
        if data.get("reservedFor"):
            folder=owner.staging_folder(job.state["destdrive"],create=False)
            if not folder.get("id") or folder["id"]!=data.get("reservedFolder"):
                raise ImportFailure("StagedIdentityMismatch")
        else:
            owner.staging_folder(job.state["destdrive"])
        work["folderReady"]=True
        data["stagingOpened"]=True
        if data.get("protectNumbers"):
            job.defer_folders=True
        return True
