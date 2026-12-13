"""Recycle only a proven superseded staging file after independent verification."""
from uuid import UUID, uuid5

from source_inventory import GRAPH, SourceGraph, inventory, segment
from trial_import import Trial, TrialError


def due(state):
    return (state.get("kind") == "library" and state.get("phase") == "completed"
            and state.get("audit") == "verified" and state.get("parserrestore") == "done"
            and state.get("parsertrial") and not state.get("retiredstage"))


def recycle(job):
    state = job.state
    key = state["parsertrial"]
    progress = job.progress()
    if progress["outcomes"][key].get("import",{}).get("trustImport"):
        return "review"
    old = progress["previous"][key]
    new = progress["outcomes"][key]
    child_id = str(uuid5(UUID(job.job), key))
    if (old["child"] != child_id or old["import"]["phase"] != "mismatch"
            or new["child"] == child_id or new["outcome"] != "created" or new["import"]["phase"] != "verified"):
        return "review"
    child = Trial(dict(state, job=child_id), job.blobs, job.credential)
    intent = child.saved("intent.json")
    base = GRAPH + "/drives/" + segment(state["destdrive"]) + "/items/"
    folder = job.optional_item("spmove-" + child_id)
    if not folder:
        return "absent"
    if (intent["driveId"] != state["destdrive"] or folder["id"] != intent["folderId"]
            or folder["sharepointIds"]["listItemUniqueId"] != intent["target"]["folderId"]):
        return "review"
    url = base + segment(folder["id"])
    children = job.request("check-retired-folder", url + "/children?$top=2&$select=id,name,eTag,sharepointIds,file")
    if len(children["value"]) > 1 or children.get("@odata.nextLink"):
        return "review"
    if children["value"]:
        item = children["value"][0]
        if ("file" not in item or item["name"] != intent["name"] or not item.get("eTag")
                or item["sharepointIds"]["listItemUniqueId"] != intent["target"]["fileId"]):
            return "review"
        graph = SourceGraph.__new__(SourceGraph)
        graph.http = job.http
        graph.token = job.credential.get_token("https://graph.microsoft.com/.default").token
        observed = inventory(graph, state["destsite"], state["destdrive"], item["id"])
        if observed["revisions"] != child.saved("comparison.json")["observed"]:
            return "review"
        job.request("recycle-retired-file", base + segment(item["id"]), method="DELETE", etag=item["eTag"])
    fresh = job.request("retired-folder-etag", url + "?$select=eTag")
    remaining = job.request("retired-folder-empty", url + "/children?$top=1")
    if remaining["value"] or remaining.get("@odata.nextLink") or not fresh.get("eTag"):
        return "review"
    job.request("recycle-retired-folder", url, method="DELETE", etag=fresh["eTag"])
    return "recycled"
