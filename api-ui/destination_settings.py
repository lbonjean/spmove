"""Close an outstanding destination setting change from a previous Worker release."""
from urllib.parse import unquote
from uuid import UUID

from source_inventory import GRAPH, segment
from document_import import ImportFailure


def restore_parser(job):
    """Only restore the named, claimed library, never start a new settings change."""
    state = job.state
    if state.get("parserrestore") != "pending" or state.get("kind") != "library" or state.get("parent"):
        raise ImportFailure("UnexpectedParserTarget")
    listing = job.request("parser-list", GRAPH + "/drives/" + segment(state["destdrive"]) + "/list?$select=id")
    url = job.site + "/_api/web/lists(guid'" + str(UUID(listing["id"])) + "')"
    read = url + "?$select=Title,BaseTemplate,ParserDisabled"
    found = job.request("parser-read", read)
    if (found["Title"] != unquote(state["destname"]) or found["BaseTemplate"] != 101
            or type(found.get("ParserDisabled")) is not bool):
        raise ImportFailure("UnexpectedParserTarget")
    if found["ParserDisabled"]:
        etag = found.get("odata.etag") or found.get("@odata.etag")
        if not isinstance(etag, str) or not etag.strip() or etag.strip() == "*":
            raise ImportFailure("ParserSettingUnverified")
        job.request("parser-update", url, {"ParserDisabled":False}, method="PATCH", etag=etag)
        restored = job.request("parser-readback", read)
        if restored.get("ParserDisabled") is not False or restored.get("Title") != found["Title"]:
            raise ImportFailure("ParserSettingUnverified")
