"""Use a fresh Graph content location at most once inside its download delivery."""
import re
from collections import Counter
from threading import Lock
from time import monotonic
from urllib.parse import parse_qsl
from uuid import UUID
from source_inventory import segment


def identity(path, rejected=None):
    """Recognize only a direct SharePoint download with a unique file GUID."""
    def reject(label):
        if rejected is not None:
            rejected[label]+=1

    if (not isinstance(path,str) or len(path)>16384 or not path.isascii()
            or any(ord(c)<=32 or ord(c)==127 for c in path) or "#" in path or "\\" in path):
        return reject("invalidPath")
    route,_,query=path.partition("?")
    if (not re.fullmatch(r"(?:/[\w.~-]+)*/_layouts/15/download\.aspx",route,re.IGNORECASE)
            or any(segment in (".","..") for segment in route.split("/"))):
        return reject("unexpectedRoute")
    try:
        pairs=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=12)
        params={key.casefold():value for key,value in pairs}
        if len(params)!=len(pairs) or not params.get("tempauth"):
            return reject("invalidParameters")
        if set(params)-{"uniqueid","tempauth","translate","apiversion"}:
            return reject("extraParameters")
    except ValueError:
        return reject("invalidParameters")
    try:
        guid=UUID(params.get("uniqueid",""))
        if guid.int:
            return route,guid
    except ValueError:
        pass
    return reject("missingGuid")


class Listing:
    """Keep transient paths separate from serializable versions and package state."""
    def __init__(self,host,base):
        self.origin="https://"+host
        self.base=base
        self.deadline=monotonic()+120
        self.lock=Lock()
        self.paths={}
        self.rejected=Counter()
        self.confirmed=set()
        self.offered=set()
        self.ambiguous=False
        self.route=None
        self.active=False

    def content(self,key):
        return self.base+segment(key)+"/content"

    def offer(self,key,item):
        address=item.get("@microsoft.graph.downloadUrl")
        ids=item.get("sharepointIds")
        if not isinstance(address,str):
            self.rejected["missingLocation"]+=1
            return
        if not address.startswith(self.origin+"/"):
            self.rejected["differentOrigin"]+=1
            return
        if not isinstance(ids,dict) or not isinstance(ids.get("listItemUniqueId"),str):
            self.rejected["missingItemId"]+=1
            return
        path=address[len(self.origin):]
        found=identity(path,self.rejected)
        if not found:
            return
        try:
            matches=found[1]==UUID(ids["listItemUniqueId"])
        except ValueError:
            matches=False
        if not matches:
            self.rejected["differentItemId"]+=1
            return
        if found[1] in self.offered or (self.route and self.route!=found[0]):
            self.ambiguous=True
            self.rejected["ambiguousLocation"]+=1
            return
        self.route=found[0]
        self.offered.add(found[1])
        self.paths[self.content(key)]=(path,found)

    def observe(self,url,path):
        # Compare the three ordinary Graph redirects independently. Their
        # signatures may differ, but the site route and GUID must agree.
        with self.lock:
            candidate=self.paths.pop(url,None)
            if not self.active and candidate and candidate[1]==identity(path):
                self.confirmed.add(url)

    def activate(self,samples):
        if (len(samples)!=3 or self.confirmed!={self.content(k) for k in samples}
                or self.ambiguous or len(self.paths)<61
                or monotonic()>=self.deadline):
            self.clear()
            return
        self.active=True

    def take(self,url):
        if self.active:
            with self.lock:
                candidate=self.paths.pop(url,None)
                if candidate and monotonic()<self.deadline:
                    return candidate[0]

    def clear(self):
        self.active=False
        self.paths.clear()
        self.confirmed.clear()
        self.offered.clear()
        self.route=None
