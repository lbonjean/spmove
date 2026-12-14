import gzip
import json
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError,URLError

from copy_pressure import Pressure
from graph_metadata import readers
from mail_page import PageReader
from source_inventory import GRAPH,SourceGraph


class MailPageTests(TestCase):
    def setUp(self):
        source=SourceGraph.__new__(SourceGraph)
        source.token="private"
        source.pressure=Pressure()
        self.source=source
        self.root=GRAPH+"/drives/d/items/p/children"
        self.page={"value":[{"id":"private"}],"@odata.nextLink":self.root+"?private"}
        self.raw=json.dumps(self.page).encode()
        self.work={}
        connect=patch("graph_metadata.HTTPSConnection")
        self.conn=connect.start().return_value
        self.addCleanup(connect.stop)
        self.response=self.conn.getresponse.return_value.__enter__.return_value
        self.response.status=200
        self.response.length=0
        self.response.headers={}
        self.response.read.return_value=self.raw

    def test_complete_listing_includes_first_and_last_page_without_extra_calls_or_private_data(self):
        with readers(self.source) as graph:
            pages=PageReader(graph,self.work,"mailPages")
            self.response.headers={"Content-Encoding":"GZip"}
            self.response.length=None  # chunked response
            last={"value":[]}
            total=0
            for n in range(1,24):
                page=self.page if n<23 else last
                self.response.read.return_value=gzip.compress(json.dumps(page).encode())
                total+=len(self.response.read.return_value)
                self.assertEqual(pages.metadata(self.root),page)
                headers=self.conn.request.call_args.kwargs["headers"]
                self.assertEqual(headers.get("Accept-Encoding"),"gzip")
            self.assertEqual(self.conn.request.call_count,23)
        stats=self.work["mailPages"]
        self.assertEqual(stats["gzip"]["pages"],23)
        self.assertEqual(stats["gzip"]["items"],22)
        self.assertEqual(stats["gzip"]["wire"],total)
        self.assertEqual(stats["gzip"]["decoded"],22*len(self.raw)+len(json.dumps(last)))
        self.assertGreater(stats["gzip"]["elapsed"],0)
        self.assertNotIn("private",json.dumps(stats))

    def test_server_can_decline_compression_without_repeating_the_page(self):
        with readers(self.source) as graph:
            reader=PageReader(graph,self.work,"mailPages")
            for _ in range(6):
                self.assertEqual(reader.metadata(self.root),self.page)
        self.assertTrue(self.work["mailPages"]["declined"])
        self.assertEqual(sum("Accept-Encoding" in c.kwargs["headers"] for c in self.conn.request.call_args_list),1)
        self.assertEqual(self.conn.request.call_count,6)

    def test_503_reaches_normal_backoff_before_any_decompression(self):
        with readers(self.source) as graph:
            reader=PageReader(graph,self.work,"mailPages")
            self.response.status=503
            self.response.headers={"Content-Encoding":"gzip","Retry-After":"82"}
            with self.assertRaises(HTTPError):
                reader.metadata(self.root)
        self.assertEqual((self.source.pressure.status,self.source.pressure.delay),(503,82))
        self.response.read.assert_not_called()
        self.assertEqual(self.conn.request.call_count,1)

    def test_rejects_bad_framing_large_expansions_or_unexpected_coding_without_an_extra_read(self):
        valid=gzip.compress(self.raw)
        for content,coding in ((valid[:-1],"gzip"),(valid+b"private","gzip"),(valid+valid,"gzip"),
                               (b"private","gzip"),(valid,"br"),(gzip.compress(b" "*2000+b"{}"),"gzip"),
                               (b"x"*2000,"identity"),(gzip.compress(b"not-json"),"gzip")):
            work={}
            with self.subTest(coding=coding),readers(self.source) as graph,patch("mail_page.PAGE_LIMIT",1536):
                self.conn.request.reset_mock()
                reader=PageReader(graph,work,"mailPages")
                self.response.headers={"Content-Encoding":coding}
                self.response.read.return_value=content
                with self.assertRaises(URLError) as error:
                    reader.metadata(self.root)
                self.assertNotIn("private",str(error.exception))
                self.assertEqual(work,{"mailPages":{"invalid":True}})
                self.assertEqual(self.conn.request.call_count,1)
                self.response.headers={}
                self.response.read.return_value=self.raw
                later=PageReader(graph,work,"mailPages")
                for _ in range(2):
                    self.assertEqual(later.metadata(self.root),self.page)
                    self.assertNotIn("Accept-Encoding",self.conn.request.call_args.kwargs["headers"])

    def test_grouped_compression_stays_on_approved_large_mail_listings(self):
        from types import SimpleNamespace
        from dispatch_check import grouped
        rows=[dict(id=str(n),etag="tag",deltaparent="p",parentcount=11867,
                   path=f"private/{n}.EML",versions=[dict(bytes=3)]) for n in range(100)]
        members=[SimpleNamespace(state=dict(sourceitem=r["id"],sourceetag="tag",sourcedrive="d",
                                             trustImport=True)) for r in rows]
        progress=dict(batch=dict(documents=rows),sync=dict(mode="current"),package=self.work)
        response=dict(value=[dict(id=r["id"],eTag="tag",size=3,file={}) for r in rows])
        self.response.headers={"Content-Encoding":"gzip"}
        self.response.read.return_value=gzip.compress(json.dumps(response).encode())
        with readers(self.source) as graph:
            for downloaded,stage in ((True,"postDownloadPages"),(False,"preDispatchPages")):
                self.assertEqual(grouped(graph,members,progress,after_download=downloaded),set(range(100)))
                self.assertEqual(self.work[stage]["gzip"]["items"],100)
                self.assertEqual(self.conn.request.call_args.kwargs["headers"]["Accept-Encoding"],"gzip")
            self.response.headers={}
            self.response.read.return_value=self.raw
            graph.metadata(GRAPH+"/drives/d/items/0?$select=eTag")
            self.assertNotIn("Accept-Encoding",self.conn.request.call_args.kwargs["headers"])
            self.response.read.return_value=json.dumps(response).encode()
            rows[0]["path"]="other.txt"
            self.assertEqual(grouped(graph,members,progress),set(range(100)))
            self.assertNotIn("Accept-Encoding",self.conn.request.call_args.kwargs["headers"])
            for row in rows:
                row["parentcount"]=200
            self.assertEqual(grouped(graph,members,progress),set(range(100)))
            self.assertNotIn("Accept-Encoding",self.conn.request.call_args.kwargs["headers"])
            self.assertEqual(self.conn.request.call_count,5)
        self.assertNotIn("private",json.dumps(self.work))
