"""Read or restore the parser state on a dedicated destination library."""
from urllib.parse import unquote
from uuid import UUID

from source_inventory import GRAPH, segment
from trial_import import TrialError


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
