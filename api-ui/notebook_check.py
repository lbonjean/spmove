"""Read-only classification of suspected notebook folders in a failed page."""
from collections import Counter

from source_inventory import GRAPH, segment


def classify(source, drive, parent, budget, seen):
    """Check only the observed subtree. Treat incomplete checks as unknown."""
    if parent in seen or budget[0] <= 0:
        return "unknown"
    seen.add(parent)
    budget[0] -= 1
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(parent)
    toc = 0
    for item in source.collection(url + "/children?$select=id,name,file,folder,remoteItem,parentReference"):
        if (item.get("remoteItem") or item.get("parentReference",{}).get("id") != parent
                or item["parentReference"].get("driveId",drive) != drive):
            return "unknown"
        if "folder" in item:
            child = classify(source,drive,item["id"],budget,seen)
            if child != "candidate":
                return child
        elif "file" in item:
            name = item["name"].lower()
            if not name.endswith((".one",".onetoc2",".onetemp")):
                return "mixed"
            toc += name.endswith(".onetoc2")
        else:
            return "unknown"
    return "candidate" if toc == 1 else "mixed"


def check(job, page):
    """Report only counts, never paths, identifiers or provider responses."""
    drive = job.state["sourcedrive"]
    source = job.source()
    counts = Counter()
    seen = set()
    budget = [24]
    # Inspect ancestors before their nested sections even if delta emitted a
    # child first. Never count descendants of an observed notebook twice.
    for row in sorted(page["documents"], key=lambda r:r["path"].count("/")):
        if (not row["path"].lower().endswith(".onetoc2")
                or page["outcomes"].get(row["id"],{}).get("outcome") != "failed"):
            continue
        item = source.metadata(GRAPH + "/drives/" + segment(drive) + "/items/" +
                               segment(row["id"]) + "?$select=id,eTag,parentReference")
        ref = item["parentReference"]
        if item["id"] != row["id"] or item.get("eTag") != row["etag"] or ref.get("driveId") != drive:
            counts["changed"] += 1
            continue
        if ref["id"] not in seen:
            result = classify(source,drive,ref["id"],budget,seen)
            counts[result] += 1
            if result == "candidate":
                folder = source.metadata(GRAPH + "/drives/" + segment(drive) + "/items/" +
                                         segment(ref["id"]) + "?$select=id,package")
                if folder.get("id") == ref["id"] and (folder.get("package") or {}).get("type") == "oneNote":
                    counts["tagged"] += 1
    return ",".join(f"{key}={value}" for key,value in sorted(counts.items())) or "none"


def digest_match(graph, url, expected):
    """Bound diagnostic reads even if the server advertises the wrong size."""
    if not 0 <= expected["bytes"] <= 8_000_000:
        return "large"
    with graph.open(url) as body:
        return compare_body(body,expected)


def compare_body(body,expected):
    from hashlib import sha256
    remaining = expected["bytes"]
    digest = sha256()
    while chunk := body.read(min(remaining+1, 262144)):
        remaining -= len(chunk)
        if remaining < 0:
            return "long"
        digest.update(chunk)
    if remaining:
        return "short"
    return "match" if digest.hexdigest() == expected["sha256"] else "diff"


def rest_match(job, unique_id, expected):
    """Read only the pinned destination UUID through the validated SharePoint origin."""
    from urllib.request import Request
    from urllib.error import HTTPError
    from uuid import UUID
    if not 0 <= expected["bytes"] <= 8_000_000:
        return "large"
    url = job.site + "/_api/web/GetFileById('" + str(UUID(unique_id)) + "')/$value"
    pressure = getattr(job.guard,"pressure",None)
    if pressure:
        pressure.check()
    request = Request(url)
    token = job.credential.get_token(job.origin + "/.default").token
    request.add_unredirected_header("Authorization","Bearer "+token)
    try:
        with job.http.open(request,timeout=60) as body:
            if pressure:
                pressure.observe(body.status,body.headers)
            if body.status != 200:
                return "unavailable"
            return compare_body(body,expected)
    except HTTPError as error:
        if pressure:
            pressure.observe(error.code,error.headers)
        if error.code in (429,503):
            raise
        error.close()
        return "http"+str(error.code)


def sample(job, page, *, rest=False):
    """Compare one small failed component per error type without changing any result."""
    from urllib.error import HTTPError, URLError
    from azure.core.exceptions import ResourceNotFoundError
    from source_inventory import SourceGraph
    from trial_import import TrialError
    chosen = {}
    for row in page["documents"]:
        outcome = page["outcomes"].get(row["id"],{})
        state = outcome.get("import",{})
        reason = outcome.get("reason")
        if (not row["path"].casefold().endswith((".one",".onetoc2"))
                or outcome.get("outcome") != "failed" or outcome.get("previous")
                or state.get("phase") not in ("failed","mismatch")
                or reason not in ("mismatch","UnstableStagingRead","HTTP409")
                or row["versions"][0]["bytes"] > 8_000_000):
            continue
        if reason not in chosen or chosen[reason][0]["versions"][0]["bytes"] > row["versions"][0]["bytes"]:
            chosen[reason] = (row,state)
    target = SourceGraph.__new__(SourceGraph)
    target.http = job.http
    target.pressure = getattr(job.guard,"pressure",None)
    target.token = job.credential.get_token("https://graph.microsoft.com/.default").token
    report = []
    for reason,(row,state) in sorted(chosen.items()):
        try:
            checks = component_reads(job,target,row,state,rest=rest)
        except (TrialError,HTTPError) as error:
            if error.code in (429,503,"HTTP429","HTTP503"):
                raise
            if isinstance(error,HTTPError):
                error.close()
            checks = "unavailable"
        except (KeyError,ValueError,IndexError,ResourceNotFoundError,URLError,TimeoutError):
            checks = "unknown"
        report.append(reason+"="+checks)
    return ",".join(report) or "none"


def component_reads(job,target,row,state,*,rest=False):
    from urllib.error import HTTPError
    from uuid import UUID, uuid5
    from trial_import import Trial

    child_id = str(uuid5(UUID(job.job),row["workid"]))
    if (state["job"] != child_id or state["parent"] != job.job or state["sourceitem"] != row["id"]
            or state["sourceetag"] != row["etag"] or state["versionmode"] != "current"
            or any(state[k] != job.state[k] for k in ("sourcedrive","destdrive","sourcesite","destsite","site"))):
        return "identity"
    child = Trial(state,job.blobs,job.credential)
    intent = child.saved("intent.json")
    inventory = child.saved("inventory.json")
    if (inventory["itemId"] != row["id"] or inventory["driveId"] != state["sourcedrive"]
            or intent["name"] != row["path"].split("/")[-1] or intent["driveId"] != state["destdrive"]
            or len(inventory["revisions"]) != 1):
        return "identity"
    expected = inventory["revisions"][0]
    dest = GRAPH+"/drives/"+segment(state["destdrive"])+"/items/"
    url = dest+segment(intent["folderId"])+":/"+segment(intent["name"])+"?$select=id,eTag,sharepointIds"
    staged = target.metadata(url)
    if staged["sharepointIds"]["listItemUniqueId"] != str(uuid5(UUID(child_id),intent["name"])):
        return "identity"
    source = job.source()
    original = GRAPH+"/drives/"+segment(state["sourcedrive"])+"/items/"+segment(row["id"])
    if source.metadata(original+"?$select=eTag")["eTag"] != row["etag"]:
        return "changed"
    if rest:
        result = rest_match(job,staged["sharepointIds"]["listItemUniqueId"],expected)
        after = target.metadata(url)
        if (after["id"] != staged["id"] or after["eTag"] != staged["eTag"]
                or source.metadata(original+"?$select=eTag")["eTag"] != row["etag"]):
            return "changed"
        return result
    item = dest+segment(staged["id"])
    version = next(iter(target.collection(item+"/versions?$select=id,size")),None)
    if not version:
        return "noversion"
    checks = []
    for graph,link in ((source,original),(target,item),(target,item+"/versions/"+segment(version["id"]))):
        try:
            checks.append(digest_match(graph,link+"/content",expected))
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            checks.append("http"+str(error.code))
    if (target.metadata(url)["eTag"] != staged["eTag"]
            or source.metadata(original+"?$select=eTag")["eTag"] != row["etag"]):
        return "changed"
    return "-".join(checks)
