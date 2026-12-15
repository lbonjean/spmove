"""Generate the file and user manifests from inventoried, snapshotted revisions."""
import re
from pathlib import PurePosixPath
from uuid import UUID, uuid5
from xml.etree import ElementTree as ET

from source_inventory import utc_instant


def file_manifests(target, inventory, staged, resolutions, mode="history"):
    """Use a stable file ID and an existing staging folder from the import intent."""
    return package_manifests([(target, inventory, staged, resolutions)], mode)


def package_manifests(documents, mode="history"):
    """Build one package for a single isolated staging folder and shared user table."""
    target = documents[0][0]
    web, library, parent, root_id = (str(UUID(target[key])) for key in
                                   ("webId", "listId", "folderId", "rootFolderId"))
    folder = PurePosixPath(target["relativeFolder"])
    folder_url = str(folder)
    objects = ET.Element("SPObjects", xmlns="urn:deployment-manifest-schema")
    folder_object = ET.SubElement(objects, "SPObject", Id=parent, ObjectType="SPFolder", ParentId=root_id,
                                  ParentWebId=web, ParentWebUrl=target["webPath"], Url=folder_url)
    ET.SubElement(folder_object, "Folder", Id=parent, Name=folder.name, Url=folder_url,
                  ParentFolderId=root_id, ParentWebId=web, ParentWebUrl=target["webPath"],
                  ContainingDocumentLibrary=library)
    users = ET.Element("UserGroupMap", xmlns="urn:deployment-usergroupmap-schema")
    entries = ET.SubElement(users, "Users")
    ET.SubElement(users, "Groups")
    references = {}
    names, ids, numbers, blobs = set(), set(), set(), set()
    for destination, inventory, staged, resolutions in documents:
        last_start=len(objects)
        if any(destination[key] != target[key] for key in target if key not in ("name", "fileId", "itemNumber")):
            raise ValueError("Mixed staging folders")
        for keys, identity in ((names, destination["name"].casefold()), (ids, UUID(destination["fileId"])),
                               (numbers, int(destination["itemNumber"]))):
            if identity in keys:
                raise ValueError("Duplicate package identity")
            keys.add(identity)
        for blob in staged.values():
            if blob["name"] in blobs:
                raise ValueError("Duplicate package content name")
            blobs.add(blob["name"])
        _append_document(objects, entries, references, destination, inventory, staged, resolutions, mode)
    if target.get("highestFirst") is True:
        # A concurrent staging folder may receive a number within the range
        # while SharePoint is walking it. Emit the highest pair immediately
        # after the folder. Preserve every intent, user and file association.
        if (mode!="current" or not 64<=len(documents)<=249
                or any(doc[0]["itemNumber"]!=target["itemNumber"]+i
                       for i,doc in enumerate(documents))):
            raise ValueError("Invalid manifest order")
        objects[1:]=objects[last_start:]+objects[1:last_start]
    export = ET.Element("ExportSettings", xmlns="urn:deployment-exportsettings-schema",
                        SiteUrl=target["siteUrl"], IncludeSecurity="None", SourceType="SharePointOnline")
    exported = ET.SubElement(export, "ExportObjects")
    ET.SubElement(exported, "DeploymentObject", Id=library, Type="List", ParentId=web)
    system = ET.Element("SystemData", xmlns="urn:deployment-systemdata-schema")
    ET.SubElement(system, "SchemaVersion", Version="15.0.0.0", Build=target["buildVersion"],
                  DatabaseVersion=target["databaseVersion"], SiteVersion=target["siteVersion"])
    ET.SubElement(ET.SubElement(system, "ManifestFiles"), "ManifestFile", Name="Manifest.xml")
    dependencies = ET.SubElement(system, "SystemObjects")
    for kind, object_id, path in (("Web", web, target["webPath"]),
                                  ("List", library, target["listPath"]),
                                  ("Folder", root_id, target["listPath"])):
        ET.SubElement(dependencies, "SystemObject", Id=object_id, Type=kind, Url=path)
    ET.SubElement(system, "RootWebOnlyLists")
    root_map = ET.Element("RootObjects", xmlns="urn:deployment-rootobjectmap-schema")
    ET.SubElement(root_map, "RootObject", Id=library, Type="List", ParentId=web,
                  WebUrl=target["webPath"], Url=target["listPath"], IsDependency="false")
    documents = {"Manifest.xml": objects, "UserGroup.xml": users, "RootObjectMap.xml": root_map,
                 "LookupListMap.xml": ET.Element("LookupLists", xmlns="urn:deployment-lookuplistmap-schema"),
                 "ViewFormsList.xml": ET.Element("ViewFormsList", xmlns="urn:deployment-viewformlist-schema"),
                 "ExportSettings.xml": export, "SystemData.xml": system,
                 "Requirements.xml": ET.Element("Requirements", xmlns="urn:deployment-requirements-schema")}
    return {name: ET.tostring(xml, encoding="utf-8", xml_declaration=True)
            for name, xml in documents.items()}


def _append_document(objects, entries, references, target, inventory, staged, resolutions, mode):
    if mode == "current":
        if len(inventory["revisions"]) != 1:
            raise ValueError("Current-only requires exactly one selected revision")
        current = inventory["revisions"][0]
        label = current["label"]
        inventory = dict(inventory, revisions=[dict(current, label="1.0")])
        staged, resolutions = {"1.0":staged[label]}, {"1.0":resolutions[label]}
    elif mode != "history":
        raise ValueError("Invalid revision mode")
    folder = PurePosixPath(target["relativeFolder"])
    name = target["name"]
    if (folder.is_absolute() or ".." in folder.parts or not name or name in (".", "..")
            or "/" in name or "\\" in name):
        raise ValueError("Invalid staging destination path")
    web, library, parent, file_id = (str(UUID(target[key])) for key in
                                      ("webId", "listId", "folderId", "fileId"))
    item_number = str(int(target["itemNumber"]))
    folder_url = str(folder)
    file_url = folder_url + "/" + name
    common = dict(Name=name, Id=file_id, Url=file_url, ListItemIntId=item_number, ParentWebId=web,
                  ParentWebUrl=target["webPath"], ParentId=parent, ListId=library)
    obj = ET.SubElement(objects, "SPObject", Id=file_id, ObjectType="SPFile",
                        ParentId=parent, ParentWebId=web, ParentWebUrl=target["webPath"], Url=file_url)
    versions = inventory["revisions"]
    labels = [r["label"] for r in versions]
    if not labels or any(not re.fullmatch(r"[0-9]+\.[0-9]+", label) for label in labels):
        raise ValueError("Invalid version inventory")
    ordered = sorted(set(labels), key=lambda v: tuple(map(int, v.split("."))), reverse=True)
    if labels != ordered or set(labels) != set(staged) or set(labels) != set(resolutions):
        raise ValueError("Version order or package membership differs from inventory")

    attributes = []
    for row in versions:
        label = row["label"]
        blob = staged[label]
        user = resolutions[label]
        trusted = row.get("trustImport") is True and blob.get("trustImport") is True
        if ((not trusted and row["sha256"] != blob["sha256"]) or row["bytes"] != blob["bytes"]
                or not blob["snapshot"] or not re.fullmatch(r"[A-Za-z0-9_-]+\.dat", blob["name"])):
            raise ValueError(f"Unverified staged content for {label}")
        if user["sourceAuthorId"] != row["authorId"] or not user["destinationLogin"]:
            raise ValueError(f"Missing destination author for {label}")
        login = user["destinationLogin"]
        if login in references and entries[int(references[login]) - 1].get("SystemId") != user["systemId"]:
            raise ValueError("Inconsistent package user")
        if login not in references:
            references[login] = str(len(references) + 1)
            ET.SubElement(entries, "User", Id=references[login], Login=login,
                          Name=login, Email=login.split("|")[-1], IsDomainGroup="false", IsSiteAdmin="false",
                          SystemId=user["systemId"], IsDeleted="false", Flags="0")
        attributes.append(dict(common, FileValue=blob["name"], Version=label,
                               ModifiedBy=references[login], TimeLastModified=utc_instant(row["utc"]).removesuffix("+00:00"),
                               FileSize=str(row["bytes"])))

    original_author = attributes[-1]["ModifiedBy"]
    created = attributes[-1]["TimeLastModified"]
    current = ET.SubElement(obj, "File", attributes[0], Author=original_author, TimeCreated=created)
    if len(attributes) > 1:
        history = ET.SubElement(current, "Versions")
        for attrs in reversed(attributes):
            revision = dict(attrs)
            if revision["Version"] != labels[0]:
                revision["Id"] = str(uuid5(UUID(file_id), revision["Version"]))
            ET.SubElement(history, "File", revision, Author=revision["ModifiedBy"],
                          TimeCreated=revision["TimeLastModified"])
    item_id = str(uuid5(UUID(file_id), "list-item"))
    item_object = ET.SubElement(objects, "SPObject", Id=item_id, ObjectType="SPListItem", ParentId=library,
                                ParentWebId=web, ParentWebUrl=target["webPath"], Url=file_url)
    item = ET.SubElement(item_object, "ListItem", Id=item_id, DocId=file_id, IntId=item_number,
                         FileUrl=file_url, DocType="File", ParentFolderId=parent, ParentWebId=web,
                         ParentListId=library, Name=name, DirName=folder_url, Order="100",
                         Version=labels[0], Author=original_author, ModifiedBy=attributes[0]["ModifiedBy"],
                         TimeCreated=created, TimeLastModified=attributes[0]["TimeLastModified"])
    ET.SubElement(item, "Fields")
    if len(attributes) > 1:
        item_versions = ET.SubElement(item, "Versions")
        for attrs in reversed(attributes):
            item_attrs = dict(item.attrib, Version=attrs["Version"], ModifiedBy=attrs["ModifiedBy"],
                              TimeLastModified=attrs["TimeLastModified"])
            version = ET.SubElement(item_versions, "ListItem", item_attrs)
            fields = ET.SubElement(version, "Fields")
            ET.SubElement(fields, "Field", Name="Modified", Type="DateTime", Value=attrs["TimeLastModified"] + "Z")
