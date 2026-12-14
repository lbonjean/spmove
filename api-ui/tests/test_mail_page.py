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

    def test_only_interior_pairs_use_negotiation_without_extra_calls_or_private_data(self):
        with readers(self.source) as graph:
            pages=PageReader(graph,self.work,23)
            for n in range(1,24):
                want=n in range(2,22,2)
                self.response.headers={"Content-Encoding":"GZip"} if want else {}
                self.response.read.return_value=gzip.compress(self.raw) if want else self.raw
                self.assertEqual(pages.metadata(self.root),self.page)
                headers=self.conn.request.call_args.kwargs["headers"]
                self.assertEqual(headers.get("Accept-Encoding"),"gzip" if want else None)
            self.assertEqual(self.conn.request.call_count,23)
        stats=self.work["mailPages"]
        for kind in ("gzip","identity"):
            self.assertEqual(stats[kind]["pages"],10)
            self.assertEqual(stats[kind]["decoded"],10*len(self.raw))
            self.assertGreater(stats[kind]["elapsed"],0)
        self.assertNotIn("private",json.dumps(stats))

    def test_server_can_decline_compression_without_repeating_the_page(self):
        with readers(self.source) as graph:
            reader=PageReader(graph,self.work,12)
            for _ in range(6):
                self.assertEqual(reader.metadata(self.root),self.page)
        self.assertTrue(self.work["mailPages"]["declined"])
        self.assertEqual(sum("Accept-Encoding" in c.kwargs["headers"] for c in self.conn.request.call_args_list),1)
        self.assertEqual(self.conn.request.call_count,6)

    def test_503_reaches_normal_backoff_before_any_decompression(self):
        with readers(self.source) as graph:
            reader=PageReader(graph,self.work,12)
            reader.metadata(self.root)
            self.response.status=503
            self.response.headers={"Content-Encoding":"gzip","Retry-After":"82"}
            with self.assertRaises(HTTPError):
                reader.metadata(self.root)
        self.assertEqual((self.source.pressure.status,self.source.pressure.delay),(503,82))
        self.assertEqual(self.response.read.call_count,1)
        self.assertEqual(self.conn.request.call_count,2)

    def test_rejects_bad_framing_large_expansions_or_unexpected_coding_without_an_extra_read(self):
        valid=gzip.compress(self.raw)
        for content,coding in ((valid[:-1],"gzip"),(valid+b"private","gzip"),(valid+valid,"gzip"),
                               (b"private","gzip"),(valid,"br"),(gzip.compress(b" "*2000+b"{}"),"gzip"),
                               (b"x"*2000,"identity"),(gzip.compress(b"not-json"),"gzip")):
            work={}
            with self.subTest(coding=coding),readers(self.source) as graph,patch("mail_page.PAGE_LIMIT",1536):
                self.conn.request.reset_mock()
                self.response.headers={}
                self.response.read.return_value=self.raw
                reader=PageReader(graph,work,12)
                reader.metadata(self.root)
                self.response.headers={"Content-Encoding":coding}
                self.response.read.return_value=content
                with self.assertRaises(URLError) as error:
                    reader.metadata(self.root)
                self.assertNotIn("private",str(error.exception))
                self.assertEqual(work,{"mailPages":{"invalid":True}})
                self.assertEqual(self.conn.request.call_count,2)
                self.response.headers={}
                self.response.read.return_value=self.raw
                later=PageReader(graph,work,12)
                for _ in range(2):
                    self.assertEqual(later.metadata(self.root),self.page)
                    self.assertNotIn("Accept-Encoding",self.conn.request.call_args.kwargs["headers"])
