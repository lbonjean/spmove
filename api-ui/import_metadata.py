"""Validate the imported item's version metadata without requesting any content."""
from source_inventory import GRAPH, revision_author, segment, utc_instant, version_pages
from version_comparison import compare_selected


def matches(child, item, drive):
    child.metadata_fields="identity"
    if not item or not item.get("id") or not item.get("eTag") or item.get("remoteItem"):
        return False
    source = child.saved("inventory.json")["revisions"]
    child.metadata_fields="bytes"
    if not source or item.get("size") != source[0]["bytes"]:
        return False
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(item["id"]) + "/versions"

    class Reader:
        def metadata(self, page):
            return child.request("published-revisions", page)

    observed = []
    child.metadata_fields="version-list"
    try:
        for version in version_pages(Reader(), url):
            if len(observed) >= len(source):
                child.metadata_fields="count"
                return False
            child.metadata_fields="version-label"
            label=version.get("id")
            if not isinstance(label,str) or not label:
                return False
            child.metadata_fields="version-size"
            size=version["size"]
            child.metadata_fields="version-time"
            instant=utc_instant(version["lastModifiedDateTime"])
            child.metadata_fields="version-author"
            try:
                author=revision_author(version)
            except ValueError:
                # The drive projection sometimes omits the author. Resolve
                # only this exact revision, never the current item's editor.
                from trial_import import TrialError
                path=url.removesuffix("/versions")+"/listItem/versions/"+segment(label)
                try:
                    details=child.request("published-revisions",path)
                except TrialError as error:
                    if error.code not in ("HTTP400","HTTP403","HTTP404"):
                        raise
                    return False
                if details.get("id")!=label or utc_instant(details["lastModifiedDateTime"])!=instant:
                    return False
                author=revision_author(details)
                child.metadata_fallback="list-version-author"
            observed.append(dict(label=label,bytes=size,authorId=author,utc=instant))
            child.metadata_fields="version-list"
        child.metadata_fields="comparison"
        mode = child.state["versionmode"]
        result = compare_selected(source, observed, child.saved("resolutions.json"), mode, metadata_only=True)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    child.metadata_fields=",".join(sorted({d["field"] for d in result["differences"]}))
    if result["verified"] and mode == "current" and len(observed)==1:
        child.verified_label = observed[0]["label"]
    return result["verified"]
