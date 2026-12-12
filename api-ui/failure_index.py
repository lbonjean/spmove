"""Private page references for selective review, without a second source scan."""
from azure.core.exceptions import ResourceNotFoundError


def notebook_delta(documents,outcomes):
    count = 0
    for row in documents:
        if not row.get("path","").casefold().endswith((".one",".onetoc2",".onetemp")):
            continue
        result = outcomes.get(row["id"],{})
        # Only failed notebook rows can be carried from a sealed page. An
        # unresolved retry stays counted until its replacement outcome is saved.
        pending = result.get("retrying") and not result.get("outcome")
        count += int(bool(pending) or result.get("outcome") == "failed")
        count -= int("priorpage" in row)
    return count


def record(index,documents,outcomes):
    if any(item.get("outcome") in ("failed","conflicted") for item in outcomes.values()):
        index["pages"].append(index["next"])
    index["notes"] += notebook_delta(documents,outcomes)
    index["next"] += 1


def catch_up(job, cursor):
    """Bound legacy reads. Never block the copy on missing diagnostic evidence."""
    index = cursor.setdefault("review",dict(next=0,pages=[],notes=0))
    if index.get("incomplete"):
        return
    for page in range(index["next"],min(cursor["page"],index["next"]+8)):
        try:
            saved = job.saved(f"sync/results/{page}.json")
            record(index,saved["documents"],saved["outcomes"])
        except (KeyError,ValueError,ResourceNotFoundError):
            index["incomplete"] = True
            return


def count(progress,failed):
    cursor = progress["sync"]
    index = cursor.get("review",{})
    if index.get("incomplete") or index.get("next") != cursor["page"]:
        return ""
    total = index["notes"] + notebook_delta(progress.get("batch",{}).get("documents",[]),progress["outcomes"])
    return str(total) if 0 <= total <= failed else ""
