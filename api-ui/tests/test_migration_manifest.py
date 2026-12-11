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
