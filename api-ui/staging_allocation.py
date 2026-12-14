"""Keep Graph staging-folder allocation outside dense migration number ranges."""
from urllib.parse import unquote, urlsplit
from uuid import UUID

from source_inventory import GRAPH, segment
from trial_import import Trial, TrialError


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
        raise TrialError("StagedIdentityMismatch")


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


class Admission:
    """One leased coordinator pass. All new folder writes precede queue notifications."""

    def __init__(self,job,pending):
        self.job=job
        self.active=[d for d in pending if d.get("protectNumbers") and d["step"] in ("import","status")]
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

    def open(self,data,guard):
        if not self.batch:
            return
        from pipeline_worker import bound
        job=self.job
        work=data["local"]["package"]
        state=work["import"]
        if (data["step"]!="prepared" or job.state.get("sync")!="current"
                or not job.state.get("destdrive") or not job.state.get("destsite")
                or job.state["destdrive"]==job.state.get("sourcedrive")
                or job.state["destsite"]==job.state.get("sourcesite")
                or work.get("historyStaging") or state.get("phase")!="preparing"
                or state.get("job")!=data["key"] or state.get("importid")
                or any(state.get(field)!=job.state.get(field) for field in ("site","destdrive","destsite","submitter"))
                or not bound(job,data,data["key"])):
            raise TrialError("PackageIdentityMismatch")
        if not self.checked:
            job.destination_drive()
            if not job.settings()["EnableVersioning"]:
                raise TrialError("VersioningDisabled")
            self.checked=True
        guard()
        job.guard()
        owner=Trial(state,job.blobs,job.credential)
        owner.guard=job.guard
        owner.staging_folder(job.state["destdrive"])
        work["folderReady"]=True
        data["stagingOpened"]=True
        if data.get("protectNumbers"):
            job.defer_folders=True
