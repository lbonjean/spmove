"""Read a closed package's migration events once. Retain only bounded categories."""
import json
import re
from urllib.error import URLError
from uuid import UUID, uuid5

from azure.core.exceptions import AzureError
import pipeline_store as store
from trial_import import Trial, TrialError
from source_inventory import GRAPH, segment


TERMS = ("throttl", "timeout", "timed out", "duplicate", "already exists", "conflict", "locked",
         "checked out", "permission", "access denied", "virus", "malware", "invalid", "corrupt",
         "checksum", "hash", "decrypt", "size", "not found", "missing", "user", "author", "field",
         "mapping", "metadata", "version", "list item", "unique", "url", "path", "length", "quota",
         "blob", "storage", "internal", "unexpected", "retry", "temporary", "unavailable", "failed to download")


def notice(clock,job_id,issues,ended):
    """Keep only bounded categories from the already fetched service events."""
    clock["issue"]=True
    counts=clock.setdefault("notices",{})
    if not ended:
        clock["earlyIssue"]=True
    for event in issues:
        if str(event.get("JobId","")).lower()!=job_id:
            label="unbound"
        elif event.get("Event")!="JobWarning":
            label="error"
        else:
            code=str(event.get("ErrorCode",event.get("WarningCode","")))
            code=code if re.fullmatch(r"-?[0-9]{1,10}",code) else "none"
            message=str(event.get("Message") or event.get("ErrorMessage") or "")[:1024].lower()
            message=re.sub(r"https?://\S+|\S+@\S+"," ",message)
            flags=[term.replace(" ","-") for term in TERMS+("schema","event receiver",
                   "content type","listitem","principal","lookup","destination","file","folder","parser",
                   "custom","ignored","default","not supported","skipped","manifest","timezone")
                   if term in message][:5]
            label="+".join(["warning",code,*flags])
        if label not in counts and len(counts)>=4:
            label="other"
        counts[label]=min(9999,counts.get(label,0)+1)


def events(job, state):
    job_id = str(UUID(state["importid"]))
    cursor = 0
    flags = set()
    for _ in range(5):
        result = job.request("closed-import-events", job.site +
                             f"/_api/site/GetMigrationJobProgress(jobId='{job_id}',nextToken={cursor})")
        payload = result.get("GetMigrationJobProgress", result)
        logs = payload["Logs"]
        if isinstance(logs, dict):
            logs = logs["results"]
        ended = False
        for raw in logs:
            event = json.loads(raw) if isinstance(raw, str) else raw
            if event.get("Event") == "JobEnd":
                ended = True
            if event.get("Event") not in ("JobError", "JobFatalError"):
                continue
            flags.add("error")
            code = str(event.get("ErrorCode", ""))
            if re.fullmatch(r"-?[0-9]{1,10}", code):
                flags.add("code" + code)
            message = str(event.get("Message") or event.get("ErrorMessage") or "").lower()
            message = re.sub(r"https?://\S+|\S+@\S+", " ", message)
            flags.update(word.replace(" ", "-") for word in TERMS if word in message)
        if ended or not logs or int(payload.get("NextToken") or 0) <= cursor:
            break
        cursor = int(payload["NextToken"])
    return "+".join(sorted(flags))[:160] or "no-error-event"


def missing_member(job, progress, local):
    """Match the staging folder against manifest UUIDs, excluding already published members."""
    work = local["package"]
    package = Trial(work["import"], job.blobs, job.credential)
    target = package.saved("target.json")
    folder = package.saved("folder.json")
    url = (GRAPH + "/drives/" + segment(job.state["destdrive"]) + "/items/" + segment(folder["id"])
           + "/children?$select=sharepointIds&$top=250")
    page = job.request("closed-members", url)
    if page.get("@odata.nextLink"):
        return dict(probe="paged")
    items = {UUID(i["sharepointIds"]["listItemUniqueId"]):int(i["sharepointIds"]["listItemId"])
             for i in page["value"]}
    missing = []
    matched = remapped = 0
    for pos, key in enumerate(work["ids"]):
        child = Trial(local["outcomes"][key]["import"], job.blobs, job.credential)
        name = child.state["file"]
        identity = uuid5(UUID(child.job), name)
        number = int(target["itemNumber"]) + pos
        if identity in items:
            matched += 1
            remapped += items[identity] != number
        elif progress["outcomes"].get(key, {}).get("outcome") != "created":
            missing.append((pos, number, name))
    details = dict(absent=len(missing), matched=matched, renumbered=remapped)
    if len(missing) != 1:
        return details
    pos, number, name = missing[0]
    details.update(position=pos+1, chars=len(name), pathchars=len(target["folderPath"])+1+len(name),
                   simple=bool(re.fullmatch(r"[a-zA-Z0-9._-]+", name)))
    url = (job.site + "/_api/web/lists(guid'" + str(UUID(target["listId"])) +
           "')/items?$select=Id,FileSystemObjectType&$filter=Id%20eq%20" + str(number))
    occupant = job.request("closed-number", url)["value"]
    details["number"] = ("free" if not occupant else
                         "folder" if int(occupant[0]["FileSystemObjectType"]) == 1 else "file")
    allocation = json.loads(store.shared(job,"numbers").download_blob().readall())
    folders = allocation.get("folders", [])
    if folders:
        details["stagingNumber"] = number in folders
        details["overlaps"] = sum(int(target["itemNumber"]) <= i < int(target["itemNumber"])+len(work["ids"])
                                  for i in folders)
    return details


def review(job, progress):
    """Only merged failures are eligible. Never resubmit or change publication evidence."""
    cursor = progress["sync"]
    for result in progress["outcomes"].values():
        if "ImportErrors" not in (result.get("reason"), result.get("priorreason")):
            continue
        key = result.get("import", {}).get("package")
        if not key or cursor.get("reviewedimports", {}).get(key, {}).get("checked"):
            continue
        summary = {"checked": True}
        try:
            data = store.read(store.record(job.blobs, job.job, key))
            work = data["local"]["package"]
            state = work["import"]
            if (data["step"] != "done" or data["parent"] != job.job or data["key"] != key
                    or state["job"] != key or state["site"] != job.state["site"]
                    or state["destdrive"] != job.state["destdrive"] or (state["phase"] != "failed" and not (state["phase"] == "verified" and state.get("partial")))
                    or state["error"] != "ImportErrors" or state["operation"] != "migration-service"):
                raise ValueError()
            summary["members"] = len(work["ids"])
            for name in ("errors", "files"):
                if re.fullmatch(r"[0-9]{1,9}", str(state.get(name, ""))):
                    summary[name] = int(state[name])
            summary["events"] = events(job, state)
            if summary.get("files") == summary["members"] - 1:
                summary.update(missing_member(job, progress, data["local"]))
        except TrialError as error:
            if error.code in ("HTTP429", "HTTP503"):
                raise
            summary["probe"] = "unavailable"
        except (ValueError, KeyError, TypeError, AttributeError, URLError, TimeoutError, AzureError):
            summary["probe"] = "unknown"
        cursor.setdefault("reviewedimports", {})[key] = summary
        cursor["lastimporterror"] = summary
        job.checkpoint(progress)
        return
