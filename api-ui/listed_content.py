"""Use a fresh Graph content location at most once inside its download delivery."""
import re
from threading import Lock
from time import monotonic
from urllib.parse import parse_qsl
from uuid import UUID
from source_inventory import segment


def identity(path):
    """Recognize only a direct SharePoint download with a unique file GUID."""
    if (not isinstance(path,str) or len(path)>16384 or not path.isascii()
            or any(ord(c)<=32 or ord(c)==127 for c in path) or "#" in path or "\\" in path):
        return
    route,_,query=path.partition("?")
    if (not re.fullmatch(r"(?:/[\w.~-]+)*/_layouts/15/download\.aspx",route,re.IGNORECASE)
            or any(segment in (".","..") for segment in route.split("/"))):
        return
    try:
        pairs=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=12)
        params={key.casefold():value for key,value in pairs}
        if (len(params)!=len(pairs) or not params.get("tempauth")
                or set(params)-{"uniqueid","tempauth","translate","apiversion"}):
            return
        guid=UUID(params.get("uniqueid",""))
        if guid.int:
            return route,guid
    except ValueError:
        return


class Listing:
    """Keep transient paths separate from serializable versions and package state."""
    def __init__(self,host,base):
        self.origin="https://"+host
        self.base=base
        self.deadline=monotonic()+120
        self.lock=Lock()
        self.paths={}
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
        if (not isinstance(address,str) or not address.startswith(self.origin+"/")
                or not isinstance(ids,dict) or not isinstance(ids.get("listItemUniqueId"),str)):
            return
        path=address[len(self.origin):]
        found=identity(path)
        try:
            if found and found[1]==UUID(ids["listItemUniqueId"]):
                if found[1] in self.offered or (self.route and self.route!=found[0]):
                    self.ambiguous=True
                    return
                self.route=found[0]
                self.offered.add(found[1])
                self.paths[self.content(key)]=(path,found)
        except ValueError:
            return

    def observe(self,url,path):
        # Compare the three ordinary Graph redirects independently. Their
        # signatures may differ, but the site route and GUID must agree.
        with self.lock:
            candidate=self.paths.pop(url,None)
            if not self.active and candidate and candidate[1]==identity(path):
                self.confirmed.add(url)

    def activate(self,pilots):
        if (len(pilots)!=3 or self.confirmed!={self.content(k) for k in pilots}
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
