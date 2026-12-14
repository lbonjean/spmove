from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib.error import HTTPError

from revision_diagnostics import observe,inspect_deferred,inspect_closed,refresh_candidates


class PreassignmentLengthTests(TestCase):
    def setUp(self):
        self.job=Mock(state=dict(sync="current",sourcesite="site",sourcedrive="drive"))
        self.job.transfer_limits=dict(trustImport=True)
        self.reader=self.job.source.return_value
        self.reader._validated_drive=("site","drive")
        self.reader.pressure=None
        self.row=dict(id="file",path="folder/a.xlsx",etag="original",versions=[dict(bytes=3)],
                      workid="2/file",deltaparent="dir")
        self.item=dict(id="file",name="a.xlsx",eTag="original",size=3,file={},
                       parentReference=dict(id="dir",driveId="drive"))
        self.progress=dict(sync=dict(mode="current",page=2,sizechecks={"xlsx":"changed"}),outcomes={})
        self.reader.metadata.return_value=self.item

    def body(self,status,headers,payload=b"a"):
        response=BytesIO(payload)
        response.status=status
        response.headers=headers
        self.reader.open.return_value=response
        return response

    def test_probe_redirect_only_adds_range_to_unsigned_request_headers(self):
        from source_inventory import DownloadRedirect, GRAPH, SourceGraph
        client=SourceGraph.__new__(SourceGraph)
        client.token="fixture"
        client.side="source"
        client.http=Mock()
        client.open(GRAPH+"/drives/drive/items/file/content",length_probe=True)
        request=client.http.open.call_args.args[0]
        self.assertFalse(request.has_header("Range"))
        self.assertTrue(request.has_header("Authorization"))
        redirected=DownloadRedirect().redirect_request(request,None,302,"",{},"https://tenant.sharepoint.com/x")
        self.assertEqual(redirected.get_header("Range"),"bytes=0-0")
        self.assertFalse(redirected.has_header("Authorization"))
        client.side="destination"
        with self.assertRaises(ValueError):
            client.open(GRAPH+"/drives/drive/items/file/content",length_probe=True)
        client.http.open.assert_called_once()

    def test_consistent_new_path_metadata_required_before_replanning(self):
        response=self.body(206,{"Content-Range":"bytes 0-0/5","Content-Length":"1"})
        self.reader.metadata.side_effect=[self.item,dict(self.item,eTag="new",size=5)]
        refresh_candidates(self.job,self.progress,[self.row])
        self.reader.open.assert_called_once_with("https://graph.microsoft.com/v1.0/drives/drive/items/file/content",
                                                length_probe=True)
        self.assertTrue(response.closed)
        self.assertEqual(self.progress["sync"]["lengthChecks"],dict(checked=1,refreshed=1))
        self.assertEqual((self.row["etag"],self.row["priorETag"],self.row["versions"]),
                         ("new","original",[dict(bytes=5)]))
        self.assertEqual(self.progress["outcomes"],{})

    def test_length_observation_above_buffer_ceiling_still_reads_only_one_byte(self):
        size=4*1024*1024
        self.row["versions"]=[dict(bytes=size)]
        body=self.body(206,{"Content-Range":f"bytes 0-0/{size+1}"})
        body.read=Mock(wraps=body.read)
        self.reader.metadata.side_effect=[dict(self.item,size=size),dict(self.item,eTag="fresh",size=size+1)]
        refresh_candidates(self.job,self.progress,[self.row])
        body.read.assert_called_once_with(1)
        self.assertEqual(self.row["lengthObservation"],"refreshed")
        self.assertEqual(self.row["etag"],"fresh")
        self.assertFalse(self.progress["outcomes"])

    def test_larger_or_unaffected_extensions_have_no_content_probe(self):
        for extension,size,review in (("xlsx",4*1024*1024+1,"changed"),("xlsx",0,"changed"),
                                      ("msg",540000,"same"),("xlsm",450000,"unknown"),("eml",34000,"changed")):
            row=dict(self.row,path="folder/a."+extension,versions=[dict(bytes=size)])
            self.reader.metadata.return_value=dict(self.item,name="a."+extension,size=size)
            self.progress["sync"]["sizechecks"]={extension:review}
            refresh_candidates(self.job,self.progress,[row])
            self.assertNotIn("lengthObservation",row)
            self.reader.open.assert_not_called()

    def test_probe_only_new_messages_and_macro_workbooks_with_proven_size_drift(self):
        for extension in ("msg","xlsm"):
            size=440000
            row=dict(self.row,path="folder/a."+extension,versions=[dict(bytes=size)])
            self.reader.metadata.return_value=dict(self.item,name="a."+extension,size=size)
            self.progress["sync"]["sizechecks"]={extension:"changed"}
            self.body(206,{"Content-Range":f"bytes 0-0/{size}"})
            refresh_candidates(self.job,self.progress,[row])
            self.assertEqual(row["lengthObservation"],"same")
            self.assertEqual(row["etag"],"original")
        self.assertEqual(self.progress["sync"]["lengthChecks"],dict(checked=2,same=2))

    def test_existing_word_template_diagnosis_protects_only_unassigned_templates(self):
        lost=dict(self.row,id="lost",path="folder/old.DOTX",workid="2/lost")
        closed=dict(outcome="failed",reason="IncompleteRevision",sourceAudit="changed-size")
        upcoming=dict(self.row,path="folder/a.dotx")
        self.progress.update(batch=dict(documents=[lost,upcoming]),outcomes={"lost":closed.copy()})
        self.progress["sync"].update(lengthChecks=dict(checked=330,refreshed=23))
        inspect_closed(self.job,self.progress)
        inspect_closed(self.job,self.progress)
        self.job.checkpoint.assert_called_once_with(self.progress)
        self.reader.metadata.assert_not_called()
        self.reader.open.assert_not_called()
        self.assertEqual(self.progress["sync"]["sizechecks"],{"xlsx":"changed","dotx":"changed"})
        self.reader.metadata.return_value=dict(self.item,name="a.dotx",eTag="fresh",size=5)
        payload=self.body(206,{"Content-Range":"bytes 0-0/5"})
        payload.read=Mock(wraps=payload.read)
        refresh_candidates(self.job,self.progress,[lost,upcoming])
        payload.read.assert_called_once_with(1)
        self.reader.open.assert_called_once_with("https://graph.microsoft.com/v1.0/drives/drive/items/file/content",
                                                length_probe=True)
        self.assertEqual(self.progress["outcomes"],{"lost":closed})
        self.assertEqual(lost["etag"],"original")
        self.assertEqual((upcoming["lengthObservation"],upcoming["etag"],upcoming["versions"]),
                         ("refreshed","fresh",[dict(bytes=5)]))

    def test_only_confirmed_size_drift_can_enable_the_template_probe(self):
        closed=dict(outcome="failed",reason="IncompleteRevision",sourceAudit="changed-tag")
        for suffix,reason in ((".dotx","changed-tag"),(".dotx","metadata-consistent"),
                              (".one","changed-size"),(".eml","changed-size"),("dotx","changed-size")):
            row=dict(self.row,path="folder/template"+suffix)
            self.progress.update(batch=dict(documents=[row]),outcomes={"file":dict(closed,sourceAudit=reason)})
            inspect_closed(self.job,self.progress)
        self.job.checkpoint.assert_not_called()
        self.job.source.assert_not_called()
        self.assertEqual(self.progress["sync"]["sizechecks"],{"xlsx":"changed"})

    def test_no_changed_source_snapshot_on_missing_or_inconsistent_evidence(self):
        for change in (dict(id="other"),dict(name="wrong"),dict(eTag="original"),dict(size=6),
                       dict(parentReference=dict(id="other",driveId="drive")),dict(file=None),dict(remoteItem={})):
            self.body(200,{"Content-Length":"5"},b"12345")
            self.reader.metadata.side_effect=[self.item,dict(dict(self.item,eTag="new",size=5),**change)]
            row=dict(self.row)
            refresh_candidates(self.job,self.progress,[row])
            self.assertEqual(row["lengthObservation"],"unconfirmed")
            self.assertEqual((row["etag"],row["versions"]),("original",[dict(bytes=3)]))

    def test_unreliable_headers_never_establish_length(self):
        for status,headers in ((206,{"Content-Range":"bytes 2-2/5"}),(206,{"Content-Length":"1"}),
                               (200,{"Content-Encoding":"gzip","Content-Length":"5"}),
                               (200,{"Content-Length":"abc"}),(206,{"Content-Range":"bytes 0-0/*"})):
            self.body(status,headers)
            row=dict(self.row)
            refresh_candidates(self.job,self.progress,[row])
            self.assertEqual(row["lengthObservation"],"unknown")
        self.assertEqual(self.reader.metadata.call_count,5)

    def test_probes_exclude_assigned_closed_or_unrelated_rows_and_obey_limits(self):
        for change in (dict(outcomes={"file":{"outcome":"failed"}}),
                       dict(sync=dict(self.progress["sync"],closedIds={"file":True})),
                       dict(pipeline=[dict(ids=["file"])])):
            refresh_candidates(self.job,dict(self.progress,**change),[dict(self.row)])
        self.reader.metadata.assert_not_called()
        self.reader.pressure=Mock(low=True)
        refresh_candidates(self.job,self.progress,[dict(self.row)])
        self.reader.pressure=None
        self.job.transfer_limits["trustImport"]=False
        refresh_candidates(self.job,self.progress,[dict(self.row)])
        self.job.transfer_limits["trustImport"]=True
        self.progress["sync"]["lengthChecks"]={"checked":32}
        refresh_candidates(self.job,self.progress,[dict(self.row)])
        self.reader.open.assert_not_called()
        self.progress["sync"]["lengthChecks"]={}
        self.reader.open.side_effect=HTTPError("url",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            refresh_candidates(self.job,self.progress,[dict(self.row)])
        self.reader.open.assert_called_once()

    def test_sealed_reports_do_not_hide_an_unassigned_delta_file(self):
        counts=dict(checked=224,refreshed=11,same=213)
        self.progress["sync"].update(page=5,lengthChecks=counts)
        batch=self.progress["batch"]=dict(documents=[self.row],seals=3)
        self.reader.pressure=Mock(low=True)
        self.assertEqual(refresh_candidates(self.job,self.progress,[self.row]),{"file"})
        self.assertEqual(self.row["preflightPage"],2)
        self.reader.open.assert_not_called()
        self.progress["sync"]["page"]+=1
        batch.update(firstPage=2,seals=0)
        self.reader.pressure=None
        self.body(206,{"Content-Range":"bytes 0-0/5"})
        self.reader.metadata.return_value=dict(self.item,eTag="fresh",size=5)
        self.assertEqual(refresh_candidates(self.job,self.progress,[self.row]),set())
        self.assertEqual(self.row["workid"],"2/file")
        self.assertNotIn("preflightPage",self.row)
        self.assertEqual((self.row["etag"],self.row["versions"]),("fresh",[dict(bytes=5)]))
        self.assertEqual(counts,dict(checked=225,refreshed=12,same=213))

    def test_window_roll_only_covers_exact_unique_members_in_its_original_page_range(self):
        self.progress["sync"].update(page=7,lengthChecks=dict(checked=32,refreshed=4))
        batch=self.progress["batch"]=dict(firstPage=2,documents=[self.row])
        for work in ("1/file","02/file","2/other","8/file","2/file/split/1",
                     "2/file/refresh","2/file/individual","2/file/regroup","2/file/parser-retry"):
            self.row["workid"]=work
            refresh_candidates(self.job,self.progress,[self.row])
        self.row["workid"]="2/file"
        refresh_candidates(self.job,self.progress,[dict(self.row)])
        batch["documents"].append(dict(self.row))
        refresh_candidates(self.job,self.progress,[self.row])
        batch["documents"].pop()
        for patch_row in (dict(priorpage=1),dict(serial=True),dict(omission="old"),dict(preflightPage=4)):
            row=dict(self.row,**patch_row)
            batch["documents"]=[row]
            refresh_candidates(self.job,self.progress,[row])
        batch["documents"]=[self.row]
        for patch_state in (dict(pipeline=[dict(ids=["file"])]),dict(outcomes={"file":{}}),
                            dict(sync=dict(self.progress["sync"],closedIds={"file":True}))):
            refresh_candidates(self.job,dict(self.progress,**patch_state),[self.row])
        self.reader.open.assert_not_called()
        self.reader.metadata.assert_not_called()
        self.body(206,{"Content-Range":"bytes 0-0/3"})
        refresh_candidates(self.job,self.progress,[self.row])
        self.reader.open.assert_called_once()
        self.assertEqual(self.row["lengthObservation"],"same")

    def test_confirmed_pilot_checks_one_byte_first_and_limits_new_requests(self):
        counts=self.progress["sync"]["lengthChecks"]=dict(checked=32,refreshed=6,same=26)
        def part(*args,**kwargs):
            return self.body(206,{"Content-Range":"bytes 0-0/3"})
        self.reader.open.side_effect=part
        candidates=[dict(self.row,id=str(i),workid=f"2/{i}") for i in range(25)]
        candidates[0].update(sizeChecked=True,sizeObservation="same")
        candidates[1].update(sizeChecked=True,lengthObservation="unknown")
        self.progress["outcomes"]["2"]=dict(outcome="failed")
        self.progress["pipeline"]=[dict(ids=["3"])]
        waiting=refresh_candidates(self.job,self.progress,candidates)
        self.assertEqual(waiting,{str(i) for i in range(19,25)})
        self.reader.metadata.assert_not_called()
        self.assertEqual(self.reader.open.call_count,16)
        self.assertEqual(counts,dict(checked=48,refreshed=6,same=42))
        self.assertEqual(candidates[0]["lengthObservation"],"same")
        self.assertEqual(candidates[1]["lengthObservation"],"unknown")
        for i in (2,3,19,24):
            self.assertNotIn("lengthObservation",candidates[i])

    def test_after_pilot_a_changed_length_still_requires_exact_path_and_a_new_tag(self):
        self.progress["sync"]["lengthChecks"]=dict(checked=32,refreshed=2)
        for update,response in ((dict(eTag="fresh",size=5),"refreshed"),
                                (dict(eTag="fresh",size=6),"unconfirmed"),
                                (dict(eTag="fresh",size=5,id="wrong"),"unconfirmed"),
                                (dict(eTag="original",size=5),"unconfirmed")):
            row=dict(self.row)
            self.reader.metadata.return_value=dict(self.item,**update)
            self.body(206,{"Content-Range":"bytes 0-0/5"})
            refresh_candidates(self.job,self.progress,[row])
            self.assertEqual(row["lengthObservation"],response)
            self.assertEqual(row["etag"],"fresh" if response=="refreshed" else "original")
        self.assertEqual(self.reader.metadata.call_count,4)

    def test_extended_checks_stop_on_low_yield_quota_or_elapsed_budget(self):
        self.progress["sync"]["lengthChecks"]=dict(checked=64,refreshed=1)
        self.assertEqual(refresh_candidates(self.job,self.progress,[dict(self.row)]),set())
        self.progress["sync"]["lengthChecks"]["refreshed"]=2
        self.reader.pressure=Mock(low=True)
        self.assertEqual(refresh_candidates(self.job,self.progress,[dict(self.row)]),{"file"})
        self.reader.pressure=None
        with patch("revision_diagnostics.monotonic",side_effect=[0,3.01]):
            self.assertEqual(refresh_candidates(self.job,self.progress,[dict(self.row)]),{"file"})
        self.reader.open.assert_not_called()

    def test_after_a_quota_reset_only_the_independent_metadata_read_remains(self):
        counts=self.progress["sync"]["lengthChecks"]=dict(checked=32,refreshed=6)
        self.reader.pressure=Mock(low=False)
        def part(*args,**kwargs):
            self.reader.pressure.low=True
            return self.body(206,{"Content-Range":"bytes 0-0/5"})
        self.reader.open.side_effect=part
        self.assertEqual(refresh_candidates(self.job,self.progress,[self.row]),{"file"})
        self.reader.metadata.assert_not_called()
        self.assertEqual(self.row["pendingLength"],5)
        self.assertEqual(self.row["etag"],"original")
        self.assertEqual(self.row["preflightPage"],2)
        self.progress["sync"]["page"]+=1
        self.reader.pressure.low=False
        self.reader.metadata.return_value=dict(self.item,eTag="new",size=5)
        self.assertEqual(refresh_candidates(self.job,self.progress,[self.row]),set())
        self.reader.open.assert_called_once()
        self.reader.metadata.assert_called_once()
        self.assertEqual(self.row["etag"],"new")
        self.assertNotIn("pendingLength",self.row)
        self.assertNotIn("preflightPage",self.row)
        self.assertEqual(self.row["workid"],"2/file")
        self.assertEqual(counts,dict(checked=33,refreshed=7,deferred=0))

    def test_only_eligible_unassigned_candidates_wait_during_a_source_hold(self):
        self.progress["sync"]["lengthChecks"]=dict(checked=33,refreshed=6)
        self.job.download_paused=True
        self.progress["pipeline"]=[dict(ids=["active"])]
        self.progress["outcomes"]["closed"]=dict(outcome="failed")
        rows=[dict(self.row,id=k,workid=f"2/{k}") for k in ("active","closed","unread","ok","other")]
        rows[3]["lengthObservation"]="same"
        rows[4]["path"]="other.txt"
        self.assertEqual(refresh_candidates(self.job,self.progress,rows),{"unread"})
        self.reader.open.assert_not_called()
        self.reader.metadata.assert_not_called()


class SizeChecks(TestCase):
    @patch("revision_diagnostics.validate_drive")
    def test_closed_download_link_check_is_bound_and_reads_only_one_metadata_page(self,validate):
        from uuid import uuid4,uuid5
        from copy import deepcopy
        from source_inventory import GRAPH
        uid=uuid4()
        job=Mock(job=str(uid),state=dict(sync="current",sourcesite="site",sourcedrive="b!drive"))
        row=dict(self.row,workid="2/file",versions=[dict(bytes=200000)])
        child=str(uuid5(uid,row["workid"]))
        state=dict(job=child,parent=job.job,package="group",phase="preparing",
                   sourceitem="file",sourcedrive="b!drive",sourcesite="site")
        result=dict(outcome="failed",reason="ValueError",child=child,**{"import":state})
        progress=dict(batch=dict(documents=[row]),sync={},outcomes={"file":result})
        original=deepcopy(result)
        job.blobs.get_blob_client.return_value.exists.return_value=False
        job.source.return_value=self.reader
        url=GRAPH+"/drives/b%21drive/items/file/versions"
        self.reader.metadata.side_effect=HTTPError("private",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            inspect_closed(job,progress)
        self.assertEqual(progress["sync"],{})
        self.reader.metadata.side_effect=None
        for link,expected in [(url.replace("%21","!")+"?cursor=private","literal-drive"),
                              ("https://example.invalid/?cursor=private","invalid-link"),
                              (url+"?cursor=private","exact")]:
            self.reader.metadata.reset_mock()
            self.reader.metadata.return_value={"value":[{"id":"1.0"}],"@odata.nextLink":link}
            progress["sync"]={}
            inspect_closed(job,progress)
            inspect_closed(job,progress)
            self.reader.metadata.assert_called_once_with(url)
            self.assertEqual(progress["sync"],dict(versionLinkChecks={"group":expected}))
        self.assertEqual(result,original)
        self.reader.open.assert_not_called()
        self.reader.metadata.reset_mock()
        progress["sync"]={}
        state["sourcedrive"]="different"
        inspect_closed(job,progress)
        self.reader.metadata.assert_not_called()
        self.assertEqual(progress["sync"],dict(versionLinkChecks={"group":"unbound"}))

    @patch("revision_diagnostics.validate_drive")
    def test_closed_size_diagnosis_is_once_only_and_metadata_only(self,validate):
        job=Mock(state=dict(sync="current",sourcesite="site",sourcedrive="drive"))
        job.source.return_value=self.reader
        self.row.update(deltaparent="dir")
        current=dict(self.item,name="a.xlsx",parentReference=dict(id="dir",driveId="drive"))
        self.reader.collection.return_value=[dict(id="2.0",size=5)]
        for item,expected in [(dict(current,eTag="new",size=5),"changed-size"),
                              (current,"item-version-size"),(dict(current,name="b.xlsx"),"location-changed"),
                              (dict(current,remoteItem={}),"unconfirmed")]:
            self.reader.metadata.return_value=item
            result=dict(outcome="failed",reason="IncompleteRevision")
            p=dict(batch=dict(documents=[self.row]),outcomes={"file":result},sync={})
            inspect_closed(job,p)
            inspect_closed(job,p)
            self.assertEqual(p["sync"].get("sizechecks",{}),{"xlsx":"changed"} if expected=="changed-size" else {})
            self.assertEqual(result,dict(outcome="failed",reason="IncompleteRevision",sourceAudit=expected))
        self.reader.open.assert_not_called()
        self.assertEqual(job.checkpoint.call_count,4)
        del result["sourceAudit"]
        self.reader.metadata.side_effect=HTTPError("url",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            inspect_closed(job,p)
        self.assertNotIn("sourceAudit",result)

    def test_only_affected_pending_rows_are_refreshed_at_the_exact_path(self):
        job=Mock(state=dict(sync="current",sourcedrive="drive"))
        row=dict(self.row,serial=False,workid="2/file",deltaparent="dir")
        p=dict(sync=dict(mode="current",page=2),outcomes={})
        read=job.source.return_value.metadata
        refresh_candidates(job,p,[row])
        p["sync"]["sizechecks"]={"xlsx":"changed"}
        for change in (dict(outcomes={"file":{"outcome":"failed"}}),dict(pipeline=[dict(ids=["file"])])):
            refresh_candidates(job,dict(p,**change),[row])
        for change in (dict(serial=True),dict(workid="2/file/individual"),dict(path="new.pdf"),dict(omission=True)):
            refresh_candidates(job,p,[dict(row,**change)])
        read.assert_not_called()
        item=dict(self.item,name="a.xlsx",eTag="fresh",size=5,parentReference=dict(id="dir",driveId="drive"))
        for change in (dict(id="other"),dict(name="b.xlsx"),dict(remoteItem={}),dict(size=-1),
                       dict(parentReference=dict(id="other",driveId="drive")),dict(eTag="original")):
            read.return_value=dict(item,**change)
            candidate=dict(row)
            refresh_candidates(job,p,[candidate])
            self.assertEqual(candidate["etag"],"original")
            self.assertEqual(candidate["sizeObservation"],"inconsistent" if "eTag" in change else "unconfirmed")
        read.return_value=dict(item,eTag="original",size=3)
        candidate=dict(row)
        refresh_candidates(job,p,[candidate])
        self.assertEqual(candidate["sizeObservation"],"same")
        read.reset_mock()
        read.return_value=item
        refresh_candidates(job,p,[row])
        refresh_candidates(job,p,[row])
        read.assert_called_once()
        self.assertIn("/drives/drive/root:/folder/a.xlsx?",read.call_args.args[0])
        self.assertEqual((row["etag"],row["priorETag"],row["versions"]),("fresh","original",[{"bytes":5}]))
        self.assertEqual(row["sizeObservation"],"refreshed")
        self.assertEqual(p["outcomes"],{})

    def setUp(self):
        self.row=dict(id="file",path="folder/a.xlsx",etag="original",versions=[dict(bytes=3)],
                      serial=True,workid="2/file/individual")
        self.reader=Mock()
        self.item=dict(id="file",eTag="original",file={},size=3)
        self.reader.metadata.return_value=self.item

    def read(self,version,first,second):
        self.reader.collection.return_value=[dict(id="1.0",size=version)]
        def body(data):
            value=BytesIO(data)
            value.status=200
            value.headers={"Content-Length":str(len(data))}
            return value
        self.reader.open.side_effect=[body(first),body(second)]
        return observe(self.reader,"drive",self.row)

    def test_two_independent_reads_and_sizes(self):
        self.assertEqual(self.read(3,b"aaa",b"aaa"),"all-match")
        self.assertEqual(self.read(2,b"aaa",b"aaa"),"item-only")
        self.assertEqual(self.read(2,b"aa",b"aa"),"version-only")
        self.assertEqual(self.read(3,b"aa",b"aa"),"neither-shorter")
        self.assertEqual(self.read(3,b"aaa",b"aba"),"unstable")
        self.reader.metadata.side_effect=[self.item,dict(self.item,eTag="edited")]
        self.assertEqual(self.read(2,b"aa",b"aa"),"changed")

    @patch("revision_diagnostics.validate_drive")
    @patch("revision_diagnostics.observe",return_value="item-only")
    def test_once_only_for_deferred_no_mutations_or_hidden_quota_errors(self,probe,validate):
        job=Mock(state=dict(sync="current",sourcesite="site",sourcedrive="drive"))
        p=dict(batch=dict(documents=[self.row]),sync={},outcomes={})
        with patch.dict(self.row,serial=False):
            inspect_deferred(job,p)
        probe.assert_not_called()
        probe.side_effect=HTTPError("url",429,"wait",{},None)
        with self.assertRaises(HTTPError):
            inspect_deferred(job,p)
        probe.side_effect=None
        inspect_deferred(job,p)
        inspect_deferred(job,p)
        self.assertEqual(p["sync"],dict(sizechecks={"xlsx":"item-only"}))
        self.assertEqual(p["outcomes"],{})
        job.checkpoint.assert_called_once()

    def test_only_changed_same_path_deferred_files_reenter_planning_once(self):
        from sync_recovery import refresh_deferred
        job=Mock(state=dict(sync="current",sourcedrive="drive"))
        read=job.source.return_value.metadata
        p=dict(batch=dict(documents=[self.row]),sync=dict(mode="current"),outcomes={"file":{}},refillblocked=True)
        item=dict(id="file",name="a.xlsx",file={},size=7,eTag="new",parentReference=dict(id="dir",driveId="drive"))
        for change in (dict(eTag="original"),dict(id="other"),dict(name="other.xlsx"),dict(remoteItem={}),
                       dict(parentReference=dict(id="dir",driveId="foreign")),dict(size=-1)):
            with patch.dict(self.row):
                read.return_value=dict(item,**change)
                refresh_deferred(job,p)
                self.assertEqual(self.row["etag"],"original")
                self.assertEqual(p["outcomes"],{"file":{}})
        read.reset_mock()
        for outcome in ({"publishing":True},{"previous":{"id":"target"}},{"import":{"phase":"submitted"}}):
            with patch.dict(p["outcomes"],file=outcome):
                refresh_deferred(job,p)
        with patch.dict(p,pipeline=[dict(ids=["file"])]):
            refresh_deferred(job,p)
        read.assert_not_called()
        read.return_value=item
        refresh_deferred(job,p)
        self.assertIn("/drives/drive/root:/folder/a.xlsx?",read.call_args.args[0])
        self.assertNotIn("refillblocked",p)
        self.assertEqual(self.row["etag"],"new")
        self.assertEqual(self.row["versions"],[{"bytes":7}])
        self.assertEqual(p["outcomes"],{})
        self.assertNotIn("serial",self.row)
        self.row.update(serial=True,workid=self.row["workid"]+"/individual")
        p["outcomes"]["file"]={}
        refresh_deferred(job,p)
        read.assert_called_once()
