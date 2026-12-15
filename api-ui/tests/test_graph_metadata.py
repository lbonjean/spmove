import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from graph_metadata import readers
from source_inventory import GRAPH, SourceGraph


class MetadataTests(unittest.TestCase):
    @patch("graph_metadata.HTTPSConnection")
    def test_disconnect_is_distinguishable_from_http_failure_without_recording_endpoint(self,connect):
        from http.client import RemoteDisconnected
        from source_inventory import MetadataConnectionLost
        source=SourceGraph.__new__(SourceGraph)
        source.token="fixture"
        conn=connect.return_value
        conn.getresponse.side_effect=RemoteDisconnected("private")
        with readers(source) as graph:
            with self.assertRaises(MetadataConnectionLost) as err:
                graph.metadata(GRAPH+"/items/private")
            self.assertNotIn("private",str(err.exception))
            conn.close.assert_called_once()

    @patch("graph_metadata.HTTPSConnection")
    def test_long_content_read_discards_idle_graph_socket_before_postcheck(self,connect):
        source=SourceGraph.__new__(SourceGraph)
        source.token="fixture"
        connection=connect.return_value
        response=connection.getresponse.return_value.__enter__.return_value
        response.status=200
        response.read.return_value=b'{"eTag":"original"}'
        with readers(source) as graph,patch("graph_metadata.monotonic") as clock:
            clock.return_value=1
            graph.metadata(GRAPH+"/items/a/versions")
            clock.return_value=210
            self.assertEqual(graph.metadata(GRAPH+"/items/a"),{"eTag":"original"})
            connection.close.assert_called_once()
            self.assertEqual(connection.request.call_count,2)
            self.assertEqual(connection.request.call_args.args,("GET","/v1.0/items/a"))

    def test_parallel_destination_membership_only_reuses_success_within_delivery(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import Mock
        from graph_metadata import DestinationReads
        from source_inventory import validate_drive
        reads=DestinationReads()
        identity=object()
        lookup=Mock(return_value=[{"id":"drive"}])
        def verify(_):
            graph=SourceGraph.__new__(SourceGraph)
            graph.collection=lookup
            reads.validate(graph,identity,"site","drive")
            validate_drive(graph,"site","drive")
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(verify,range(249)))
        lookup.assert_called_once()
        lookup.return_value=[]
        for user,site,drive in ((object(),"site","drive"),(identity,"other","drive"),(identity,"site","other")):
            graph=SourceGraph.__new__(SourceGraph)
            graph.collection=lookup
            with self.assertRaisesRegex(ValueError,"outside"):
                reads.validate(graph,user,site,drive)
        reads.close()
        with self.assertRaisesRegex(ValueError,"outside"):
            verify(0)
        self.assertEqual(lookup.call_count,5)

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


class DestinationTests(unittest.TestCase):
    @patch("graph_metadata.HTTPSConnection")
    def test_scoped_destination_reads_reuse_after_absence_and_honor_throttle(self, connect):
        from graph_metadata import DestinationReads
        from copy_pressure import Pressure
        from document_import import DocumentImport, ImportFailure
        from unittest.mock import Mock
        from uuid import uuid4
        worker=DocumentImport(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test"),None,Mock())
        worker.guard=Mock()
        pressure=worker.guard.pressure=Pressure()
        reads=pressure.destination_reads=DestinationReads()
        worker.credential.get_token.return_value.token="fixture"
        conn=connect.return_value
        response=conn.getresponse.return_value.__enter__.return_value
        response.headers={"Retry-After":"42"}
        response.will_close=False
        response.read.return_value=b'{"id":"a"}'
        url=GRAPH+"/drives/b/items/a"
        with self.assertRaises(ValueError):
            reads.get("https://example.org/drives/b","fixture",pressure)
        connect.assert_not_called()
        response.status=404
        with self.assertRaises(ImportFailure) as err:
            worker.request("destination-path",url)
        self.assertEqual(err.exception.code,"HTTP404")
        response.status=200
        self.assertEqual(worker.request("destination-item",url),{"id":"a"})
        self.assertEqual(worker.request("plan-folder",url),{"id":"a"})
        from unittest.mock import MagicMock
        worker.http=MagicMock()
        worker.http.open.return_value.__enter__.return_value.status=204
        worker.request("destination-item",url,{"name":"new"},method="PATCH",etag="original")
        worker.http.open.assert_called_once()
        response.status=429
        with self.assertRaises(ImportFailure) as err:
            worker.request("sample-versions",url)
        self.assertEqual(err.exception.retry_after,"42")
        self.assertEqual(pressure.signals,{"destination-info-429":1})
        reads.close()
        conn.close.assert_called_once()
        connect.assert_called_once()
        self.assertEqual(conn.request.call_count,4)
        self.assertTrue(all(c.args==("GET","/v1.0/drives/b/items/a") for c in conn.request.call_args_list))

    @patch("graph_metadata.HTTPSConnection")
    def test_redirect_is_never_followed_and_idle_connections_close(self,connect):
        from graph_metadata import DestinationReads
        from copy_pressure import Pressure
        reads=DestinationReads()
        response=connect.return_value.getresponse.return_value.__enter__.return_value
        response.status=302
        response.headers={"Location":"https://other.example"}
        url=GRAPH+"/drives/b/items/a"
        with self.assertRaises(HTTPError):
            reads.get(url,"fixture",Pressure())
        response.read.assert_not_called()
        connect.return_value.close.assert_called_once()
        response.status=200
        response.will_close=False
        response.read.return_value=b'{}'
        reads.get(url,"fixture",Pressure())
        reads.close()
        self.assertEqual(connect.return_value.close.call_count,2)
        self.assertEqual(connect.return_value.request.call_count,2)

    @patch("graph_metadata.HTTPSConnection")
    def test_publication_source_uses_separate_sockets_and_shared_backoff(self,connect):
        from copy_pressure import Pressure, LocalBackoff
        from graph_metadata import SourceReads, DestinationReads
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        source=SimpleNamespace(token="fixture",pressure=Pressure())
        pool=SourceReads()
        dest=DestinationReads()
        left,right=MagicMock(),MagicMock()
        connect.side_effect=[left,right]
        for conn in (left,right):
            response=conn.getresponse.return_value.__enter__.return_value
            response.headers={}
            response.status=200
            response.read.return_value=b'{"id":"a"}'
            response.will_close=False
        url=GRAPH+"/drives/b/items/a"
        with self.assertRaises(ValueError):
            pool.metadata(source,"https://other.invalid/drives/b/items/a")
        connect.assert_not_called()
        self.assertEqual(pool.metadata(source,url),{"id":"a"})
        dest.get(url,"other",source.pressure)
        response=left.getresponse.return_value.__enter__.return_value
        response.status=429
        response.headers={"Retry-After":"92"}
        with self.assertRaises(HTTPError):
            pool.metadata(source,url)
        with self.assertRaises(LocalBackoff):
            dest.get(url,"other",source.pressure)
        self.assertEqual(source.pressure.signals,{"source-info-429":1})
        self.assertEqual(source.pressure.delay,92)
        self.assertEqual(left.request.call_count,2)
        self.assertEqual(right.request.call_count,1)
        self.assertTrue(all(c.args==("GET","/v1.0/drives/b/items/a") for c in left.request.call_args_list))
        left.close.assert_called_once()
        right.close.assert_called_once()

    @patch("document_import.DocumentImport.request")
    def test_publication_timing_keeps_only_fixed_operation_categories(self,request):
        from library_job import LibraryJob
        worker=LibraryJob.__new__(LibraryJob)
        worker.publication_times={}
        request.return_value={"id":"value"}
        for op in ("destination-path","read-staged-file","publish-new-file","published-revisions","private"):
            self.assertEqual(worker.request(op,"private"),{"id":"value"})
        self.assertEqual(set(worker.publication_times),{"pubpath","pubstage","pubmove","pubversions","pubother"})
        self.assertTrue(all(isinstance(t,int) for t in worker.publication_times.values()))
