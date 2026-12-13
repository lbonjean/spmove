"""Validate the imported item's version metadata without requesting any content."""
from source_inventory import GRAPH, revision_author, segment, utc_instant, version_pages
from version_comparison import compare_selected


def matches(child, item, drive):
    if not item or not item.get("id") or not item.get("eTag") or item.get("remoteItem"):
        return False
    source = child.saved("inventory.json")["revisions"]
    if not source or item.get("size") != source[0]["bytes"]:
        return False
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(item["id"]) + "/versions"

    class Reader:
        def metadata(self, page):
            return child.request("published-revisions", page)

    observed = []
    try:
        for version in version_pages(Reader(), url):
            if len(observed) >= len(source) or not version.get("id"):
                return False
            observed.append(dict(label=version["id"],bytes=version["size"],authorId=revision_author(version),
                                 utc=utc_instant(version["lastModifiedDateTime"])))
        mode = child.state["versionmode"]
        result = compare_selected(source, observed, child.saved("resolutions.json"), mode, metadata_only=True)
    except (ValueError, KeyError, TypeError):
        return False
    if result["verified"] and mode == "current" and len(observed)==1:
        child.verified_label = observed[0]["label"]
    return result["verified"]
