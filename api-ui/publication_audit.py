"""Read-only comparison of current files after an acknowledged staging rename."""
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid5

from azure.core.exceptions import AzureError
from source_inventory import SourceGraph,inventory
from staging_names import alias,eligible
from trial_import import Trial,TrialError
from version_comparison import compare_selected


def observe(job,row,result):
    state=result["import"]
    leaf=row["path"].split("/")[-1]
    ident=str(uuid5(UUID(job.job),row["workid"]))
    if (result.get("child")!=ident or state.get("job")!=ident or state.get("parent")!=job.job
            or state.get("sourceitem")!=row["id"] or state.get("sourceetag")!=row["etag"]
            or not eligible(leaf) or state.get("assurance")=="metadata"
            or any(state.get(k)!=job.state[k] for k in ("destdrive","destsite","sourcedrive","sourcesite"))):
        return "identity"
    child=Trial(state,job.blobs,job.credential)
    intent=child.saved("intent.json")
    guid=str(uuid5(UUID(ident),leaf))
    if intent["name"]!=alias(ident,leaf) or intent["target"]["fileId"]!=guid:
        return "ordinary"
    before=job.optional_item(row["path"])
    if (not before or before.get("id")!=state["contentproof"]["id"]
            or before.get("sharepointIds",{}).get("listItemUniqueId")!=guid
            or not before.get("eTag") or before.get("size")!=row["versions"][0]["bytes"]
            or before["size"]>4*1024*1024 or "file" not in before or before.get("remoteItem")):
        return "identity"
    graph=SourceGraph.__new__(SourceGraph)
    graph.side="destination"
    graph.http=job.http
    graph.pressure=getattr(job.guard,"pressure",None)
    graph.token=job.credential.get_token("https://graph.microsoft.com/.default").token
    observed=inventory(graph,state["destsite"],state["destdrive"],before["id"])["revisions"]
    after=job.optional_item(row["path"])
    if not after or (after["id"],after.get("eTag"))!=(before["id"],before["eTag"]):
        return "changed"
    source=child.saved("inventory.json")["revisions"]
    resolved=child.saved("resolutions.json")
    diff=compare_selected(source,observed,resolved,"current")["differences"]
    fields=sorted({d["field"] for d in diff})
    same=all(v["sha256"]==source[0]["sha256"] and v["bytes"]==source[0]["bytes"] for v in observed)
    return dict(count=len(observed),fields=fields,same=same,
                original=compare_selected(source,observed[-1:],resolved,"current")["verified"],
                current=compare_selected(source,observed[:1],resolved,"current")["verified"],
                unchangedtag=before.get("cTag")==state["contentproof"].get("ctag"))


def audit(job,progress):
    if job.state.get("sync")!="current":
        return
    for row in progress["batch"]["documents"]:
        result=progress["outcomes"].get(row["id"],{})
        if (result.get("reason")!="PublishedVerificationMismatch" or result.get("previous")
                or not result.get("moveobserved") or "postaudit" in result
                or result.get("import",{}).get("phase")!="verified"):
            continue
        try:
            observation=observe(job,row,result)
        except (TrialError,HTTPError) as error:
            if error.code in ("HTTP429","HTTP503",429,503):
                raise
            if isinstance(error,HTTPError):
                error.close()
            observation="unavailable"
        except (AzureError,ValueError,TypeError,KeyError,IndexError,URLError,TimeoutError):
            observation="unknown"
        result["postaudit"]=observation
        job.checkpoint(progress)
        return
