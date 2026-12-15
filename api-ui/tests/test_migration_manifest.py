import unittest
from uuid import uuid4
from xml.etree import ElementTree as ET

from migration_manifest import file_manifests


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.target = {key: str(uuid4()) for key in ("webId", "listId", "folderId", "fileId", "rootFolderId")}
        self.target.update(itemNumber=6, relativeFolder="Documents/trial", name="a&b.md", webPath="/sites/testmove",
                           siteUrl="https://example.sharepoint.com/sites/testmove",
                           listPath="/sites/testmove/Documents", folderPath="/sites/testmove/Documents/trial",
                           buildVersion="16.0.0.0", databaseVersion="11552", siteVersion="15")
        self.labels = ["2.0", "1.1", "1.0"]
        self.rows = [dict(label=v, sha256="a"*64, bytes=3, authorId=str(i),
                          utc=f"2026-01-0{3-i}T12:00:00Z") for i, v in enumerate(self.labels)]
        self.staged = {v: dict(sha256="a"*64, bytes=3, snapshot="snapshot", name=f"r{i}.dat")
                       for i, v in enumerate(self.labels)}
        self.users = {v: dict(sourceAuthorId=str(i), systemId="1234567890abcdef", destinationLogin=("mapped", "submitter", "mapped")[i])
                      for i, v in enumerate(self.labels)}

    def build(self):
        return file_manifests(self.target, {"revisions": self.rows}, self.staged, self.users)

    def test_equal_content_keeps_all_revisions_and_resolved_editors(self):
        result = self.build()
        files = ET.fromstring(result["Manifest.xml"]).findall(".//{*}File")
        self.assertEqual([(f.get("Version"), f.get("ModifiedBy")) for f in files],
                         [("2.0", "1"), ("1.0", "1"), ("1.1", "2"), ("2.0", "1")])
        self.assertEqual(files[0].get("Name"), "a&b.md")
        users = ET.fromstring(result["UserGroup.xml"]).findall(".//{*}User")
        self.assertEqual([(user.get("Login"), user.get("SystemId")) for user in users],
                         [("mapped", "1234567890abcdef"), ("submitter", "1234567890abcdef")])

    def test_list_item_history_uses_each_revisions_metadata(self):
        manifest = ET.fromstring(self.build()["Manifest.xml"])
        history = manifest.findall(".//{*}ListItem/{*}Versions/{*}ListItem")
        self.assertEqual([(item.get("Version"), item.get("TimeLastModified"), item.get("ModifiedBy"))
                          for item in history], [("1.0", "2026-01-01T12:00:00", "1"),
                                                ("1.1", "2026-01-02T12:00:00", "2"),
                                                ("2.0", "2026-01-03T12:00:00", "1")])

    def test_refuses_missing_snapshot_or_content_mismatch(self):
        for key in ("sha256", "snapshot"):
            with self.subTest(key=key):
                original = self.staged["1.1"][key]
                self.staged["1.1"][key] = ""
                with self.assertRaises(ValueError):
                    self.build()
                self.staged["1.1"][key] = original

    def test_current_only_package_uses_one_native_revision_and_preserves_audit_values(self):
        row = dict(self.rows[0],label="5.1")
        result = file_manifests(self.target,{"revisions":[row]}, {"5.1":self.staged["2.0"]},
                                {"5.1":self.users["2.0"]}, mode="current")
        files = ET.fromstring(result["Manifest.xml"]).findall(".//{*}File")
        self.assertEqual(len(files),1)
        self.assertEqual(files[0].get("Version"),"1.0")
        self.assertEqual(files[0].get("TimeLastModified"),"2026-01-03T12:00:00")
        self.assertEqual(files[0].get("ModifiedBy"),"1")
        self.assertEqual(row["label"],"5.1")

    def test_package_keeps_document_versions_and_user_references_separate(self):
        from migration_manifest import package_manifests
        other = dict(self.target, name="second.docx", itemNumber=7, fileId=str(uuid4()))
        staged = {k:dict(v, name="second-" + v["name"]) for k,v in self.staged.items()}
        users = {k:dict(v, destinationLogin="another") for k,v in self.users.items()}
        first = (self.target, {"revisions":self.rows}, self.staged, self.users)
        second = (other, {"revisions":self.rows}, staged, users)
        result = package_manifests([first,second])
        manifest = ET.fromstring(result["Manifest.xml"])
        self.assertEqual(len(manifest.findall(".//{*}Folder")), 1)
        files = manifest.findall("./{*}SPObject/{*}File")
        self.assertEqual([(e.get("Name"),e.get("ModifiedBy")) for e in files],
                         [("a&b.md","1"),("second.docx","3")])
        self.assertEqual(len(manifest.findall(".//{*}File")),8)
        self.assertEqual(len(ET.fromstring(result["UserGroup.xml"]).findall(".//{*}User")),3)
        for changes in (dict(name="A&B.MD"),dict(folderId=str(uuid4())),dict(itemNumber=6),
                        dict(fileId=self.target["fileId"])):
            with self.assertRaises(ValueError):
                package_manifests([first,(dict(other,**changes),*second[1:])])
        with self.assertRaises(ValueError):
            package_manifests([first,(other,second[1],self.staged,users)])

    def test_legacy_order_changes_only_the_order_of_complete_file_and_item_pairs(self):
        from migration_manifest import package_manifests
        documents=[]
        for i in range(249):
            target=dict(self.target,itemNumber=500+i,fileId=str(uuid4()),name=f"file-{i}.txt")
            staged={"2.0":dict(self.staged["2.0"],name=f"r{i}.dat")}
            users={"2.0":dict(self.users["2.0"],destinationLogin=f"member-{i%3}")}
            documents.append((target,{"revisions":self.rows[:1]},staged,users))
        original=package_manifests(documents,mode="current")
        for doc in documents:
            doc[0]["highestFirst"]=True
        changed=package_manifests(documents,mode="current")
        self.assertEqual(changed,package_manifests(documents,mode="current"))
        before=ET.fromstring(original.pop("Manifest.xml"))
        after=ET.fromstring(changed.pop("Manifest.xml"))
        self.assertEqual(original,changed)
        self.assertEqual(len(after),499)
        self.assertEqual([ET.tostring(o) for o in after],
                         [ET.tostring(o) for o in before[:1]+before[-2:]+before[1:-2]])
        self.assertEqual(after[1][0].get("ListItemIntId"),"748")
        self.assertEqual(after[2][0].get("IntId"),"748")
        self.assertEqual(documents[0][0]["itemNumber"],500)
        for invalid in (documents[:12],documents[::-1]):
            with self.assertRaisesRegex(ValueError,"Invalid manifest order"):
                package_manifests(invalid,mode="current")
