from io import BytesIO
from http.client import IncompleteRead,RemoteDisconnected
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib.error import HTTPError

import source_ranges as ranges
from source_inventory import DownloadRedirect,GRAPH,RevisionSizeMismatch,SourceGraph,inventory


def reply(data,status=206,**headers):
    response=BytesIO(data)
    response.status=status
    response.headers={"Content-Length":str(len(data)),**headers}
    return response


class RangeTests(TestCase):
    def setUp(self):
        backoff=patch.object(ranges,"sleep")
        self.backoff=backoff.start()
        self.addCleanup(backoff.stop)
        scale=patch.multiple(ranges,MIB=1,MIN_SIZE=12,SPAN=8)
        scale.start()
        self.addCleanup(scale.stop)
        self.site="tenant.sharepoint.com,site,web"
        self.url=GRAPH+"/drives/d%21/items/file/content"
        self.graph=SourceGraph.__new__(SourceGraph)
        self.graph.token="fixture"
        self.graph.side="source"
        self.graph._validated_drive=(self.site,"d!")
        self.graph.http=Mock()
        self.graph.collection=Mock(return_value=[dict(id="1.0",size=19,
            lastModifiedBy=dict(user=dict(id="author")),lastModifiedDateTime="2026-03-01T10:00:00Z")])
        self.graph.metadata=Mock(return_value=dict(file={},eTag="same",size=19,id="file"))
        self.blocks=Mock()
        self.content=bytearray()
        self.blocks.write.side_effect=self.content.extend
        self.payload=b"abcdefghijklmno1234"

    def parts(self):
        return [reply(self.payload[first:last+1],**{"Content-Range":f"bytes {first}-{last}/19"})
                for first,last in [(0,7),(8,15),(16,18)]]

    def scoped_parts(self):
        parts=self.parts()
        parts[0].url="https://tenant.sharepoint.com/sites/source/_layouts/15/download.aspx?tempauth=temporary"
        return parts

    @patch("range_connection.HTTPSConnection")
    def test_scoped_socket_only_sends_ranges_for_the_assigned_file(self,connect):
        first,second,third=self.scoped_parts()
        self.graph.http.open.side_effect=[first]
        sock=connect.return_value
        sock.getresponse.side_effect=[second,third]
        recorded=self.read()
        self.assertEqual(self.payload,self.content)
        self.graph.http.open.assert_called_once()
        self.assertEqual(connect.call_args.args,("tenant.sharepoint.com",))
        self.assertEqual([c.kwargs["headers"] for c in sock.request.call_args_list],
                         [{"Range":value,"User-Agent":"NONISV|Lubon|SPMove/0.1"}
                          for value in ("bytes=8-15","bytes=16-18")])
        self.assertTrue(all(c.args==("GET",first.url.split(".com")[1]) for c in sock.request.call_args_list))
        self.assertEqual(self.blocks.direct_ranges,2)
        self.assertEqual(self.blocks.reused_ranges,1)
        self.assertNotIn("tempauth",str(recorded))
        self.assertNotIn("fixture",str(sock.request.call_args_list))
        sock.close.assert_called_once()

    @patch("range_connection.HTTPSConnection")
    def test_unknown_paths_never_receive_another_request(self,connect):
        for bad in ("http://tenant.sharepoint.com/_layouts/15/download.aspx?t=1",
                    "https://tenant.sharepoint.com.invalid/_layouts/15/download.aspx?t=1",
                    "https://tenant.sharepoint.com@evil.invalid/_layouts/15/download.aspx?t=1",
                    "https://tenant.sharepoint.com/../_layouts/15/download.aspx?t=1",
                    "https://tenant.sharepoint.com/_layouts/15/download.aspx?t=1#fragment",
                    "https://tenant.sharepoint.com/api/other"):
            self.content.clear()
            parts=self.parts()
            parts[0].url=bad
            self.graph.http.open.side_effect=parts
            self.read()
            self.assertEqual(self.content,self.payload)
        connect.assert_not_called()

    @patch("range_connection.HTTPSConnection")
    def test_reset_drops_the_location_and_returns_to_graph_at_the_same_byte(self,connect):
        parts=self.scoped_parts()
        self.graph.http.open.side_effect=parts
        connect.return_value.getresponse.side_effect=RemoteDisconnected("private")
        self.read()
        self.assertEqual(self.content,self.payload)
        self.assertEqual(self.blocks.source_responses,4)
        self.assertEqual([c.args[0]._content_interval[1:] for c in self.graph.http.open.call_args_list],
                         [(0,7),(8,15),(16,18)])
        connect.return_value.close.assert_called_once()
        self.backoff.assert_called_once()

    @patch("range_connection.HTTPSConnection")
    def test_direct_range_rejection_is_neither_followed_nor_retried(self,connect):
        for code in (302,403,429,503):
            with self.subTest(code=code):
                sock=connect.return_value
                sock.reset_mock()
                self.graph.pressure=Mock(low=False,status=0)
                self.graph.http.open.reset_mock()
                self.graph.http.open.side_effect=[self.scoped_parts()[0]]
                failed=reply(b"private",code,Location="https://invalid/private",**{"Retry-After":"120"})
                sock.getresponse.return_value=failed
                with self.assertRaises(RevisionSizeMismatch if code==302 else HTTPError) as caught:
                    self.read()
                self.graph.pressure.observe.assert_called_with(code,failed.headers,"source-content")
                if code!=302:
                    self.assertEqual(caught.exception.headers,{"Retry-After":"120"})
                self.assertNotIn("private",str(caught.exception))
                self.assertNotIn("tempauth",str(caught.exception))
                self.assertTrue(failed.closed)
                self.graph.http.open.assert_called_once()
                sock.request.assert_called_once()
                self.backoff.assert_not_called()
                self.blocks.finish.assert_not_called()

    @patch("range_connection.HTTPSConnection")
    def test_location_is_scoped_to_one_url_and_expires_before_reuse(self,connect):
        from range_connection import RangeConnection
        reader=RangeConnection(self.graph,self.url,"tenant.sharepoint.com",Mock())
        self.graph.http.open.side_effect=self.scoped_parts()
        with reader.open(self.url,interval=(0,7)):
            self.assertTrue(reader.path)
        with self.assertRaises(ValueError):
            reader.open(self.url.replace("file","other"),interval=(8,15))
        with patch("range_connection.monotonic",return_value=reader.expiry):
            with reader.open(self.url,interval=(8,15)):
                self.assertIsNone(reader.path)
        self.assertEqual(self.graph.http.open.call_count,2)
        connect.assert_not_called()

    def read(self,trust=True):
        return inventory(self.graph,self.site,"d!","file",mode="current",trust_import=trust,
                         expected_etag="same",current_blocks=self.blocks)

    def test_graph_receives_no_range_and_only_validated_redirect_receives_interval(self):
        self.graph.open(self.url,interval=(8,15))
        request=self.graph.http.open.call_args.args[0]
        self.assertTrue(request.has_header("Authorization"))
        self.assertFalse(request.has_header("Range"))
        handler=DownloadRedirect()
        sent=handler.redirect_request(request,None,302,"",{},"https://tenant.sharepoint.com/file")
        self.assertEqual(sent.get_header("Range"),"bytes=8-15")
        self.assertFalse(sent.has_header("Authorization"))
        for redirected in ("https://other.sharepoint.com/x","https://user@tenant.sharepoint.com/x",
                           "http://tenant.sharepoint.com/x","https://tenant.sharepoint.com/x#fragment"):
            for original in (request,sent):
                with self.assertRaises(ValueError):
                    handler.redirect_request(original,None,302,"",{},redirected)

    def test_source_only_validated_drive_current_content_and_unsigned_integer_bounds(self):
        for url in (self.url.replace("d%21","another"),self.url+"?unexpected",self.url.replace("/content","/versions/1.0/content")):
            with self.assertRaises(ValueError):
                self.graph.open(url,interval=(0,7))
        for options in (dict(interval=(2,1)),dict(interval=(-1,0)),dict(interval=(0,True)),
                        dict(interval=(0,7),length_probe=True),dict(interval=(0,7),offset=4)):
            with self.assertRaises(ValueError):
                self.graph.open(self.url,**options)
        self.graph.side="destination"
        with self.assertRaises(ValueError):
            self.graph.open(self.url,interval=(0,7))
        self.graph.http.open.assert_not_called()

    def test_contiguous_ranges_still_require_a_complete_identity_check(self):
        parts=self.parts()
        self.graph.http.open.side_effect=parts
        observed=self.read()
        self.assertEqual(self.payload,self.content)
        self.assertEqual(self.blocks.source_responses,3)
        requests=self.graph.http.open.call_args_list
        self.assertEqual([c.args[0]._content_interval[1:] for c in requests],[(0,7),(8,15),(16,18)])
        self.assertTrue(all(c.args[0].full_url==self.url for c in requests))
        self.assertTrue(all(p.closed for p in parts))
        self.blocks.finish.assert_called_once()
        self.assertEqual(self.graph.metadata.call_count,2)
        self.assertNotIn("fixture",str(observed))
        self.assertNotIn("sha256",observed["revisions"][0])
        self.assertNotIn("sourceResponses",observed["revisions"][0])

    def test_no_commit_for_changed_etag_even_when_all_ranges_arrive(self):
        self.graph.http.open.side_effect=self.parts()
        before=self.graph.metadata.return_value
        self.graph.metadata.side_effect=[before,dict(before,eTag="changed")]
        with self.assertRaisesRegex(ValueError,"Source file changed"):
            self.read()
        self.blocks.finish.assert_not_called()

    def test_first_response_can_be_full_and_hash_mode_keeps_the_ordinary_get(self):
        self.graph.http.open.return_value=reply(self.payload,200)
        self.read()
        self.assertEqual(self.blocks.source_responses,1)
        self.assertEqual(self.payload,self.content)
        self.graph.http.open.assert_called_once()
        self.graph.http.reset_mock()
        self.graph.http.open.return_value=reply(self.payload,200)
        result=self.read(trust=False)
        self.assertIn("sha256",result["revisions"][0])
        self.assertFalse(hasattr(self.graph.http.open.call_args.args[0],"_content_interval"))

    def test_malformed_overlapping_or_truncated_parts_never_publish_or_reopen(self):
        for kind,bad in (
            ("range",reply(b"abcdefgh",**{"Content-Range":"bytes 7-14/19"})),
            ("range",reply(b"abcdefgh",**{"Content-Range":"bytes 8-15/20"})),
            ("length",reply(b"abc",**{"Content-Range":"bytes 8-15/19"})),
            ("extra",reply(b"123456789",**{"Content-Range":"bytes 8-15/19","Content-Length":"8"})),
            ("encoding",reply(b"abcdefgh",**{"Content-Encoding":"gzip"})),
            ("status",reply(self.payload,200)),
        ):
            with self.subTest(kind=kind):
                self.graph.http.open.reset_mock()
                self.graph.http.open.side_effect=[self.parts()[0],bad]
                with self.assertRaises(RevisionSizeMismatch) as caught:
                    self.read()
                evidence=caught.exception.transfer
                self.assertEqual((evidence["reason"],evidence["expected"],evidence["complete"]),(kind,19,1))
                self.assertEqual(set(evidence),{"expected","received","complete","reason"})
                self.assertEqual(self.graph.http.open.call_count,2)
                self.blocks.finish.assert_not_called()

    def short(self,first=8,count=2):
        return reply(self.payload[first:first+count],
                     **{"Content-Range":f"bytes {first}-15/19","Content-Length":str(16-first)})

    def test_short_part_continues_at_first_missing_byte_with_original_boundary(self):
        parts=self.parts()
        suffix=reply(self.payload[10:16],**{"Content-Range":"bytes 10-15/19"})
        self.graph.http.open.side_effect=[parts[0],self.short(),suffix,parts[2]]
        self.read()
        self.assertEqual(self.payload,self.content)
        self.assertTrue(self.blocks.source_resumed)
        self.assertEqual(self.blocks.source_responses,4)
        self.assertEqual([c.args[0]._content_interval[1:] for c in self.graph.http.open.call_args_list],
                         [(0,7),(8,15),(10,15),(16,18)])
        self.blocks.finish.assert_called_once()

    def test_half_read_is_never_double_counted_and_changed_tag_stops_commit(self):
        parts=self.parts()
        first=parts[0]
        first.read=Mock(side_effect=[self.payload[:1],IncompleteRead(self.payload[1:2])])
        suffix=reply(self.payload[1:8],**{"Content-Range":"bytes 1-7/19"})
        self.graph.http.open.side_effect=[first,suffix,*parts[1:]]
        before=self.graph.metadata.return_value
        self.graph.metadata.side_effect=[before,dict(before,eTag="changed")]
        with self.assertRaisesRegex(ValueError,"Source file changed"):
            self.read()
        self.assertEqual(self.payload,self.content)
        self.blocks.finish.assert_not_called()

    def test_second_interruption_or_wrong_suffix_never_triggers_a_third_read(self):
        for suffix,reason in (
            (self.short(10),"short"),
            (reply(self.payload[10:16],**{"Content-Range":"bytes 10-15/20"}),"range"),
            (reply(self.payload,200),"status"),
        ):
            with self.subTest(reason=reason):
                self.graph.http.open.reset_mock()
                self.graph.http.open.side_effect=[self.parts()[0],self.short(),suffix]
                with self.assertRaises(RevisionSizeMismatch) as caught:
                    self.read()
                self.assertEqual(caught.exception.transfer["reason"],reason)
                self.assertEqual(self.graph.http.open.call_count,3)
                self.blocks.finish.assert_not_called()

    def test_another_disconnect_after_real_progress_preserves_every_previous_byte(self):
        first=self.parts()[0]
        first.read=Mock(side_effect=ConnectionResetError())
        suffix=reply(self.payload[10:16],**{"Content-Range":"bytes 10-15/19"})
        self.graph.http.open.side_effect=[first,self.parts()[0],self.short(),suffix,self.parts()[2]]
        self.read()
        self.assertEqual(self.graph.http.open.call_count,5)
        self.assertEqual(self.content,self.payload)
        self.assertEqual(self.blocks.source_continuations,2)
        self.assertEqual(self.blocks.source_responses,5)
        self.assertEqual([c.args[0] for c in self.backoff.call_args_list],[2.5,5])
        self.blocks.finish.assert_called_once()

    def test_large_transfer_keeps_a_total_continuation_ceiling(self):
        def part(n):
            return reply(b"x"*8,**{"Content-Range":f"bytes {n}-{n+7}/64"})
        self.graph.http.open.side_effect=[response for n in range(0,64,8)
                                          for response in (RemoteDisconnected(),part(n))]
        with self.assertRaises(RevisionSizeMismatch):
            ranges.stream(self.graph,self.url,64,self.blocks)
        self.assertEqual(self.graph.http.open.call_count,13)
        self.assertEqual(len(self.content),48)
        self.assertEqual(self.backoff.call_count,6)
        self.assertLessEqual(max(c.args[0] for c in self.backoff.call_args_list),5)

    def test_no_extra_source_request_on_storage_failure_or_quota_notice(self):
        self.graph.pressure=Mock(low=True)
        self.graph.http.open.side_effect=[self.parts()[0],self.short()]
        with self.assertRaises(RevisionSizeMismatch):
            self.read()
        self.assertEqual(self.graph.http.open.call_count,2)
        self.graph.http.open.reset_mock()
        self.graph.pressure=None
        self.blocks.write.side_effect=ConnectionResetError()
        self.graph.http.open.side_effect=self.parts()
        with self.assertRaises(ConnectionResetError):
            self.read()
        self.graph.http.open.assert_called_once()
        self.blocks.finish.assert_not_called()

    def test_throttle_stops_the_stream_without_another_request(self):
        self.graph.pressure=Mock()
        self.graph.http.open.side_effect=[self.parts()[0],HTTPError("",429,"",{"Retry-After":"42"},None)]
        with self.assertRaises(HTTPError):
            self.read()
        self.graph.pressure.observe.assert_called_with(429,{"Retry-After":"42"},"source-content")
        self.assertEqual(self.graph.http.open.call_count,2)
        self.blocks.finish.assert_not_called()

    def test_disconnect_before_headers_reopens_only_the_missing_interval(self):
        parts=self.parts()
        self.graph.http.open.side_effect=[parts[0],RemoteDisconnected(),*parts[1:]]
        self.read()
        self.assertEqual(self.payload,self.content)
        self.assertEqual(self.blocks.source_responses,4)
        self.assertTrue(self.blocks.source_resumed)
        self.assertEqual([c.args[0]._content_interval[1:] for c in self.graph.http.open.call_args_list],
                         [(0,7),(8,15),(8,15),(16,18)])

    def test_second_header_disconnect_is_a_single_member_failure_with_safe_evidence(self):
        self.graph.http.open.side_effect=[self.parts()[0],RemoteDisconnected("private"),RemoteDisconnected("private")]
        with self.assertRaises(RevisionSizeMismatch) as caught:
            self.read()
        self.assertEqual(caught.exception.transfer,dict(reason="disconnected",received=8,expected=19,complete=1,
                                                       first="graph",last="graph",continuations=1))
        self.assertEqual(self.graph.http.open.call_count,3)
        self.blocks.finish.assert_not_called()

    def test_only_the_hop_is_saved_after_a_redirect_and_source_disconnect(self):
        def disconnected(request,**kwargs):
            DownloadRedirect().redirect_request(request,None,302,"",{},
                "https://tenant.sharepoint.com/download?tempauth=private")
            raise RemoteDisconnected("secret")
        self.graph.http.open.side_effect=disconnected
        with self.assertRaises(RevisionSizeMismatch) as caught:
            self.read()
        self.assertEqual(caught.exception.transfer,dict(reason="disconnected",received=0,expected=19,
                          complete=0,first="site",last="site",continuations=1))
        self.blocks.finish.assert_not_called()

    def test_queued_resume_uses_only_missing_bytes_between_two_fresh_source_checks(self):
        self.blocks.source_start=8
        self.graph.http.open.side_effect=self.parts()[1:]
        inventory(self.graph,self.site,"d!","file",mode="current",trust_import=True,expected_etag="same",
                  current_blocks=self.blocks,scanned=dict(id="file",etag="same",versions=[dict(bytes=19)]))
        self.assertEqual(self.graph.metadata.call_count,2)
        self.assertEqual([c.args[0]._content_interval[1:] for c in self.graph.http.open.call_args_list],
                         [(8,15),(16,18)])
        self.assertEqual(self.payload[8:],self.content)
        self.assertTrue(self.blocks.source_resumed)
        self.blocks.finish.assert_called_once()

    def test_flagged_or_pending_file_cannot_resume_a_download(self):
        self.blocks.source_start=8
        for field,message in (("malware","flagged by provider"),("pendingOperations","operation pending")):
            record=dict(file={},eTag="same",size=19,id="file")
            record[field]={}
            self.graph.metadata.return_value=record
            with self.assertRaisesRegex(ValueError,message):
                inventory(self.graph,self.site,"d!","file",mode="current",trust_import=True,
                          expected_etag="same",current_blocks=self.blocks,
                          scanned=dict(id="file",etag="same",versions=[dict(bytes=19)]))
            self.assertIn("malware,pendingOperations",self.graph.metadata.call_args.args[0])
        self.graph.http.open.assert_not_called()
        self.blocks.finish.assert_not_called()

    def test_queued_resume_does_not_read_changed_content_or_accept_a_full_response(self):
        self.blocks.source_start=8
        cohort=dict(id="file",etag="same",versions=[dict(bytes=19)])
        for change in (dict(id="new"),dict(eTag="new"),dict(size=18),dict(file=None)):
            self.graph.metadata.return_value=dict(dict(file={},eTag="same",size=19,id="file"),**change)
            with self.assertRaisesRegex(ValueError,"Source file changed"):
                inventory(self.graph,self.site,"d!","file",mode="current",trust_import=True,
                          expected_etag="same",current_blocks=self.blocks,scanned=cohort)
        self.graph.http.open.assert_not_called()
        self.graph.metadata.return_value=dict(file={},eTag="same",size=19,id="file")
        self.graph.http.open.return_value=reply(self.payload,200)
        with self.assertRaises(RevisionSizeMismatch):
            inventory(self.graph,self.site,"d!","file",mode="current",trust_import=True,
                      expected_etag="same",current_blocks=self.blocks,scanned=cohort)
        self.blocks.finish.assert_not_called()
        self.assertFalse(self.content)

    def test_header_and_body_interruption_share_the_same_budget(self):
        self.graph.http.open.side_effect=[self.parts()[0],self.short(),RemoteDisconnected()]
        with self.assertRaises(RevisionSizeMismatch) as caught:
            self.read()
        self.assertEqual(caught.exception.transfer["received"],10)
        first=self.blocks.first_interruption
        self.assertEqual(first,dict(hop="body",start=8,end=15,received=10,complete=1,
                                    elapsedMs=first["elapsedMs"],requestMs=first["requestMs"]))
        self.assertGreaterEqual(first["elapsedMs"],first["requestMs"])
        self.assertEqual(self.graph.http.open.call_count,3)
        self.blocks.finish.assert_not_called()

    def test_medium_size_starts_with_ordinary_get_and_requests_only_a_missing_tail(self):
        with patch.object(ranges,"MIN_SIZE",30):
            self.graph.http.open.side_effect=[reply(self.payload[:6],200,**{"Content-Length":"19"}),
                reply(self.payload[6:],**{"Content-Range":"bytes 6-18/19"})]
            self.read()
        self.assertEqual(self.payload,self.content)
        self.assertFalse(hasattr(self.graph.http.open.call_args_list[0].args[0],"_content_interval"))
        self.assertEqual(self.graph.http.open.call_args_list[1].args[0]._content_interval[1:],(6,18))
        self.assertEqual(self.blocks.source_responses,2)
        self.blocks.finish.assert_called_once()

    def test_small_content_replaces_one_header_disconnect_and_isolates_a_repeated_loss(self):
        opened=reply(b"abc",200)
        self.graph.http.open.side_effect=[RemoteDisconnected(),opened,RemoteDisconnected(),RemoteDisconnected()]
        with ranges.open_small(self.graph,self.url,3) as body:
            self.assertEqual(body.read(),b"abc")
        with self.assertRaises(RevisionSizeMismatch) as caught:
            ranges.open_small(self.graph,self.url,3)
        self.assertEqual(caught.exception.transfer["reason"],"disconnected")
        self.assertEqual(self.graph.http.open.call_count,4)
        self.graph.http.open.side_effect=[HTTPError("",403,"",{},None)]
        with self.assertRaises(HTTPError):
            ranges.open_small(self.graph,self.url,3)
        self.assertEqual(self.graph.http.open.call_count,5)

    def test_medium_size_opens_no_extra_response_on_a_clean_stream(self):
        with patch.object(ranges,"MIN_SIZE",30):
            self.graph.http.open.return_value=reply(self.payload,200)
            self.read()
        self.assertEqual(self.payload,self.content)
        self.graph.http.open.assert_called_once()
        self.assertFalse(hasattr(self.graph.http.open.call_args.args[0],"_content_interval"))
        self.assertFalse(self.blocks.source_resumed)

    def test_unsatisfied_range_is_a_member_mismatch_and_never_resubmitted(self):
        error=HTTPError("",416,"",{},BytesIO())
        self.graph.http.open.side_effect=[self.parts()[0],error]
        with self.assertRaises(RevisionSizeMismatch) as caught:
            self.read()
        self.assertEqual(caught.exception.transfer,dict(reason="unsatisfied",received=8,expected=19,complete=1))
        self.assertEqual(self.graph.http.open.call_count,2)
        self.assertTrue(error.fp.closed)
        self.blocks.finish.assert_not_called()

    def test_even_very_large_sources_have_a_fixed_upper_request_bound(self):
        def part(url,*,interval):
            first,last=interval
            self.assertEqual(first%4,0)
            return reply(b"x"*(last-first+1),**{"Content-Range":f"bytes {first}-{last}/1599"})
        graph=Mock()
        graph.open.side_effect=part
        self.assertEqual(ranges.stream(graph,self.url,1599,self.blocks),16)
        self.assertEqual(len(self.content),1599)

    def test_long_queued_continuation_reads_short_ranges_then_exact_tail_in_budget(self):
        size=1599
        payload=bytes(i%251 for i in range(size))
        def part(url,*,interval):
            first,last=interval
            self.assertEqual(first,4+len(self.content))
            self.assertEqual(first%4,0)
            return reply(payload[first:last+1],**{"Content-Range":f"bytes {first}-{last}/{size}"})
        graph=Mock(pressure=None)
        graph.open.side_effect=part
        self.blocks.source_start=4
        self.blocks.source_used=2
        self.assertLessEqual(ranges.stream(graph,self.url,size,self.blocks),16)
        self.assertEqual([c.kwargs["interval"] for c in graph.open.call_args_list[:4]],
                         [(4,11),(12,19),(20,27),(28,35)])
        self.assertEqual(self.blocks.recovery_parts,4)
        self.assertEqual(self.content,payload[4:])
        self.assertEqual(self.blocks.recovery_window,"complete")
        self.assertEqual(self.blocks.source_continuations,2)

    def test_resumed_short_ranges_stop_at_the_last_byte(self):
        size=1599
        def part(url,*,interval):
            first,last=interval
            return reply(b"x"*(last-first+1),**{"Content-Range":f"bytes {first}-{last}/{size}"})
        graph=Mock(pressure=None)
        graph.open.side_effect=part
        self.blocks.source_start=1580
        self.assertEqual(ranges.stream(graph,self.url,size,self.blocks),3)
        self.assertEqual([c.kwargs["interval"] for c in graph.open.call_args_list],
                         [(1580,1587),(1588,1595),(1596,1598)])
        self.assertEqual(len(self.content),19)
        self.assertEqual(self.blocks.recovery_parts,3)

    def test_next_small_range_loss_keeps_the_existing_limit_and_offset(self):
        self.blocks.source_start=16
        self.blocks.source_used=2
        graph=Mock(pressure=None)
        graph.open.side_effect=[reply(b"a"*8,**{"Content-Range":"bytes 16-23/1599"}),
                                RemoteDisconnected(),RemoteDisconnected()]
        with self.assertRaises(RevisionSizeMismatch) as caught:
            ranges.stream(graph,self.url,1599,self.blocks)
        self.assertEqual(self.blocks.recovery_parts,1)
        self.assertEqual(caught.exception.transfer["received"],24)
        self.assertEqual(caught.exception.transfer["continuations"],3)
        self.assertEqual([c.kwargs["interval"] for c in graph.open.call_args_list],
                         [(16,23),(24,31),(24,31)])
        self.assertEqual(self.blocks.first_interruption["start"],24)
        self.assertEqual(self.blocks.first_interruption["end"],31)
        self.assertEqual(self.content,b"a"*8)

    def test_narrowed_continuation_never_restarts_or_retries_a_failed_offset(self):
        self.blocks.source_start=896
        self.blocks.source_used=3
        for error,reason,observation in [
                (RemoteDisconnected("private"),"disconnected","requested"),
                (reply(b"a"*8,200),"status","requested"),
                (reply(b"a"*8,**{"Content-Range":"bytes 895-902/1791"}),"range","requested"),
                (reply(b"abcd",**{"Content-Range":"bytes 896-903/1791","Content-Length":"8"}),"short","headers")]:
            graph=Mock(pressure=None)
            if isinstance(error,Exception):
                graph.open.side_effect=error
            else:
                graph.open.return_value=error
            with self.assertRaises(RevisionSizeMismatch) as caught:
                ranges.stream(graph,self.url,1791,self.blocks)
            self.assertEqual(caught.exception.transfer["reason"],reason)
            self.assertEqual(self.blocks.recovery_window,observation)
            graph.open.assert_called_once_with(self.url,interval=(896,903))
            self.backoff.assert_not_called()
            self.blocks.finish.assert_not_called()

    def test_small_final_suffix_or_no_saved_prefix_does_not_add_a_request(self):
        for start,size in [(1592,1599),(0,1599)]:
            graph=Mock(pressure=None)
            self.blocks.source_start=start
            graph.open.side_effect=RemoteDisconnected()
            with self.assertRaises(RevisionSizeMismatch):
                ranges.stream(graph,self.url,size,self.blocks)
            graph.open.assert_called_once_with(self.url,interval=(start,1598 if start else 99))
            self.assertNotIn("recovery_window",vars(self.blocks))
