"""Private cursors for direct selection, including speculative coordinator reads."""
from concurrent.futures import ThreadPoolExecutor
import re

from azure.core.exceptions import ResourceNotFoundError

import graph_metadata
import history_exclusions
import job_gate
from library_inventory import revisions, selected_page, start_scan
from selection_rules import digest
import selection_scope
from document_import import ImportFailure

CHUNK = 512


def store(job, kind: str, value) -> str:
    """Content-addressed records make an abandoned lookahead harmless."""
    if getattr(job,"guard",None):
        job.guard()
    token = digest([job.state["scopedigest"],kind,value])
    job.report(f"scope/{kind}/{token}.json",value)
    return token


def read(job, kind: str, token: str):
    if not isinstance(token,str) or not re.fullmatch(r"[a-f0-9]{64}",token):
        raise ImportFailure("InvalidSelection")
    try:
        value = job.saved(f"scope/{kind}/{token}.json")
    except (ResourceNotFoundError,ValueError):
        raise ImportFailure("SelectionUnavailable") from None
    if digest([job.state["scopedigest"],kind,value])!=token:
        raise ImportFailure("InvalidSelection")
    return value


def start(job) -> str:
    if not vars(job).get("scope_source"):
        selection_scope.load(job, verify=True)
    if job.scope_profile:
        from selection_feed import start as profile_start
        return profile_start(job)
    if job.state["sync"] not in ("current","history") or job.state["sync"]!=job.state["versionmode"]:
        raise ImportFailure("InvalidSelection")
    scan = start_scan(job.state["sourcedrive"],job.scope)
    return store(job,"cursor",dict(scan=scan,pages=[],tail=[]))


def tree_page(job, state: dict, link: str):
    """Keep long identity/path indexes out of the frequently written job checkpoint."""
    scan = state["scan"]
    cache = vars(job).setdefault("_tree_index",{})
    if cache.pop("link",None)==link:
        scan["identities"],scan["paths"] = cache["identities"],cache["paths"]
    else:
        scan.update(identities={},paths={})
        for token in [*state["pages"],None]:
            page = read(job,"seen",token) if token else state["tail"]
            for key,path,signature in page:
                scan["identities"][key] = signature
                scan["paths"][path.casefold()] = key
    rows = selected_page(job.scope_source,scan,job.scope)
    identities, paths = scan.pop("identities"),scan.pop("paths")
    tail = state["tail"]
    tail.extend([row[0],row[1],identities[row[0]]] for row in rows)
    while len(tail)>=CHUNK:
        state["pages"].append(store(job,"seen",tail[:CHUNK]))
        del tail[:CHUNK]
    token = store(job,"cursor",state)
    cache.update(link=token,identities=identities,paths=paths)
    return rows, [], ("next" if scan["pending"] else "end"), token


def resolve(job, cursor: dict, progress: dict) -> None:
    if (cursor.get("scopedigest")!=job.state.get("scopedigest") or not vars(job).get("scope")
            or cursor["mode"]!=job.state["versionmode"]):
        raise ImportFailure("InvalidSelection")
    state = read(job,"cursor",cursor["link"])
    if job.scope_profile:
        from selection_feed import page
        rows,removed,field,token = page(job,state,cursor["link"])
    else:
        rows,removed,field,token = tree_page(job,state,cursor["link"])
    documents, folders = [], []
    events = {key:False for key,_,_,folder,_ in rows if not folder and key not in cursor.get("closedIds",{})}
    closed = {row["id"] for row in history_exclusions.exclude(cursor,events,progress)}
    for key,path,etag,folder,extra in rows:
        row = dict(id=key,path=path,etag=etag,workid=f"{cursor['page']}/{key}",**extra)
        selection_scope.member(job,row,folder=folder,seal=True)
        if folder:
            folders.append(row)
        elif key in events:
            size = row.pop("size")
            if type(size) is not int or size<0 or not etag:
                raise ImportFailure("UnsupportedLibraryItem")
            if cursor["mode"]=="current":
                row.update(deltaparent=row["ancestors"][-1],versions=[{"bytes":size}])
            documents.append(row)
        elif key in closed:
            row["versions"] = []
            documents.append(row)
    # Only admitted files enter the history reader. Closed failures are
    # retained for reporting without another source transfer.
    eligible = [row for row in documents if row["id"] not in closed]
    if cursor["mode"]=="history" and eligible:
        with graph_metadata.readers(job.source()) as reader, ThreadPoolExecutor(max_workers=4) as pool:
            def history(row):
                job_gate.check(job)
                row["versions"] = revisions(reader,job.state["sourcedrive"],row,"history")
            list(pool.map(history,eligible))
        job_gate.check(job)
    progress["batch"] = {"documents":documents,"folders":folders,"removed":removed,field:token}
    job.checkpoint(progress)
