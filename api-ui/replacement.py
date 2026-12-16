"""Conditional replacement of a verified SPMove copy in its original library."""
import json
from azure.core.exceptions import ResourceNotFoundError

from source_inventory import GRAPH, segment
from document_import import ImportFailure


def single_label(job, row, existing, proof):
    """Earlier current-only baselines did not save the verified destination label."""
    if proof.get("destinationlabel"):
        return proof["destinationlabel"]
    versions = job.request("check-single-version", item_url(job, existing) + "/versions")
    values = versions.get("value", [])
    if len(values) != 1 or versions.get("@odata.nextLink"):
        return None
    after = job.optional_item(row["path"])
    if not after or after.get("id") != existing["id"] or after.get("eTag") != existing["eTag"]:
        return None
    return values[0].get("id")


def live_baseline(job,reader,row,child,existing,proof,probe):
    """Only an unchanged 1.0 skip candidate may combine two live metadata reads."""
    path=row["path"]
    eligible=(probe and job.state.get("sync")=="history" and job.state["versionmode"]=="history"
              and reader.state["versionmode"]=="current" and child.state["trustImport"]
              and proof.get("trustImport") is True and proof.get("sourceetag")==row["etag"]
              and proof.get("destinationlabel")=="1.0" and len(row["versions"])==1
              and row["versions"][0].get("label")=="1.0" and existing.get("cTag")
              and "~" not in path.rsplit("/",1)[-1])
    if eligible:
        from import_metadata import combined_metadata,compare_expansion
        wanted=existing["sharepointIds"]["listItemUniqueId"]
        combined=combined_metadata(job,path,child,existing,wanted,probe)
        if combined is not None:
            return combined
    match=reader.revalidate(child,existing)
    if eligible and match and vars(child).get("verified_metadata"):
        return match,compare_expansion(job,path,child,existing,wanted,probe)
    return match,job.optional_item(path)


def matching_proofs(job,row,existing,skip_probe):
    """Read each scope at most once. Only a read-only singleton check can prefer current."""
    from import_metadata import expansion_ready
    mode = job.state["versionmode"]
    direct = bool(job.state.get("sync"))

    def read(scope):
        try:
            blob = job.baseline_blob(row) if scope == mode else job.baseline_blob(row, scope)
            proof = json.loads(blob.download_blob().readall())
        except ResourceNotFoundError:
            return
        if (existing.get("id") and existing.get("eTag") and proof.get("sourceetag")
                and proof.get("destinationid") == existing["id"]
                and proof.get("destinationetag") == existing["eTag"]):
            return proof

    prefer=(skip_probe and mode=="history" and job.state.get("sync")=="history"
            and vars(job).get("transfer_limits",{}).get("trustImport") is True
            and len(row["versions"])==1 and row["versions"][0].get("label")=="1.0"
            and existing.get("cTag") and "~" not in row["path"].rsplit("/",1)[-1]
            and expansion_ready(skip_probe))
    current=read("current") if prefer else None
    if (current and current.get("sourceetag")==row["etag"] and current.get("metadataChild")
            and current.get("trustImport") is True and current.get("destinationlabel")=="1.0"):
        yield "current",current
        return
    for scope in ([mode, "history" if mode == "current" else "current"] if direct else [mode]):
        proof=current if prefer and scope=="current" else read(scope)
        if proof:
            yield scope,proof


def classify(job, row, existing, outcome, *, skip_probe=None):
    """Only direct synchronization can replace a baseline. No matches by name alone."""
    if job.state.get("copyflow"):
        outcome.update(outcome="conflicted", reason="ExistingDestinationUnverified")
        return
    mode = job.state["versionmode"]
    direct = bool(job.state.get("sync"))
    for scope,proof in matching_proofs(job,row,existing,skip_probe):
        if "metadataChild" in proof:
            # A sampled run never supplies unconditional replacement evidence.
            # Compare the live target to its original source digest first.
            from copy import copy
            from uuid import UUID, uuid5
            from document_import import DocumentImport
            # The manifest assigned this GUID to exactly one child and leaf.
            # Refuse a damaged reference before comparing any other inventory.
            try:
                child_id=UUID(str(proof["metadataChild"]))
                actual=UUID(str((existing.get("sharepointIds") or {}).get("listItemUniqueId")))
            except ValueError:
                outcome.update(outcome="conflicted",reason="ExistingDestinationUnverified")
                return
            if actual!=uuid5(child_id,row["path"].rsplit("/",1)[-1]):
                outcome.update(outcome="conflicted",reason="ExistingDestinationUnverified")
                return
            if proof.get("trustImport") and not vars(job).get("transfer_limits",{}).get("trustImport"):
                outcome.update(outcome="conflicted",reason="ExistingDestinationUnverified")
                return
            reader=copy(job)
            reader.state=dict(job.state,versionmode=scope)
            child=DocumentImport(dict(reader.state,job=str(child_id)),job.blobs,job.credential)
            child.guard=getattr(job,"guard",None)
            child.state["trustImport"]=vars(job).get("transfer_limits",{}).get("trustImport") is True
            try:
                match,after=live_baseline(job,reader,row,child,existing,proof,skip_probe)
            except ResourceNotFoundError:
                match,after=False,None
            label=getattr(child,"verified_label",None)
            if (not match or (scope=="current" and not label) or (proof.get("destinationlabel") and proof["destinationlabel"]!=label)
                    or not after or after.get("id")!=existing["id"] or after.get("eTag")!=existing["eTag"]
                    or (after.get("sharepointIds") or {}).get("listItemUniqueId")!=existing["sharepointIds"]["listItemUniqueId"]):
                outcome.update(outcome="conflicted",reason="ExistingDestinationUnverified")
                return
            proof["destinationlabel"]=label
        same = proof["sourceetag"] == row["etag"]
        if same and (scope == mode or scope == "history"):
            outcome.update(outcome="skipped", reason="")
            return
        if same and mode == "history" and scope == "current" and len(row["versions"]) == 1:
            label = single_label(job,row,existing,proof)
            if not label:
                outcome.update(outcome="conflicted",reason="ExistingDestinationUnverified")
                return
            if label == row["versions"][0]["label"]:
                outcome.update(outcome="skipped",reason="")
                return
        if direct and not (scope == "history" and mode == "current"):
            if skip_probe is None:
                outcome["previous"] = {"id":existing["id"], "etag":existing["eTag"]}
            return
    outcome.update(outcome="conflicted", reason="ExistingDestinationUnverified")


def item_url(job, previous):
    return GRAPH + "/drives/" + segment(job.state["destdrive"]) + "/items/" + segment(previous["id"])


def park(job, progress, row, existing, intent):
    """Record intent first. Only the exact returned backup ETag permits disposal."""
    outcome = progress["outcomes"][row["id"]]
    previous = outcome["previous"]
    if previous.get("parked"):
        return
    if existing is None and previous.get("moving"):
        # Lost acknowledgement. Do not infer the ETag from a possibly edited backup.
        raise ImportFailure("BackupMoveUncertain")
    if not existing or (existing["id"], existing.get("eTag")) != (previous["id"], previous["etag"]):
        raise ImportFailure("DestinationChangedBeforePublish")
    previous["moving"] = True
    job.checkpoint(progress)
    name = "previous-" + outcome["child"]
    extension = row["path"].split("/")[-1].rpartition(".")[2]
    if "." in row["path"].split("/")[-1]:
        name += "." + extension
    moved = job.request("park-verified-copy", item_url(job, previous) + "?@microsoft.graph.conflictBehavior=fail",
                        {"parentReference":{"id":intent["folderId"]}, "name":name},
                        method="PATCH", etag=previous["etag"])
    if (moved.get("id") != previous["id"] or not moved.get("eTag") or moved.get("name") != name
            or moved.get("parentReference", {}).get("id") != intent["folderId"]):
        raise ImportFailure("BackupMoveUncertain")
    previous["parked"] = moved["eTag"]
    job.checkpoint(progress)


def restore(job, progress, row):
    previous = progress["outcomes"][row["id"]]["previous"]
    if not previous.get("parked") or job.optional_item(row["path"]) is not None:
        return
    parent, _, name = row["path"].rpartition("/")
    from destination_location import verify_parent
    verify_parent(job, parent, progress["folders"][parent]["id"])
    job.request("restore-verified-copy", item_url(job, previous) + "?@microsoft.graph.conflictBehavior=fail",
                {"parentReference":{"id":progress["folders"][parent]["id"]}, "name":name},
                method="PATCH", etag=previous["parked"])
    previous["restored"] = True
    job.checkpoint(progress)


def finish(job, progress, row, existing):
    outcome = progress["outcomes"][row["id"]]
    previous = outcome["previous"]
    if not previous.get("parked") or previous["id"] == existing["id"]:
        raise ImportFailure("BackupMoveUncertain")
    try:
        job.request("recycle-verified-backup", item_url(job, previous), method="DELETE", etag=previous["parked"])
    except ImportFailure as error:
        if error.code != "HTTP404":
            raise
    outcome["outcome"] = "updated"
