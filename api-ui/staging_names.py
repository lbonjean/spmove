"""Unique temporary leaves for equal names in separate current-copy folders."""
import re
from uuid import UUID, uuid5


def notebook(name):
    return name.casefold().endswith((".one",".onetoc2",".onetemp"))


def eligible(name):
    return (not notebook(name)
            and re.search(r"\.[a-zA-Z0-9]{1,16}\Z",name) is not None)


def alias(identity,name):
    if not eligible(name):
        raise ValueError("Invalid staging suffix")
    return "spmove-"+str(uuid5(UUID(identity),name))+"."+name.rsplit(".",1)[1]


def assign(members):
    """Derive names from the immutable selected order without changing child IDs."""
    occupied={child.state["file"].casefold() for child in members}
    seen=set()
    for child in members:
        name=child.state["file"]
        # Some short-style names with a tilde return 404 via Graph paths.
        # Keep the original name and GUID at publication, use a safe staging leaf.
        if name.casefold() in seen or ("~" in name and eligible(name)):
            leaf=alias(child.job,name)
            if leaf.casefold() in occupied:
                raise ValueError("Duplicate package identity")
            occupied.add(leaf.casefold())
            yield leaf
        else:
            seen.add(name.casefold())
            yield name
