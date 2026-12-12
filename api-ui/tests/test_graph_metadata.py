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
