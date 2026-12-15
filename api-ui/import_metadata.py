"""Validate the imported item's version metadata without requesting any content."""
from source_inventory import GRAPH, revision_author, segment, utc_instant, version_pages
from version_comparison import compare_selected


def matches(child, item, drive):
    child.metadata_observed=False
    child.metadata_fields="identity"
    if not item or not item.get("id") or not item.get("eTag") or item.get("remoteItem"):
        return False
    source = child.saved("inventory.json")["revisions"]
    child.metadata_fields="bytes"
    if not source or item.get("size") != source[0]["bytes"]:
        child.metadata_observed=bool(source) and type(item.get("size")) is int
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
                child.metadata_observed=True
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
                from document_import import ImportFailure
                path=url.removesuffix("/versions")+"/listItem/versions/"+segment(label)
                try:
                    details=child.request("published-revisions",path)
                except ImportFailure as error:
                    if error.code not in ("HTTP400","HTTP403","HTTP404"):
                        raise
                    return False
                if details.get("id")!=label or utc_instant(details["lastModifiedDateTime"])!=instant:
                    return False
                author=revision_author(details)
                child.metadata_fallback="list-version-author"
            observed.append(dict(label=label,bytes=size,authorId=author,utc=instant))
            child.metadata_fields="version-list"
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    return compare_observed(child,source,observed)


def compare_observed(child,source,observed):
    child.metadata_fields="comparison"
    mode=child.state["versionmode"]
    try:
        result=compare_selected(source,observed,child.saved("resolutions.json"),mode,metadata_only=True)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    child.metadata_observed=True
    child.metadata_fields=",".join(sorted({d["field"] for d in result["differences"]}))
    if result["verified"] and mode == "current" and len(observed)==1:
        child.verified_label = observed[0]["label"]
        child.verified_metadata = observed[0]
    return result["verified"]


def expanded_revision(item,independent=None):
    """Only one unpaged, initial published revision can qualify."""
    if not isinstance(item,dict) or any("nextlink" in k.lower() for k in item):
        return "incomplete",None
    versions=item.get("versions")
    if not isinstance(versions,list):
        return "absent",None
    if len(versions)!=1 or item.get("versions@odata.count",1)!=1:
        return "count",None
    version=versions[0]
    if (not isinstance(version,dict) or version.get("id")!="1.0"
            or type(version.get("size")) is not int or version["size"]!=item.get("size")):
        return "label-or-size",None
    try:
        instant=utc_instant(version["lastModifiedDateTime"])
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return "metadata",None
    try:
        author=revision_author(version)
    except ValueError:
        # A missing projected author may still have been verified through
        # the list version. It supplies no positive evidence for another file.
        if (independent and independent.get("label")==version["id"]
                and independent.get("bytes")==version["size"] and independent.get("utc")==instant):
            return "missingAuthor",None
        return "metadata",None
    except (TypeError,KeyError,AttributeError):
        return "metadata",None
    return "complete",dict(label=version["id"],bytes=version["size"],authorId=author,utc=instant)


def read_expansion(job,path,existing,wanted,independent=None):
    from document_import import ImportFailure
    try:
        after=job.optional_item(path,expand_versions=True)
    except ImportFailure as error:
        if error.code not in ("HTTP400","HTTP403","HTTP405","HTTP501"):
            raise
        return error.code,None,None
    if (not isinstance(after,dict) or after.get("id")!=existing.get("id") or after.get("eTag")!=existing.get("eTag")
            or not isinstance(after.get("sharepointIds"),dict) or after["sharepointIds"].get("listItemUniqueId")!=wanted):
        return "identity",None,None
    status,revision=expanded_revision(after,independent)
    # Never carry expanded records or download URLs into a publication record.
    safe={k:after[k] for k in ("id","name","eTag","cTag","size","file","folder","sharepointIds","parentReference",
                               "remoteItem","package") if k in after}
    return status,revision,safe


def compare_expansion(job,path,child,existing,wanted,stats):
    """Measure the expanded final path projection after an independent check."""
    # Called only by the leased verifier. The lock protects counts, never I/O.
    lock,counts=stats
    with lock:
        limit=3+min(2,counts.get("missingAuthor",0))
        probe=(counts.get("requests",0)<limit
               and all(k in ("requests","match","missingAuthor") for k in counts))
        if probe:
            counts["requests"]=counts.get("requests",0)+1
    if not probe:
        return job.optional_item(path)
    independent=vars(child).get("verified_metadata")
    status,revision,after=read_expansion(job,path,existing,wanted,independent)
    if revision:
        status="match" if revision==independent else "different"
    with lock:
        counts[status]=counts.get(status,0)+1
    return after or job.optional_item(path)


def combined_check(job,path,child,existing,wanted,stats):
    """Combine the final path and version reads only on a fresh current move."""
    from staging_names import notebook
    if (job.state.get("sync")!="current" or job.state.get("versionmode")!="current"
            or child.state.get("trustImport") is not True or child.state.get("versionmode")!="current"
            or child.state.get("phase")!="verified" or child.state.get("parent")!=job.job
            or not child.state.get("package") or child.state.get("partial") or notebook(path)):
        return None
    return combined_metadata(job,path,child,existing,wanted,stats)


def expansion_ready(stats):
    """Require three independent agreements in the same verification attempt."""
    lock,counts=stats
    with lock:
        missing=counts.get("missingAuthor",0)
        return (missing<=2 and counts.get("requests")==3+missing and counts.get("match")==3
                and all(k in ("requests","match","missingAuthor","combined") for k in counts))


def combined_metadata(job,path,child,existing,wanted,stats):
    """Use only the second live path observation, after three independent comparisons."""
    if not expansion_ready(stats):
        return None
    lock,counts=stats
    _,revision,after=read_expansion(job,path,existing,wanted)
    parent=after.get("parentReference") if after else None
    if (not revision or not isinstance(parent,dict) or parent.get("driveId")!=job.state["destdrive"]
            or not parent.get("id") or parent["id"]!=existing["parentReference"]["id"]
            or not isinstance(after.get("file"),dict) or "remoteItem" in after or "folder" in after or "package" in after
            or after.get("name")!=path.rsplit("/",1)[-1] or type(after.get("size")) is not int
            or after["size"]!=existing["size"] or not after.get("cTag") or after["cTag"]!=existing["cTag"]):
        with lock:
            counts["fallback"]=counts.get("fallback",0)+1
        return None
    source=child.saved("inventory.json")["revisions"]
    verified=compare_observed(child,source,[revision])
    key="combined" if verified else "disagreed"
    with lock:
        counts[key]=counts.get(key,0)+1
    return verified,after
