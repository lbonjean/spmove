"""Retain completed mail bodies privately across a quota pause."""
from time import time
from uuid import UUID

from azure.core import MatchConditions
from azure.core.exceptions import AzureError
from download_check import MAX_BUFFER, ITEM_BUFFER
from pipeline_buffer import digest
from source_inventory import GRAPH, segment


def selection(package,scanned,allowed,positions):
    """Bind the byte offsets to this exact preparing assignment and its source tags."""
    state=package.state
    work=package.progress["package"]
    if (state.get("sync")!="current" or state.get("versionmode")!="current"
            or state.get("trustImport") is not True or state.get("phase")!="preparing"
            or state.get("parent")!=package.job_owner.job or state.get("job")!=package.job
            or work.get("child")!=package.job or work.get("historyStaging") or work.get("deferred")
            or not work.get("ids") or len(package.members)!=len(work["ids"])
            or len(set(work["ids"]))!=len(work["ids"])
            or not isinstance(positions,list) or not 8<=len(positions)<=249
            or not all(type(i) is int and 0<=i<len(package.members) for i in positions)
            or sorted(set(positions))!=positions):
        return
    base=GRAPH+"/drives/"+segment(state["sourcedrive"])+"/items/"
    entries=[]
    total=0
    for i in positions:
        child=package.members[i]
        member=child.state
        key=member["sourceitem"]
        row=scanned.get(key)
        url=base+segment(key)+"/content"
        size=allowed.get(url)
        if (type(size) is not int or not 0<size<=ITEM_BUFFER or not row or row.get("omission")
                or not row["path"].casefold().endswith(".eml") or row["id"]!=key
                or len(row["versions"])!=1 or row["versions"][0]["bytes"]!=size
                or not row.get("etag") or row["etag"]!=member.get("sourceetag")
                or work["ids"][i]!=key or key in work.get("downloaded",{})
                or member.get("phase")!="preparing" or member.get("trustImport") is not True
                or member.get("package")!=package.job or any(member.get(k)!=state.get(k) for k in
                    ("parent","sourcesite","sourcedrive","sourcetenant","destdrive","desttenant","versionmode","sync"))):
            return
        total+=size
        entries.append((i,child.job,key,row["etag"],size))
    if total>MAX_BUFFER:
        return
    # This digest binds identifiers and sizes only. No document hashes or signed paths.
    binding=digest([package.job_owner.job,package.job,state["sourcesite"],state["sourcedrive"],
                    state["destdrive"],state.get("sourcetenant"),state.get("desttenant"),entries])
    return binding,total,[(base+segment(key)+"/content",size) for _,_,key,_,size in entries]


def blob(package):
    # Cleaned by the existing package-prefix cleanup, separate from revision
    # blobs and inventories. No import or manifest can refer to these bytes.
    return package.blobs.get_blob_client("content",str(UUID(package.job))+"/paused-mail.dat")


def retain(package,scanned,allowed,*,require_all=False,expected=None):
    work=package.progress["package"]
    if work.get("pausedMail") or work.get("pausedMailWrite"):
        return
    positions=[]
    chunks=[]
    for i,child in enumerate(package.members):
        key=child.state["sourceitem"]
        if not scanned.get(key,{}).get("path","").casefold().endswith(".eml"):
            continue
        url=GRAPH+"/drives/"+segment(child.state["sourcedrive"])+"/items/"+segment(key)+"/content"
        data=vars(child).get("buffer",{}).get("payloads",{}).get(url)
        if isinstance(data,bytes) and data and len(data)==allowed.get(url):
            positions.append(i)
            chunks.append(data)
    if ((require_all and len(positions)!=len(package.members))
            or (expected is not None and positions!=expected)):
        return
    selected=selection(package,scanned,allowed,positions)
    if not selected:
        return
    binding,size,_=selected
    package.guard()
    try:
        response=blob(package).upload_blob(b"".join(chunks),metadata={"selection":binding},overwrite=False)
    except AzureError:
        # Optional reuse must never replace the original shared backoff.
        work["pausedMailWrite"]="unavailable"
        return
    if response.get("etag"):
        work["pausedMail"]=dict(positions=positions,etag=response["etag"],binding=binding,size=size)
        work["pausedMailWrite"]=len(positions)


def defer_group(package,scanned,allowed,results,hints,projected):
    """Keep a single dense group together when a soft pause would split its listing."""
    from dispatch_check import MIN_PER_PAGE, PAGE_SIZE, large_mail
    from import_clock import mail_group
    work=package.progress["package"]
    pressure=getattr(package.guard,"pressure",None)
    if (not pressure or not getattr(pressure,"downloading",False) or pressure.status
            or getattr(pressure,"advisory_until",0)<=time() or package.job_owner.state.get("limit")
            or any(work.get(k) for k in ("downloaded","pausedMailWrite","pausedMail","pausedReads"))
            or not mail_group(package.progress) or len(hints)<len(package.members)-1
            or len(results)!=len(package.members) or len(projected)!=len(hints)-3):
        return False
    keys=list(hints)
    samples={keys[0],keys[len(keys)//2],keys[-1]}
    if (projected.keys()!=hints.keys()-samples or not hints.keys()<=scanned.keys()
            or any(not large_mail(scanned[k]) for k in keys)
            or len({scanned[k].get("deltaparent") for k in keys})!=1):
        return False
    # All buffered bodies must be complete, including the three independent
    # observations. A separately staged ordinary sibling keeps its own proof.
    received=[]
    for i,(key,result) in enumerate(zip(work["ids"],results,strict=True)):
        if isinstance(result,dict) and key in hints and result.get("itemId")==key:
            received.append(i)
        elif result is not None and not (result=="staged" and key not in hints):
            return False
    remaining=len(keys)-len(received)
    count=max(scanned[k]["parentcount"] for k in keys)
    if (len(received)<8 or remaining<64 or count<=PAGE_SIZE*(remaining//MIN_PER_PAGE)
            or not samples.issubset(work["ids"][i] for i in received)):
        return False
    retain(package,scanned,allowed,expected=received)
    if not work.get("pausedMail"):
        return False
    work["softMailPause"]=len(received)
    return True


def restore(package,scanned,allowed):
    work=package.progress["package"]
    saved=work.get("pausedMail")
    if not isinstance(saved,dict) or not saved.get("etag"):
        return {}
    selected=selection(package,scanned,allowed,saved.get("positions"))
    if not selected:
        return {}
    binding,size,items=selected
    if saved.get("binding")!=binding or size!=saved.get("size"):
        return {}
    package.guard()
    try:
        download=blob(package).download_blob(etag=saved["etag"],match_condition=MatchConditions.IfNotModified,
                                             offset=0,length=size)
        props=download.properties
        if (props.etag!=saved["etag"] or props.metadata!={"selection":binding}
                or download.size!=size or props.size!=size):
            return {}
        payload=download.readall()
    except AzureError:
        return {}
    if len(payload)!=size:
        return {}
    remaining={}
    offset=0
    for url,length in items:
        remaining[url]=payload[offset:offset+length]
        offset+=length
    return remaining
