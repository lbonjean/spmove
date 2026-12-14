"""Close a bounded result window without draining unrelated current imports."""
from pipeline_buffer import MAX_SEALS


def transferable(progress):
    """Keep ambiguous selections and unfinished folder writes on the normal path."""
    cursor=progress["sync"]
    batch=progress.get("batch",{})
    if (cursor.get("mode")!="current" or "end" in cursor or not progress.get("pipeline")
            or "package" in progress or "adopted" in progress or "review" not in cursor
            or not batch.get("next") or "end" in batch or batch.get("aheadreason")
            or batch.get("removed") or batch.get("processed",0)!=len(batch["folders"])
            or len(batch["documents"])<6500):
        return False
    seals=batch.get("seals",0)
    if seals<MAX_SEALS and not (seals>=3 and (len(batch["folders"])>1200 or len(progress["warnings"])>4000)):
        return False
    outcomes=progress["outcomes"]
    if len(outcomes)<4000 or len(batch["documents"])-len(outcomes)>3500:
        return False
    assigned=[k for group in progress["pipeline"] for k in group["ids"]]
    ids={row["id"] for row in batch["documents"]}
    if (not assigned or len(set(assigned))!=len(assigned) or len(ids)!=len(batch["documents"])
            or not ids.issuperset(assigned) or not ids.issuperset(outcomes)
            or not outcomes.keys().isdisjoint(assigned)
            or any(row.get("serial") or "priorpage" in row or row.get("omission")
                   for row in batch["documents"])):
        return False
    for result in outcomes.values():
        status=result.get("outcome")
        child=result.get("import",{})
        if (status not in ("created","failed","conflicted","skipped") or result.get("previous")
                or result.get("retrying") or child.get("phase") in ("dispatching","submitted","indeterminate")):
            return False
        if status=="created" and (type(result.get("written")) is not int or result["written"]<0
                or ("evidence" not in result and (child.get("phase")!="verified" or child.get("cleaned")!="yes"))):
            return False
    return True


def roll_window(job,progress,close_results):
    """Use a fresh parent checkpoint. Never advance the delta cursor here."""
    if job.state.get("sync")!="current" or not transferable(progress):
        return
    batch=progress["batch"]
    cursor=progress["sync"]
    outcomes=progress["outcomes"]
    settled,remaining=[],[]
    keep={""}
    for row in batch["documents"]:
        if row["id"] in outcomes:
            settled.append(row)
            continue
        remaining.append(row)
        path=row["path"].rpartition("/")[0]
        while path not in keep:
            keep.add(path)
            path=path.rpartition("/")[0]
    # Keep the exact assignment and parent identities. A subsequent delta
    # observation of a settled folder must treat it as an existing folder.
    finished={row["path"] for row in batch["folders"]}
    folders={path:(dict(value,created=False) if path in finished else value)
             for path,value in progress["folders"].items() if path in keep}
    # Early reports advance the result page without consuming the delta
    # window. Carry its lower bound only while that same window survives.
    first=batch.get("firstPage",max(0,cursor["page"]-batch.get("seals",0)))
    job.guard()
    close_results(job,cursor,dict(batch,documents=settled),outcomes,progress["warnings"])
    cursor["rollingWindows"]=cursor.get("rollingWindows",0)+1
    progress.update(batch=dict(documents=remaining,folders=[],removed=[],next=batch["next"],
                               seeded=True,firstPage=first),
                    outcomes={},warnings={},folders=folders)
    progress.pop("refillblocked",None)
    job.checkpoint(progress)
