import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from graph_metadata import readers
from source_inventory import GRAPH, SourceGraph


class MetadataTests(unittest.TestCase):
    @patch("graph_metadata.HTTPSConnection")
    def test_only_graph_get_requests_reuse_the_same_connection(self, connect):
        source = SourceGraph.__new__(SourceGraph)
        source.token = "fixture"
        connection = connect.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'{"value":[]}'
        with readers(source) as graph:
            for url in ("https://graph.microsoft.com.evil.example/v1.0/items", "https://example.org"):
                with self.assertRaises(ValueError):
                    graph.metadata(url)
            connect.assert_not_called()
            for _ in range(2):
                self.assertEqual(graph.metadata(GRAPH+"/items"), {"value":[]})
            connect.assert_called_once_with("graph.microsoft.com", timeout=90)
            self.assertEqual(connection.request.call_count, 2)
            self.assertEqual(connection.request.call_args.args, ("GET","/v1.0/items"))
        connection.close.assert_called_once()

    @patch("graph_metadata.HTTPSConnection")
    def test_no_redirect_and_preserve_backoff_or_network_error(self, connect):
        source = SourceGraph.__new__(SourceGraph)
        source.token = "fixture"
        connection = connect.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.headers = {"Retry-After":"42","Location":"https://other.example"}
        with readers(source) as graph:
            for status in (302, 429, 503):
                response.status = status
                with self.assertRaises(HTTPError) as err:
                    graph.metadata(GRAPH+"/items")
                self.assertEqual(err.exception.code, status)
                self.assertEqual(err.exception.headers["Retry-After"],"42")
            response.read.assert_not_called()
            self.assertEqual(connection.request.call_count, 3)
            connection.request.side_effect = TimeoutError()
            with self.assertRaises(URLError):
                graph.metadata(GRAPH+"/items")

    def test_buffered_staging_does_not_download_twice_or_exceed_the_budget(self):
        from source_inventory import inventory
        from test_source_inventory import Source
        from checkpoint import stage_revision
        from unittest.mock import Mock
        source = Source()
        buffer = {"remaining":7, "payloads":{}}
        evidence = inventory(source,"site","library","item",buffer=buffer,expected_etag="same")
        self.assertEqual(buffer["remaining"],0)
        self.assertEqual(list(buffer["payloads"].values()),[b"current"])
        blob, network = Mock(), Mock()
        row = evidence["revisions"][0]
        stage_revision(blob, network, "url", row, {}, payload=b"current")
        network.open.assert_not_called()
        self.assertFalse(blob.upload_blob.call_args.kwargs["overwrite"])
        with self.assertRaises(ValueError):
            stage_revision(blob, network, "url", row, {}, payload=b"changed")
        blob.upload_blob.assert_called_once()
        with self.assertRaises(ValueError):
            inventory(Source(),"site","library","item",expected_etag="old")
