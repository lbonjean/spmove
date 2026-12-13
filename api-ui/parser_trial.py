"""Read or restore the parser state on a dedicated destination library."""
from urllib.parse import unquote
from uuid import UUID

from source_inventory import GRAPH, segment
from trial_import import TrialError


def continue_parser(job,save):
    """Re-establish only a prior scoped parser session after a sealed continuation."""
    state=job.state
    if (state.get("sync")!="current" or state.get("phase")!="preparing" or not state.get("sealedpackage")
            or state.get("parserretry")!="done" or state.get("parsercontinuation") in ("active","external")):
        return
    _activate(job,save,"done")


def prepare_history(job,save,progress):
    """A verified successor can reuse the dedicated setting when it needs an import."""
    state=job.state
    cursor=progress.get("sync",{})
    index=cursor.get("exclusions",{})
    if (state.get("sync")!="history" or state.get("phase") not in ("requested","preparing")
            or cursor.get("mode")!="history" or index.get("ready") is not True
            or not index.get("job") or index.get("parserOrigin")!=index["job"]
            or index["job"]==state.get("job") or state.get("parsercontinuation") in ("active","external")):
        return
    _activate(job,save,None)


def _activate(job,save,initial):
    state=job.state
    if state.get("parserrestore")==initial:
        if parser(job):
            # Another owner already disabled parsing. Never take ownership of that setting.
            save("preparing",parsercontinuation="external")
            state["parsercontinuation"]="external"
            return
        save("preparing",parserrestore="pending",parsercontinuation="starting")
        state.update(parserrestore="pending",parsercontinuation="starting")
    if state.get("parserrestore")=="pending" and state.get("parsercontinuation")=="starting":
        parser(job,True)
        save("preparing",parsercontinuation="active")
        state["parsercontinuation"]="active"


def parser(job, desired=None):
    state = job.state
    listing = job.request("parser-list", GRAPH + "/drives/" + segment(state["destdrive"]) + "/list?$select=id")
    url = job.site + "/_api/web/lists(guid'" + str(UUID(listing["id"])) + "')"
    read = url + "?$select=Title,BaseTemplate,ParserDisabled"
    found = job.request("parser-read", read)
    if (found["Title"] != unquote(state["destname"]) or found["BaseTemplate"] != 101
            or type(found.get("ParserDisabled")) is not bool):
        raise TrialError("UnexpectedParserTarget")
    if desired is not None and found["ParserDisabled"] != desired:
        job.request("parser-update", url, {"ParserDisabled":desired}, method="PATCH", etag=found.get("odata.etag","*"))
        found = job.request("parser-readback", read)
        if found.get("ParserDisabled") != desired:
            raise TrialError("ParserSettingUnverified")
    return found["ParserDisabled"]
