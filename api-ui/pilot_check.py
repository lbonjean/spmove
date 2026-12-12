"""One independent read-only comparison for small terminal library pilots."""
from collections import Counter
import json
from azure.core import MatchConditions
from uuid import UUID

from source_inventory import GRAPH, SourceGraph, inventory, segment
from trial_import import Trial, TrialError
from version_comparison import compare_selected


def due(state):
    return (state.get("kind") == "library" and state.get("phase") in ("completed", "failed") and state.get("stage") == "copy"
            and state.get("revisionrecheck") == "list-version" and state.get("auditversion") != "4" and state.get("audit") != "unavailable"
            and state.get("limit", "").isdecimal() and 0 < int(state["limit"]) <= 10
            and 0 < int(state.get("selected") or "0") <= 10)


def compare(job):
    frozen = job.saved("library-inventory.json")
    progress = job.progress()
    state = job.state
    if "pageSize" in frozen or len(frozen["documents"]) != int(state["selected"]):
        raise TrialError("PilotSelectionMismatch")
    warnings = Counter()
    for name, warning in progress["warnings"].items():
        if isinstance(warning, dict):
            warnings["fields" if warning.get("attribute") != "_ColorHex" else "color"] += 1
        elif name.endswith(":staging"):
            warnings["staging"] += 1
        else:
            warnings["other"] += 1
    source = job.source()
    destination = SourceGraph.__new__(SourceGraph)
    destination.http = job.http
    destination.token = job.credential.get_token("https://graph.microsoft.com/.default").token
    results = Counter()
    failures = Counter()
    for folder in frozen["folders"]:
        actual = job.optional_item(folder["path"])
        if actual and "folder" in actual and actual["id"] == progress["folders"][folder["path"]]["id"]:
            results["folders"] += 1
    for row in frozen["documents"]:
        outcome = progress.get("outcomes", {}).get(row["id"],{})
        if not outcome:
            failures["pending"] += 1
            continue
        if (not outcome.get("outcome") or outcome.get("reason") in ("VerifiedStagingChanged","mismatch")) and outcome.get("child"):
            child = Trial(dict(state,job=str(UUID(outcome["child"]))),job.blobs,job.credential)
            intent = child.saved("intent.json")
            staged = job.request("check-staged-item", GRAPH + "/drives/" + segment(state["destdrive"]) +
                "/items/" + segment(intent["folderId"]) + ":/" + segment(intent["name"]) +
                "?$select=id,eTag,sharepointIds")
            if staged["sharepointIds"]["listItemUniqueId"] != intent["target"]["fileId"]:
                failures["stageidentity"] += 1
            else:
                results["staging"] += 1
                expected = child.saved("inventory.json")
                current = inventory(source,state["sourcesite"],state["sourcedrive"],row["id"],mode=state["versionmode"])
                failures["originalmatch" if current == expected else "originalchanged"] += 1
                extension = row["path"].rsplit(".",1)[-1].lower()
                failures[extension if extension in ("docx","xlsx","pptx","pdf","doc","xls","ppt","msg","eml","zip","jpg","jpeg","tiff","tif","png","gif","bmp","mp4","mov","avi","htm","html","aspx","xlsm","docm","pptm","vsdx","one","mpp","dwg","psd","mp3","wmv","wav","rar","exe","xml","txt","csv","xlsb","rtf","pst","m4a","heic","webp","svg") else "otherformat"] += 1
                check_target(destination, state, staged, expected, child.saved("resolutions.json"), failures, "stage")
                if expected["revisions"][0]["bytes"] <= 8_000_000:
                    files = []
                    for graph,drive,item in ((source,state["sourcedrive"],row["id"]),(destination,state["destdrive"],staged["id"])):
                        with graph.open(GRAPH + "/drives/" + segment(drive) + "/items/" + segment(item) + "/content") as body:
                            files.append(body.read(9_000_000))
                    original, imported = files
                    if original != imported:
                        failures["extra" if len(imported) > len(original) else "missingbytes"] += abs(len(imported)-len(original))
                        failures["firstchange"] += next((i for i,(a,b) in enumerate(zip(original,imported)) if a!=b),min(map(len,files)))
                        if original.startswith(b"PK"):
                            from zipfile import ZipFile, BadZipFile
                            from io import BytesIO
                            try:
                                with ZipFile(BytesIO(original)) as a, ZipFile(BytesIO(imported)) as b:
                                    left = {i.filename:i.CRC for i in a.infolist()}
                                    right = {i.filename:i.CRC for i in b.infolist()}
                                    for key in left.keys() | right.keys():
                                        if left.get(key)!=right.get(key):
                                            failures["properties" if key.startswith("docProps/") else "otherparts"] += 1
                            except BadZipFile:
                                failures["badzip"] += 1
                for graph,drive,item,category in ((destination,state["destdrive"],staged["id"],"stage"),
                                                 (source,state["sourcedrive"],row["id"],"original")):
                    from hashlib import sha256
                    latest = expected["revisions"][0]
                    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(item)
                    try:
                        with graph.open(url + "/versions/" + segment(latest["label"]) + "/content") as stream:
                            digest = sha256()
                            while chunk := stream.read(1024*1024):
                                digest.update(chunk)
                        failures[category + ("versionmatch" if digest.hexdigest()==latest["sha256"] else "versiondiff")] += 1
                    except OSError:
                        failures[category+"versionunavailable"] += 1
        if not outcome.get("outcome"):
            step = outcome.get("import",{}).get("phase")
            if step in ("preparing","dispatching","submitted","verified","mismatch","failed"):
                failures[step] += 1
            else:
                failures["unknown"] += 1
            try:
                inventory(source,state["sourcesite"],state["sourcedrive"],row["id"],mode=state["versionmode"])
            except ValueError as error:
                failures["size" if str(error).startswith("Revision size changed") else "sourceinvalid"] += 1
            continue
        if outcome["outcome"] != "created":
            reason = outcome.get("reason")
            if reason not in ("mismatch","ImportErrors","FatalError","SourceChangedSincePreview","VerifiedStagingChanged",
                              "PublishedVerificationMismatch","PublishedIdentityMismatch","StagedIdentityMismatch",
                              "DestinationChangedBeforePublish","ExistingDestinationUnverified","HTTP400","HTTP403","HTTP404",
                              "HTTP409","HTTP412","HTTP423","SourceChanged","JobEvidenceChanged"):
                reason = "other"
            failures[reason] += 1
            child_state = outcome.get("import", {})
            for field in child_state.get("fields","").split(","):
                if field in ("sha256","bytes","authorId","utc","missing","unexpected","count","duplicate"):
                    failures["diff" + field] += 1
            if job.optional_item(row["path"]):
                failures["present"] += 1
            if child_state.get("phase") == "mismatch":
                child = Trial(dict(state,job=str(UUID(outcome["child"]))),job.blobs,job.credential)
                comparison = child.saved("recovery-comparison.json" if child_state.get("recovered")=="yes" else "comparison.json")
                for diff in comparison["differences"]:
                    if diff["field"] == "utc" and diff.get("expected","")[:19] == diff.get("observed","")[:19]:
                        failures["fraction"] += 1
            continue
        child = Trial(dict(state,job=str(UUID(outcome["child"]))),job.blobs,job.credential)
        intent = child.saved("intent.json")
        resolutions = child.saved("resolutions.json")
        results["substitutions"] += sum(bool(r.get("substitution")) for r in resolutions.values())
        expected = child.saved("inventory.json")
        baseline_blob = job.baseline_blob(row)
        snapshot = baseline_blob.download_blob()
        baseline = json.loads(snapshot.readall())
        target = job.optional_item(row["path"])
        if (not target or target["id"] != baseline["destinationid"]
                or target["sharepointIds"]["listItemUniqueId"] != intent["target"]["fileId"]):
            continue
        if target["eTag"] != baseline["destinationetag"]:
            failures["newetag"] += 1
        before = source.metadata(GRAPH + "/drives/" + segment(state["sourcedrive"]) + "/items/" +
                                 segment(row["id"]) + "?$select=eTag")
        if before["eTag"] != row["etag"]:
            continue
        current = inventory(source,state["sourcesite"],state["sourcedrive"],row["id"],mode=state["versionmode"])
        matched = check_target(destination,state,target,expected,resolutions,failures,"published")
        after = job.optional_item(row["path"])
        if current == expected and after and after["eTag"] == target["eTag"] and matched:
            if (state["phase"] == "completed" and baseline.get("sourceetag") == row["etag"]
                    and baseline.get("destinationetag") != target["eTag"]):
                # Refresh private evidence only after both histories and stable identity match.
                job.guard()
                baseline["destinationetag"] = target["eTag"]
                baseline_blob.upload_blob(json.dumps(baseline).encode(), overwrite=True,
                    etag=snapshot.properties.etag, match_condition=MatchConditions.IfNotModified)
            results["files"] += 1
            results["versions"] += len(current["revisions"])
            results["bytes"] += sum(r["bytes"] for r in current["revisions"])
        try:
            job.request("check-staging", GRAPH + "/drives/" + segment(state["destdrive"]) +
                        "/items/" + segment(intent["folderId"]) + "?$select=id")
            results["staging"] += 1
        except TrialError as error:
            if error.code != "HTTP404":
                raise
    match = all(results[k] == int(state[field]) for k,field in (
        ("files","selected"),("folders","foldercount"),("versions","versioncount"),("bytes","selectedbytes")))
    return dict(auditversion="4",audit="verified" if match else "mismatch",
                auditissues=",".join(f"{key}={value}" for key,value in sorted(failures.items())),
                **{"audit"+k:str(results[k]) for k in ("files","folders","versions","bytes","substitutions","staging")},
                **{"warn"+k:str(warnings[k]) for k in ("color","fields","staging","other")})

def check_target(graph, state, target, expected, resolutions, issues, prefix):
    try:
        current = inventory(graph,state["destsite"],state["destdrive"],target["id"])
    except ValueError as error:
        if str(error).startswith("Revision size changed"):
            base = GRAPH + "/drives/" + segment(state["destdrive"]) + "/items/" + segment(target["id"])
            actual = graph.metadata(base + "?$select=size")["size"]
            latest = next(iter(graph.collection(base + "/versions")))["size"]
            wanted = expected["revisions"][0]["bytes"]
            issues[prefix + "size"] += 1
            if actual != wanted:
                issues[prefix + "itemsize"] += 1
            if latest != wanted:
                issues[prefix + "versize"] += 1
        else:
            issues[prefix + "invalid"] += 1
        return False
    result = compare_selected(expected["revisions"],current["revisions"],resolutions,state["versionmode"])
    if result["verified"]:
        issues[prefix + "match"] += 1
    for diff in result["differences"]:
        issues[prefix + diff["field"]] += 1
    return result["verified"]
