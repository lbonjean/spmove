"""Private per-package spot checks for acknowledged new current files only."""
from secrets import randbelow

import pipeline_store as store
from source_inventory import GRAPH, segment, revision_author, utc_instant
from document_import import ImportFailure


def stop(job):
    # A failed sample permanently disables weaker checks for this job.
    store.shared(job,"sample-failure").upload_blob(b"{}",overwrite=True)


def disabled(job):
    from azure.core.exceptions import ResourceNotFoundError
    try:
        store.shared(job,"sample-failure").download_blob()
    except ResourceNotFoundError:
        return False
    return True


def prepare(job, package, data, save):
    """Checkpoint random offsets before the first sample. Never redraw on retry."""
    from library_package import verify_member
    local=data["local"]
    work=local["package"]
    state=work["import"]
    if (job.state.get("sync")!="current" or state.get("versionmode")!="current"
            or state["phase"]!="imported" or state.get("partial") or not state.get("importid")
            or any(r.get("previous") for r in local["outcomes"].values())):
        return
    # Notebook sections and indices have exhibited content transformation.
    # Never use metadata-only validation for any of these components.
    notes={row["id"] for row in local["batch"]["documents"]
           if row["path"].casefold().endswith((".one",".onetoc2",".onetemp"))}
    if "sample" not in work:
        if any(o["import"]["phase"] in ("verified","failed","mismatch") for o in local["outcomes"].values()):
            return
        from transfer_limits import load
        if not load(job.blobs,job.job)[0].get("sampling") or disabled(job):
            return
        candidates=[index for index,key in enumerate(work["ids"]) if key not in notes]
        n=len(candidates)
        if not n:
            return
        work["sample"]=[candidates[start+randbelow(min(100,n-start))] for start in range(0,n,100)]
        save(data)
    for index in work["sample"]:
        result=local["outcomes"][work["ids"][index]]["import"]
        if result["phase"] not in ("verified","failed","mismatch"):
            check=verify_member(package.members[index])
            # An incomplete read supplies no digest. Retry this same offset once
            # on the verification queue before treating it as a failed check.
            if (check.get("phase")=="failed" and check.get("error")=="UnstableStagingRead"
                    and not result.get("sampleRetried")):
                result["sampleRetried"]=True
                save(data)
                return "retry"
            result.update(check)
            result["sampled"]=True
            save(data)
        if result["phase"]!="verified":
            stop(job)
            work["sampleFailure"]=True
            save(data)
            return
    if work.get("sampleFailure") or disabled(job):
        return
    for index,member in enumerate(package.members):
        if index not in work["sample"] and work["ids"][index] not in notes:
            member.metadata_only=True


def metadata(child, intent, item, source, resolved):
    """Verify metadata independently. No digest is inferred from Import JobEnd."""
    if (not item.get("cTag") or not item.get("eTag") or len(source["revisions"])!=1
            or child.state.get("versionmode")!="current"):
        return None
    expected=source["revisions"][0]
    if item.get("size")!=expected["bytes"]:
        return None
    url=GRAPH+"/drives/"+segment(intent["driveId"])+"/items/"+segment(item["id"])+"/versions?$top=2"
    try:
        page=child.request("sample-versions",url)
        if page.get("@odata.nextLink") or len(page["value"])!=1:
            return None
        version=page["value"][0]
        observed=dict(label=version["id"],bytes=version["size"],authorId=revision_author(version),
                      utc=utc_instant(version["lastModifiedDateTime"]))
        if (not observed["label"] or observed["bytes"]!=expected["bytes"]
                or observed["authorId"]!=resolved[expected["label"]]["destinationAuthorId"]
                or observed["utc"]!=expected["utc"]):
            return None
        return observed
    except ImportFailure as error:
        if error.code not in ("HTTP400","HTTP404"):
            raise
    except (ValueError,TypeError,KeyError):
        return None
