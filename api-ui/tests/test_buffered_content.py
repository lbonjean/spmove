import io
from http.client import RemoteDisconnected
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError

import buffered_content
import download_check
from source_inventory import GRAPH, RevisionSizeMismatch, SourceGraph


HOST = "tenant.sharepoint.com"
SITE = HOST + ",site,web"
BASE = GRAPH + "/drives/drive/items/"
LINK = "https://" + HOST + "/sites/source/download?ticket=temporary"


class Response(io.BytesIO):
    def __init__(self, status, body=b"", location=None, close=False):
        super().__init__(body)
        self.status = status
        self.headers = {"Location": location} if location else {}
        self.will_close = close

    def isclosed(self):
        return self.tell() == len(self.getvalue())


class BufferedContentTests(unittest.TestCase):
    def setUp(self):
        self.source = SourceGraph.__new__(SourceGraph)
        self.source.side = "source"
        self.source.token = "fixture"
        self.source._validated_drive = (SITE, "drive")
        self.source.pressure = Mock()
        self.source.open = Mock(return_value=io.BytesIO(b"abc"))
        self.package = SimpleNamespace(
            state=dict(sourcesite=SITE, sourcedrive="drive", trustImport=True, versionmode="current"),
            job_owner=SimpleNamespace(state=dict(sync="current")), progress=dict(package={}))
        self.scanned = {str(i):dict(id=str(i), etag="tag", versions=[dict(bytes=3)])
                        for i in range(249)}
        self.url = BASE + "0/content"
        self.graph = Mock()
        self.site = Mock()
        connect = patch("buffered_content.HTTPSConnection", side_effect=[self.graph, self.site])
        self.connect = connect.start()
        self.addCleanup(connect.stop)

    def session(self):
        return buffered_content.readers(self.package, self.source, set(self.scanned), self.scanned)

    def test_real_http_parser_reuses_fixed_length_and_chunked_response_connections(self):
        from http.client import HTTPConnection
        opened=[]
        def simulated(host,**kwargs):
            connection=HTTPConnection(host)
            connection.connect=Mock(side_effect=AssertionError("unexpected network reconnect"))
            sock=connection.sock=Mock()
            opened.append(sock)
            def response(*args,**kwargs):
                if host=="graph.microsoft.com":
                    return io.BytesIO(b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\nLocation: "+
                                      LINK.encode("ascii")+b"\r\n\r\n")
                return io.BytesIO(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n")
            sock.makefile.side_effect=response
            return connection
        self.connect.side_effect=simulated
        with self.session() as bind:
            reader=bind(self.source)
            for key in ("0","1","2"):
                with reader.open(BASE+key+"/content") as body:
                    self.assertEqual(body.read(),b"abc")
        self.assertEqual(len(opened),2)
        for sock in opened:
            self.assertEqual(sock.sendall.call_count,3)
            sock.close.assert_called_once()
        for request in opened[1].sendall.call_args_list:
            self.assertNotIn(b"Authorization",request.args[0])

    def test_249_fresh_redirects_two_bound_sockets_no_shared_credentials(self):
        self.graph.getresponse.side_effect = [Response(302,location=LINK+key) for key in self.scanned]
        self.site.getresponse.side_effect = [Response(200,b"abc") for _ in self.scanned]
        with self.session() as bind:
            reader = bind(self.source)
            for key in self.scanned:
                with reader.open(BASE+key+"/content") as body:
                    self.assertEqual(body.read(), b"abc")
            self.assertEqual(self.connect.call_count, 2)
            self.assertEqual([v.args[0] for v in self.connect.call_args_list], ["graph.microsoft.com", HOST])
            self.assertEqual(self.graph.request.call_args_list, [
                call("GET", "/v1.0/drives/drive/items/"+key+"/content",
                     headers={"Authorization":"Bearer fixture","User-Agent":"NONISV|Lubon|SPMove/0.1"}) for key in self.scanned])
            self.assertEqual(self.site.request.call_args_list, [
                call("GET", "/sites/source/download?ticket=temporary"+key,
                     headers={"User-Agent":"NONISV|Lubon|SPMove/0.1"}) for key in self.scanned])
        self.graph.close.assert_called_once()
        self.site.close.assert_called_once()
        self.assertEqual(self.package.progress["package"], dict(transfers=dict(graph=248,site=248,redirected=249)))
        self.source.open.assert_not_called()

    def test_other_download_hosts_keep_original_opener_outside_pool(self):
        self.graph.getresponse.return_value = Response(302,location=LINK.replace(HOST, "other.sharepoint.com"))
        with self.session() as bind:
            reader = bind(self.source)
            reader.open(self.url)
            reader.open(BASE+"2/content")
        self.source.open.assert_has_calls([call(self.url), call(BASE+"2/content")])
        self.assertEqual(self.connect.call_count, 1)
        self.site.request.assert_not_called()

    def test_second_redirect_never_forwards_a_signed_url_from_the_pool(self):
        self.graph.getresponse.return_value = Response(302,location=LINK)
        self.site.getresponse.return_value = Response(302,location="https://other.invalid/private")
        with self.session() as bind:
            bind(self.source).open(self.url)
        self.source.open.assert_called_once_with(self.url)
        self.assertEqual(self.connect.call_count, 2)

    def test_rejects_unassigned_paths_and_malformed_redirects(self):
        bad = ["http://"+HOST+"/x", "https://name@"+HOST+"/x", LINK+"#f", LINK+"\nX",
               "https://"+HOST+"//other.invalid/path", "https://[", "https://"+HOST+"/a\\b", ""]
        self.graph.getresponse.side_effect = [Response(302,location=value) for value in bad]
        with self.session() as bind:
            reader = bind(self.source)
            for url in (BASE+"0/versions/1.0/content", self.url+"?extra", LINK, BASE+"999/content"):
                with self.assertRaisesRegex(ValueError,"Unexpected buffered item"):
                    reader.open(url)
            self.graph.request.assert_not_called()
            for _ in bad:
                with self.assertRaisesRegex(ValueError, "Invalid content redirect"):
                    reader.open(self.url)
        self.assertEqual(self.connect.call_count, 1)
        self.source.open.assert_not_called()

    def test_http_failure_preserves_cooldown_without_location_or_body(self):
        self.graph.getresponse.return_value = Response(302,location=LINK)
        failed = Response(429,b"private",location=LINK)
        failed.headers.update({"Retry-After":"120","Request-ID":"private"})
        self.site.getresponse.return_value = failed
        with self.session() as bind, self.assertRaises(HTTPError) as err:
            bind(self.source).open(self.url)
        self.assertEqual(err.exception.headers,{"Retry-After":"120"})
        self.assertEqual(err.exception.code,429)
        self.assertNotIn("ticket",str(err.exception))
        self.source.pressure.observe.assert_called_with(429,failed.headers,"source-content")
        self.source.open.assert_not_called()
        self.site.request.assert_called_once()
        self.site.close.assert_called_once()

    def test_connection_lost_without_response_replaces_only_a_reused_socket_once(self):
        self.graph.getresponse.side_effect = [Response(200,b"abc"),RemoteDisconnected("private")]
        self.site.getresponse.side_effect = RemoteDisconnected("private")
        with self.session() as bind:
            reader = bind(self.source)
            self.assertEqual(reader.open(self.url).read(), b"abc")
            with self.assertRaises(URLError) as err:
                reader.open(BASE+"1/content")
        self.assertNotIn("private", str(err.exception))
        self.assertEqual(self.connect.call_count,2)
        self.assertTrue(all(c.args[0]=="graph.microsoft.com" for c in self.connect.call_args_list))
        self.source.open.assert_not_called()

    def test_connection_close_and_idle_timeout_prevent_reuse(self):
        for close in (False,True):
            with self.subTest(close=close):
                first,second = Mock(),Mock()
                self.connect.side_effect = [first,second]
                first.getresponse.return_value = Response(200,b"abc",close=close)
                second.getresponse.return_value = Response(200,b"abc")
                with self.session() as bind, patch("buffered_content.monotonic") as clock:
                    reader = bind(self.source)
                    clock.return_value=5
                    reader.open(self.url)
                    clock.return_value=6 if close else 27
                    reader.open(BASE+"1/content")
                first.close.assert_called_once()
                second.close.assert_called_once()

    def test_bound_read_preserves_revision_size_and_identity_checks(self):
        self.source.collection = Mock(return_value=[
            dict(id="1.0",size=3,lastModifiedBy=dict(user=dict(id="author")),
                 lastModifiedDateTime="2026-01-02T03:04:05Z")])
        self.graph.getresponse.side_effect = [Response(200,b"abc"),Response(200,b"ab"),Response(200,b"x"*100000)]
        child=SimpleNamespace(state=dict(self.package.state,sourceitem="0",sourceetag="tag"),
                              buffer=dict(remaining=32768,payloads={}))
        with self.session() as bind:
            reader=bind(self.source)
            got=download_check.read(child,reader,self.scanned["0"])
            self.assertEqual(got["revisions"][0]["authorId"], "author")
            self.assertEqual(child.buffer["payloads"],{self.url:b"abc"})
            for _ in range(2):
                child.buffer["payloads"].clear()
                with self.assertRaises(RevisionSizeMismatch):
                    download_check.read(child,reader,self.scanned["0"])
                self.assertEqual(child.buffer["payloads"],{})

    def test_ineligible_readers_never_open_connections(self):
        for key,value in (("trustImport",False),("versionmode","history"),("sourcedrive","elsewhere"),
                          ("sourcesite","evil.invalid,site,web")):
            with patch.dict(self.package.state,{key:value}),self.session() as bind:
                self.assertIsNone(bind)
        self.source.side="destination"
        with self.session() as bind:
            self.assertIsNone(bind)
        self.source.side="source"
        self.scanned={"0":self.scanned["0"]}
        with self.session() as bind:
            self.assertIsNone(bind)
        self.connect.assert_not_called()
