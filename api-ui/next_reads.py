"""Use part of an acknowledged import's polling delay for bounded source reads."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from urllib.error import HTTPError, URLError

from source_inventory import inventory
from copy_timing import timed
import job_gate

MAX_BYTES = 16 * 1024 * 1024
MAX_FILE = 1024 * 1024


def key(state):
    return tuple(state[name] for name in ("sourcesite","sourcedrive","sourceitem","sourceetag"))


def read_ahead(job, progress, seconds):
    if vars(job).get("transfer_limits",{}).get("trustImport"):
        return
    package = progress.get("package",{})
    if (progress.get("sync",{}).get("mode") != "current" or not progress.get("inline")
            or package.get("import",{}).get("phase") != "submitted"
            or not package["import"].get("importid") or not package.get("ids")
            or monotonic()+seconds+30 >= getattr(job,"read_deadline",0)):
        return
    from library_package import candidates
    rows = progress["batch"]["documents"]
    last = next((i for i,row in enumerate(rows) if row["id"] == package["ids"][-1]),None)
    if last is None:
        return
    if getattr(job,"next_for",None) != package["child"]:
        job.next_for = package["child"]
        job.next_files = {}
        job.attempted = set()
    remaining = MAX_BYTES-sum(v[0] for v in job.next_files.values())
    chosen = []
    for row in candidates(rows[last+1:],32):
        parent = row["path"].rpartition("/")[0]
        if (row["id"] in progress["outcomes"] or not progress["folders"].get(parent,{}).get("id")):
            break
        size = row["versions"][0]["bytes"]
        if row["id"] in job.attempted or size > min(remaining,MAX_FILE):
            continue
        remaining -= size
        chosen.append(row)
        if len(chosen) == min(16,2*seconds):
            break
    if not chosen:
        return
    job_gate.check(job, force=True)
    import selection_scope
    if selection_scope.selected(job.state):
        # A speculative source read needs the same approval as a planned transfer.
        selection_scope.load(job,verify=True)
        for row in chosen:
            selection_scope.member(job,row,current=job.scope_source)
    source = job.source()
    site,drive = job.state["sourcesite"],job.state["sourcedrive"]
    def read(row):
        job_gate.check(job)
        buffer = {"remaining":row["versions"][0]["bytes"],"payloads":{}}
        try:
            result = inventory(source.independent_reader(),site,drive,row["id"],mode="current",
                               buffer=buffer,expected_etag=row["etag"])
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            return None
        except (ValueError,KeyError,URLError,TimeoutError):
            return None
        if buffer["payloads"]:
            return (site,drive,row["id"],row["etag"]), (row["versions"][0]["bytes"],result,buffer)
    with timed(progress["sync"].get("timing"),"ahead"):
        with ThreadPoolExecutor(max_workers=4) as pool:
            end = monotonic()+seconds
            for index in range(0,len(chosen),4):
                if index and monotonic() >= end:
                    break
                group = chosen[index:index+4]
                job.attempted.update(r["id"] for r in group)
                for result in pool.map(read,group):
                    if result:
                        job.next_files[result[0]] = result[1]
