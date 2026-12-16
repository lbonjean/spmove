"""Stage history upgrades together. Only the leased parent may swap an old copy."""
from copy import copy
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import unquote
from uuid import UUID, uuid5

from library_inventory import compatible
from library_package import volume
from pipeline_buffer import download_limit
from history_checks import skip_prefix, source_matches
from staging_names import notebook
import replacement
import job_gate
from document_import import ImportFailure


def plan(job,progress,rows,settings):
    """Select proven existing targets without sending their identities to a queue."""
    if (job.state.get("sync")!="history" or job.state.get("versionmode")!="history"
            or not getattr(job,"pipeline_enabled",False) or job.state.get("limited")
            or "pipeline" in progress or "package" in progress or not rows
            or not progress.get("inline")
            or any(r.get("previous") and not r.get("outcome") for r in progress["outcomes"].values())):
        return False
    from library_sync import ensure_folder
    groups=[]
    isolated=False
    names=set()
    used=set()
    total=count=0
    deadline=min(monotonic()+20,vars(job).get("read_deadline",float("inf")))
    trust=vars(job).get("transfer_limits",{}).get("trustImport") is True
    for position,row in enumerate(rows[:64]):
        job_gate.check(job)
        key=row["id"]
        path=row["path"]
        leaf=path.rsplit("/",1)[-1].casefold()
        size=volume(row)
        revisions=len(row["versions"])
        if monotonic()>=deadline:
            break
        if (key in progress["outcomes"] or row.get("serial") or not revisions or revisions>100
                or size>100_000_000 or path.casefold() in used or not compatible([row],settings,"history")):
            if not groups:
                return False
            continue
        new_group=(not groups or isolated or notebook(leaf) or leaf in names or count+revisions>100
                   or total+size>100_000_000 or len(groups[-1]["ids"])>=16)
        if new_group and len(groups)>=min(2,download_limit(job)):
            break
        parent=path.rpartition("/")[0]
        ensure_folder(job,progress,parent)
        folder=progress["folders"][parent]
        if not folder.get("id") or folder.get("blocked"):
            break
        outcome={}
        try:
            existing=job.optional_item(path)
            if existing:
                replacement.classify(job,row,existing,outcome)
            if outcome.get("outcome")=="skipped" and not row.get("deltaparent"):
                # The source snapshot may have aged during earlier imports.
                # Only a fresh check and the ordinary destination proof permit a skip.
                source=job.source()
                if source_matches(job,source,row):
                    progress["outcomes"][key]=outcome
                    if not groups and trust and skip_prefix(job,progress,rows[position+1:64],settings,source,deadline):
                        # The normal owner checkpoint saves these skips. Leave
                        # all further decisions to a fresh serial classification.
                        return False
                    continue
                break
        except HTTPError as error:
            if error.code not in (400,403,404):
                raise
            error.close()
            break
        except ImportFailure as error:
            if error.code not in ("HTTP400","HTTP403","HTTP404","DestinationParentMismatch"):
                raise
            break
        if not outcome.get("previous"):
            # Ordinary processing rechecks edits and missing items.
            if not groups:
                return False
            continue
        if new_group:
            child=str(uuid5(UUID(job.job),"package/"+row["workid"]))
            groups.append(dict(child=child,ids=[],upgrades={},trustImport=trust))
            isolated=notebook(leaf)
            names.clear()
            total=count=0
        groups[-1]["ids"].append(key)
        groups[-1]["upgrades"][key]=outcome["previous"]
        used.add(path.casefold())
        names.add(leaf)
        count+=revisions
        total+=size
    if not groups:
        return False
    progress["pipeline"]=groups
    job.checkpoint(progress)
    return True


def planner(job,group):
    # The operator's verification choice is frozen at classification.
    if "upgrades" not in group:
        return job
    owner=copy(job)
    owner.transfer_limits=dict(trustImport=group["trustImport"])
    return owner


def merge(job,progress,data):
    """Bind the staged evidence to the exact parent assignment before any move."""
    from pipeline_worker import bound
    local=data["local"]
    work=local["package"]
    state=work["import"]
    group=next((g for g in progress["pipeline"] if g["child"]==data["key"]),{})
    previous=group.get("upgrades",{})
    rows={r["id"]:r for r in progress["batch"]["documents"]}
    if (job.state.get("sync")!="history" or job.state.get("versionmode")!="history"
            or not previous or set(previous)!=set(work["ids"]) or group["ids"]!=work["ids"]
            or not bound(job,data,data["key"]) or not work.get("historyStaging")
            or state.get("phase")!="verified" or not state.get("importid") or state.get("partial")
            or state.get("job")!=group["child"] or state.get("parent")!=job.job
            or state.get("cleaned")!="yes"):
        raise ImportFailure("PackageIdentityMismatch")
    ready={}
    for row in local["batch"]["documents"]:
        key=row["id"]
        result=local["outcomes"][key]
        child=result["import"]
        proof=previous[key]
        if (rows.get(key)!=row or key in progress["outcomes"] or result.get("publishing")
                or result.get("outcome") or not proof.get("id") or not proof.get("etag")
                or set(proof)!={"id","etag"} or child.get("phase") not in ("verified","failed","mismatch")
                or (child.get("trustImport") is True)!=group["trustImport"]
                or unquote(child["file"])!=row["path"].rsplit("/",1)[-1]):
            raise ImportFailure("PackageIdentityMismatch")
        if child["phase"]=="verified":
            if not child.get("destinationetag"):
                raise ImportFailure("IncompletePackageReadback")
            ready[key]=dict(result,previous=dict(proof))
        else:
            ready[key]=dict(result,outcome="failed",reason=child.get("error") or child["phase"])
    progress["outcomes"].update(ready)
