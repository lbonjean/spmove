import hashlib
import io
import unittest

from source_inventory import inventory, utc_instant, locate_document


class Source:
    def __init__(self):
        self.payloads = {"/content": b"current", "/versions/1.1/content": b"draft",
                         "/versions/1.0/content": b"first"}
        self.etags = iter(["same", "same"])

    def collection(self, url):
        if "/drives?" in url:
            return [{"id": "library"}]
        return [{"id": label, "size": size, "lastModifiedBy": {"user": {"id": author}},
                 "lastModifiedDateTime": "2026-03-01T10:00:00+01:00"}
                for label, size, author in [("2.0", 7, "alice"), ("1.1", 5, "bob"),
                                            ("1.0", 5, "alice")]]

    def open(self, url):
        return io.BytesIO(self.payloads[url.split("/items/item")[1]])

    def metadata(self, url):
        return {"eTag": next(self.etags), "file": {}, "size": 7}


class InventoryTests(unittest.TestCase):
    def test_only_disconnected_large_postcheck_can_repeat_without_restreaming(self):
        from unittest.mock import Mock
        from urllib.error import HTTPError
        from source_inventory import MetadataConnectionLost
        data=b"a"*(4*1024*1024+1)
        row=dict(id="item",etag="same",versions=[dict(bytes=len(data))])
        item=dict(id="item",eTag="same",file={},size=len(data))
        lost=MetadataConnectionLost("disconnected")
        for responses,error in (([lost,item],None),([lost,dict(item,eTag="other")],ValueError),
                                ([lost,lost],MetadataConnectionLost),
                                ([HTTPError("private",429,"",{},None)],HTTPError)):
            graph=Source()
            graph.collection=Mock(side_effect=[[dict(id="library")],
                [dict(id="1.0",size=len(data),lastModifiedBy=dict(user=dict(id="user")),
                      lastModifiedDateTime="2026-03-01T10:00:00Z")]])
            graph.open=Mock(return_value=io.BytesIO(data))
            graph.metadata=Mock(side_effect=responses)
            blocks=Mock()
            def read():
                return inventory(graph,"site","library","item","current",current_blocks=blocks,
                                 scanned=row,expected_etag="same",trust_import=True)
            if error:
                with self.assertRaises(error):
                    read()
                blocks.finish.assert_not_called()
            else:
                self.assertEqual(read()["revisions"][0]["bytes"],len(data))
                blocks.finish.assert_called_once()
            self.assertEqual(graph.metadata.call_count,len(responses))
            graph.open.assert_called_once()

    def test_transfer_readers_share_only_verified_tls_configuration(self):
        import ssl
        from urllib.request import HTTPSHandler,Request
        from source_inventory import DownloadRedirect,transfer_opener
        first,second=transfer_opener(),transfer_opener()
        def handler(opener,cls):
            found=[h for h in opener.handlers if isinstance(h,cls)]
            self.assertEqual(len(found),1)
            return found[0]
        a,b=handler(first,HTTPSHandler),handler(second,HTTPSHandler)
        self.assertIsNot(a,b)
        self.assertIs(a._context,b._context)
        self.assertTrue(a._context.check_hostname)
        self.assertEqual(a._context.verify_mode,ssl.CERT_REQUIRED)
        redirect=handler(first,DownloadRedirect)
        self.assertIsNot(redirect,handler(second,DownloadRedirect))
        req=Request("https://graph.microsoft.com/file",headers={"Authorization":"fixture"})
        forwarded=redirect.redirect_request(req,None,302,"",{},"https://other.invalid/file")
        self.assertFalse(forwarded.has_header("Authorization"))
        with self.assertRaises(ValueError):
            redirect.redirect_request(req,None,302,"",{},"http://other.invalid/file")

    def test_known_size_mismatch_never_requests_content(self):
        from unittest.mock import Mock
        graph=Source()
        graph.open=Mock()
        with self.assertRaisesRegex(ValueError,"Revision size changed") as mismatch:
            inventory(graph,"site","library","item",mode="current",expected_etag="same",
                      scanned=dict(id="item",etag="same",versions=[dict(bytes=3)]))
        self.assertEqual(mismatch.exception.observation,"version-list")
        graph.open.assert_not_called()

    def test_distinguish_content_length_from_version_metadata_before_staging(self):
        from source_inventory import RevisionSizeMismatch
        for data in (b"short",b"much longer"):
            graph=Source()
            graph.payloads["/content"]=data
            with self.assertRaises(RevisionSizeMismatch) as mismatch:
                inventory(graph,"site","library","item",mode="current")
            self.assertEqual(mismatch.exception.observation,"content")

    def test_staged_path_lookup_preserves_full_history_hashing_and_live_postcheck(self):
        from unittest.mock import Mock
        item=dict(id="item",file={},size=7,eTag="same")
        source=Source()
        with self.assertRaisesRegex(ValueError,"Invalid staged"):
            inventory(source,"site","library","item",staged_item=item)
        source.side="destination"
        source.metadata=Mock(return_value=item)
        result=inventory(source,"site","library","item",staged_item=item)
        self.assertEqual([r["sha256"] for r in result["revisions"]],
                         [hashlib.sha256(b).hexdigest() for b in source.payloads.values()])
        source.metadata.assert_called_once()
        for change in (dict(id="other"),dict(eTag="changed"),dict(size=8)):
            source.metadata.return_value=dict(item,**change)
            with self.assertRaisesRegex(ValueError,"changed"):
                inventory(source,"site","library","item",staged_item=item)

    def test_current_only_reads_no_historical_payload(self):
        source = Source()
        source.payloads = {"/content":b"current"}
        result = inventory(source,"site","library","item",mode="current")
        self.assertEqual([r["label"] for r in result["revisions"]],["2.0"])
    def test_hashes_current_and_historical_versions(self):
        rows = inventory(Source(), "site", "library", "item")["revisions"]
        for row, label, content, author in zip(rows, ["2.0", "1.1", "1.0"],
                                               [b"current", b"draft", b"first"],
                                               ["alice", "bob", "alice"], strict=True):
            self.assertEqual(row, {"label": label, "bytes": len(content), "authorId": author,
                                   "utc": "2026-03-01T09:00:00+00:00",
                                   "sha256": hashlib.sha256(content).hexdigest()})

    def test_rejects_source_change_during_read(self):
        graph = Source()
        graph.etags = iter(["before", "after"])
        with self.assertRaisesRegex(ValueError, "changed"):
            inventory(graph, "site", "library", "item")

    def test_rejects_foreign_library(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            inventory(Source(), "site", "other", "item")

    def test_fractional_seconds_survive_utc_conversion(self):
        self.assertEqual(utc_instant("2026-03-01T10:00:00.1234567+01:00"),
                         "2026-03-01T09:00:00.1234567+00:00")

    def test_document_url_is_resolved_only_in_configured_drive(self):
        class Libraries:
            def collection(self, url):
                return [{"id": "lib", "webUrl": "https://example.test/Shared%20Documents"}]

            def metadata(self, url):
                if not url.endswith("/drives/lib/root:/folder/A%23B.docx?$select=id,file"):
                    raise AssertionError("Unexpected document path")
                return {"id": "doc", "file": {}}

        graph = Libraries()
        self.assertEqual(locate_document(graph, "site", "https://example.test/Shared%20Documents/folder/A%23B.docx"),
                         ("lib", "doc"))
        self.assertEqual(locate_document(graph, "site", "https://example.test/SHARED%20documents/folder/A%23B.docx"),
                         ("lib", "doc"))
        with self.assertRaises(ValueError):
            locate_document(graph, "site", "https://other.test/Shared%20Documents/folder/A%23B.docx")

    def test_exact_filename_lookup_detects_duplicate_in_nested_folder(self):
        from source_inventory import find_document

        class Tree:
            def collection(self, url):
                if "/drives?" in url:
                    return [{"id": "lib"}]
                if "/root/" in url:
                    return [{"name": "nested", "id": "folder", "folder": {}},
                            {"name": "testfile001.md", "id": "first", "file": {}}]
                return [{"name": "testfile001.md", "id": "second", "file": {}}]

        with self.assertRaisesRegex(ValueError, "Multiple source"):
            find_document(Tree(), "site", "testfile001.md")

    def test_drive_membership_is_scoped_to_one_client_site_and_drive(self):
        from source_inventory import SourceGraph
        class Client(Source, SourceGraph):
            checks = 0

            def collection(self, url):
                if "/drives?" in url:
                    self.checks += 1
                return super().collection(url)

        client = Client()
        client.etags = iter(["same"] * 6)
        for site in ("site", "site", "different"):
            inventory(client, site, "library", "item", mode="current")
        self.assertEqual(client.checks, 2)
        with self.assertRaisesRegex(ValueError, "outside"):
            inventory(client, "different", "foreign", "item")
        self.assertEqual(client.checks, 3)

    def test_package_readers_inherit_only_exact_validated_drive_for_same_identity(self):
        from unittest.mock import Mock
        from source_inventory import SourceGraph, validate_drive
        source=SourceGraph.__new__(SourceGraph)
        source.token="fixture"
        source.collection=Mock(return_value=[{"id":"library"}])
        validate_drive(source,"site","library")
        for _ in range(249):
            reader=source.independent_reader()
            reader.collection=Mock(return_value=[])
            validate_drive(reader,"site","library")
            reader.collection.assert_not_called()
        source.collection.assert_called_once()
        with self.assertRaisesRegex(ValueError,"outside"):
            validate_drive(reader,"another","library")
        with self.assertRaisesRegex(ValueError,"outside"):
            validate_drive(reader,"site","another")
        self.assertEqual(reader.collection.call_count,2)


class FrozenCurrentTests(unittest.TestCase):
    def test_scanned_row_avoids_one_get_and_keeps_fresh_post_download_validation(self):
        from unittest.mock import Mock
        row=dict(id="item",etag="same",versions=[{"bytes":7}])
        source=Source()
        current=dict(id="item",file={},size=7,eTag="same")
        source.metadata=Mock(return_value=current)
        result=inventory(source,"site","library","item","current",expected_etag="same",scanned=row)
        self.assertEqual(result["revisions"][0]["sha256"],hashlib.sha256(b"current").hexdigest())
        source.metadata.assert_called_once()
        for change in (dict(eTag="new"),dict(size=8),dict(id="other")):
            source.metadata.return_value=dict(current,**change)
            with self.assertRaisesRegex(ValueError,"changed"):
                inventory(source,"site","library","item","current",expected_etag="same",scanned=row)
        for mode,tag in (("current","new"),("history","same"),("current",None)):
            with self.assertRaisesRegex(ValueError,"Invalid scanned"):
                inventory(source,"site","library","item",mode,expected_etag=tag,scanned=row)


class VersionPageTests(unittest.TestCase):
    def test_literal_drive_separator_is_bound_to_the_same_item_and_cursor(self):
        from unittest.mock import Mock
        from source_inventory import SourceGraph, GRAPH
        graph=SourceGraph.__new__(SourceGraph)
        root=GRAPH+"/drives/b%21drive/items/id%21x/versions"
        literal=root.replace("b%21","b!")+"?page=2"
        first={"value":[{"id":"2.0"}],"@odata.nextLink":literal}
        graph.metadata=Mock(side_effect=[first,{"value":[{"id":"1.0"}]}])
        self.assertEqual([x["id"] for x in graph.collection(root)],["2.0","1.0"])
        graph.metadata.assert_called_with(literal)
        for bad in (literal.replace("id%21","id!"),literal.replace("b!","c!"),
                    literal.replace("/versions","/content"),literal+"\r\n"):
            graph.metadata=Mock(return_value=dict(first,**{"@odata.nextLink":bad}))
            with self.assertRaisesRegex(ValueError,"IncompleteEnumeration"):
                list(graph.collection(root))
            graph.metadata.assert_called_once()
        graph.metadata=Mock(side_effect=[first,dict(first,**{"@odata.nextLink":root+"?page=2"})])
        with self.assertRaisesRegex(ValueError,"IncompleteEnumeration"):
            list(graph.collection(root))
        self.assertEqual(graph.metadata.call_count,2)

    def test_version_readback_rejects_foreign_truncated_or_repeated_continuations(self):
        from unittest.mock import Mock
        from source_inventory import SourceGraph, GRAPH
        graph=SourceGraph.__new__(SourceGraph)
        root=GRAPH+"/drives/library/items/file/versions"
        for link in (None,"",False,root+"?",root+"?page=2#fragment",root.replace("file","other")+"?page=2",
                     "https://example.invalid/versions?page=2",root+"?page=2"):
            graph.metadata=Mock(return_value={"value":[{"id":"1.0"}],"@odata.nextLink":link})
            with self.assertRaisesRegex(ValueError,"IncompleteEnumeration"):
                list(graph.collection(root))
            self.assertEqual(graph.metadata.call_count,2 if link==root+"?page=2" else 1)
