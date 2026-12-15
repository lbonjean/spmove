from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from checkpoint import stage_revision
from library_job import LibraryJob
from library_package import initialize
from publication_rate import rates, record
from source_inventory import read_revisions
from transfer_limits import validate
from trial_import import Trial, TrialError


class TrustTests(TestCase):
    def setUp(self):
        self.state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",destdrive="dst",
                        sync="current",versionmode="current",trustImport=True)
        self.child=Trial(self.state,Mock(),Mock())
        self.version=dict(id="1.0",size=5,lastModifiedBy={"user":{"id":"dest"}},lastModifiedDateTime="2026-01-01T00:00:00Z")
        self.item=dict(id="id",eTag="etag",size=5,file={},sharepointIds=dict(listItemUniqueId=str(uuid4())))
        self.rows=[dict(label="3.0",bytes=5,utc="2026-01-01T00:00:00+00:00",trustImport=True)]
        self.child.saved=Mock(side_effect={"inventory.json":dict(revisions=self.rows),
            "resolutions.json":{"3.0":dict(destinationAuthorId="dest")},
            "intent.json":dict(target=dict(fileId=self.item["sharepointIds"]["listItemUniqueId"]),
                               folderId="folder",name="doc",driveId="dst")}.__getitem__)

    def test_owner_choice_pinned_at_admission(self):
        for bad in (dict(trustImport=1),dict(sampling=True,trustImport=True)):
            with self.assertRaises(ValueError):
                validate(dict(download=1,upload=3,**bad))
        job=LibraryJob(dict(self.state,trustImport=False),Mock(),Mock())
        job.transfer_limits=validate(dict(download=1,upload=3,trustImport=True))
        progress=dict(outcomes={})
        initialize(job,progress,[dict(id="one",etag="tag",path="file")])
        job.transfer_limits.clear()
        self.assertIs(progress["outcomes"]["one"]["import"]["trustImport"],True)

    def test_expanded_final_path_probe_is_bounded_and_only_records_counts(self):
        from threading import Lock
        from concurrent.futures import ThreadPoolExecutor
        from import_metadata import compare_expansion
        job=LibraryJob(self.state,Mock(),Mock())
        self.child.request=Mock(return_value=dict(value=[self.version]))
        self.assertTrue(job.revalidate(self.child,self.item))
        expanded=dict(self.item,versions=[self.version],**{"@microsoft.graph.downloadUrl":"private"})
        def response(_,url):
            return expanded if "$expand=versions" in url else self.item
        job.request=Mock(side_effect=response)
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        stats=(Lock(),{})
        def check(_):
            return compare_expansion(job,"path",self.child,self.item,wanted,stats)
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(check,range(40)))
        self.assertTrue(all(item==self.item for item in results))
        self.assertEqual(stats[1],dict(requests=3,match=3))
        self.assertEqual(job.request.call_count,40)
        self.assertEqual(sum("$expand=versions" in call.args[1] for call in job.request.call_args_list),3)

    def test_expansion_cannot_replace_the_final_identity_check_or_ignore_a_limit(self):
        from threading import Lock
        from import_metadata import compare_expansion, expanded_revision
        job=LibraryJob(self.state,Mock(),Mock())
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        for data in ({},{"versions":[]},{"versions":[self.version,self.version]},
                     {"versions":[self.version],"versions@odata.nextLink":"private"},
                     {"versions":[dict(self.version,lastModifiedBy={})]},
                     {"versions":[dict(self.version,id="2.0")]},{"versions":[dict(self.version,size=4)]}):
            self.assertIsNone(expanded_revision(dict(self.item,**data))[1])
        for value in (None,dict(self.item,eTag="different"),dict(self.item,id="other"),TrialError("HTTP400")):
            job.optional_item=Mock(side_effect=[value,self.item])
            self.assertIs(compare_expansion(job,"p",self.child,self.item,wanted,(Lock(),{})),self.item)
            self.assertEqual(job.optional_item.call_count,2)
        job.optional_item=Mock(side_effect=TrialError("HTTP429"))
        with self.assertRaisesRegex(TrialError,"HTTP429"):
            compare_expansion(job,"p",self.child,self.item,wanted,(Lock(),{}))
        self.assertEqual(job.optional_item.call_count,1)

    def test_three_matching_independent_reads_allow_one_final_request_for_new_moves_only(self):
        from threading import Lock
        from import_metadata import combined_check, compare_expansion
        job=LibraryJob(dict(self.state,job=str(uuid4())),Mock(),Mock())
        self.child.state.update(phase="verified",parent=job.job,package=str(uuid4()))
        moved=dict(self.item,name="doc",parentReference=dict(id="p",driveId="dst"),cTag="new")
        expanded=dict(moved,versions=[self.version],**{"@microsoft.graph.downloadUrl":"private"})
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        counts={}
        stats=(Lock(),counts)
        job.optional_item=Mock(return_value=expanded)
        self.child.request=Mock(return_value={"value":[self.version]})
        for n in range(249):
            result=combined_check(job,"folder/doc",self.child,moved,wanted,stats)
            if n<3:
                self.assertIsNone(result)
                self.assertTrue(job.revalidate(self.child,moved))
                self.assertEqual(compare_expansion(job,"folder/doc",self.child,moved,wanted,stats),moved)
            else:
                self.assertEqual(result,(True,moved))
        self.assertEqual(counts,dict(requests=3,match=3,combined=246))
        self.assertEqual(self.child.request.call_count,3)
        self.assertEqual(job.optional_item.call_count,249)
        self.assertEqual(self.child.verified_label,"1.0")
        for key,value in (("parent","other"),("partial",True),("package",None),("phase","imported"),
                          ("trustImport",False),("versionmode","history")):
            with patch.dict(self.child.state,{key:value}):
                self.assertIsNone(combined_check(job,"folder/doc",self.child,moved,wanted,stats))
        with patch.dict(job.state,sync="changes"):
            self.assertIsNone(combined_check(job,"folder/doc",self.child,moved,wanted,stats))
        self.assertIsNone(combined_check(job,"doc.one",self.child,moved,wanted,stats))
        self.assertEqual(job.optional_item.call_count,249)

    def test_missing_projected_author_never_counts_as_a_match_or_loosens_another_field(self):
        from threading import Lock
        from import_metadata import combined_check, compare_expansion
        job=LibraryJob(dict(self.state,job=str(uuid4())),Mock(),Mock())
        self.child.state.update(phase="verified",parent=job.job,package=str(uuid4()))
        moved=dict(self.item,name="doc",parentReference=dict(id="p",driveId="dst"),cTag="new")
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        missing=dict(self.version,lastModifiedBy={})
        self.child.request=Mock(return_value={"value":[self.version]})
        for absent,expected in (([missing],True),([missing]*2,True),([missing]*3,False),
                                ([dict(missing,lastModifiedDateTime="2025-01-01T00:00:00Z")],False),
                                ([dict(missing,id="2.0")],False),([dict(missing,size=6)],False),
                                ([dict(self.version,lastModifiedBy={"user":{"id":"foreign"}})],False)):
            stats=(Lock(),{})
            versions=iter(absent+[self.version]*7)
            job.optional_item=Mock(side_effect=lambda path,expand_versions=False:
                                    dict(moved,versions=[next(versions)]) if expand_versions else moved)
            for _ in range(6):
                result=combined_check(job,"folder/doc",self.child,moved,wanted,stats)
                if result is not None:
                    self.assertEqual(result,(True,moved))
                    break
                self.assertTrue(job.revalidate(self.child,moved))
                self.assertEqual(compare_expansion(job,"folder/doc",self.child,moved,wanted,stats),moved)
            self.assertEqual(result is not None,expected,stats)
            self.assertLessEqual(stats[1]["requests"],5)
            if expected:
                self.assertEqual(stats[1],dict(match=3,requests=3+len(absent),missingAuthor=len(absent),combined=1))

    def test_combined_read_demands_one_complete_bound_version_and_rejects_bad_metadata(self):
        from threading import Lock
        from import_metadata import combined_check
        job=LibraryJob(dict(self.state,job=str(uuid4())),Mock(),Mock())
        self.child.state.update(phase="verified",parent=job.job,package=str(uuid4()))
        moved=dict(self.item,name="doc",parentReference=dict(id="p",driveId="dst"),cTag="new")
        expanded=dict(moved,versions=[self.version])
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        for change in (dict(id="other"),dict(cTag="other"),dict(eTag="other"),dict(name="foreign"),
                       dict(parentReference=dict(id="x",driveId="dst")),dict(parentReference=dict(id="p",driveId="other")),
                       dict(remoteItem={}),dict(folder={}),dict(package={}),dict(file=None),dict(size=6),
                       dict(sharepointIds={"listItemUniqueId":str(uuid4())}),dict(versions=[]),
                       {"versions@odata.nextLink":"private"},{"versions@odata.count":2},
                       dict(versions=[dict(self.version,lastModifiedBy={})])):
            counts=dict(requests=3,match=3)
            job.optional_item=Mock(return_value=dict(expanded,**change))
            for _ in range(2):
                self.assertIsNone(combined_check(job,"folder/doc",self.child,moved,wanted,(Lock(),counts)))
            self.assertEqual(counts["fallback"],1)
            self.assertEqual(job.optional_item.call_count,1)
        for change,field in ((dict(lastModifiedBy={"user":{"id":"foreign"}}),"authorId"),
                              (dict(lastModifiedDateTime="2026-01-02T00:00:00Z"),"utc")):
            counts=dict(requests=3,match=3)
            job.optional_item=Mock(return_value=dict(expanded,versions=[dict(self.version,**change)]))
            self.assertEqual(combined_check(job,"doc",self.child,moved,wanted,(Lock(),counts)),(False,moved))
            self.assertEqual(self.child.metadata_fields,field)
            self.assertEqual(counts["disagreed"],1)

    def test_move_with_combined_confirmation_records_baseline_only_on_full_success(self):
        from threading import Lock
        job=LibraryJob(dict(self.state,job=str(uuid4())),Mock(),Mock())
        job.version_probe=(Lock(),dict(requests=3,match=3))
        child=self.child
        child.state.update(phase="verified",parent=job.job,package=str(uuid4()),lastInPackage=False,
                           destinationetag="before")
        child.request=Mock(side_effect=AssertionError("unexpected additional read"))
        row=dict(path="folder/doc",id="source",etag="original",versions=[dict(bytes=5)])
        moved=dict(self.item,name="doc",parentReference=dict(id="p",driveId="dst"),cTag="new")
        staged=dict(self.item,eTag="before")
        target=Mock()
        job.baseline_blob=Mock(return_value=target)
        for conflict in (False,True):
            job.request=Mock(side_effect=[staged,moved])
            version=dict(self.version,lastModifiedBy={"user":{"id":"foreign"}}) if conflict else self.version
            job.optional_item=Mock(return_value=dict(moved,versions=[version]))
            outcome={"import":child.state}
            progress=dict(inline=True,folders={"folder":{"id":"p"}},outcomes={"source":outcome})
            job.publish(row,progress,child,None)
            job.optional_item.assert_called_once_with("folder/doc",expand_versions=True)
            self.assertEqual(job.request.call_args.kwargs,dict(method="PATCH",etag="before"))
            self.assertIn("conflictBehavior=fail",job.request.call_args.args[1])
            self.assertTrue(outcome["moveobserved"])
            if conflict:
                self.assertEqual(outcome["reason"],"PublishedVerificationMismatch")
                self.assertNotIn("written",outcome)
                self.assertEqual(outcome["import"]["fields"],"authorId")
            else:
                self.assertEqual((outcome["outcome"],outcome["contentverified"],outcome["written"]),("created","metadata",5))
        target.upload_blob.assert_called_once()
        self.assertIn(b'"destinationlabel": "1.0"',target.upload_blob.call_args.args[0])
        self.assertNotIn(b'versions',target.upload_blob.call_args.args[0])

    def test_source_transfer_has_no_content_hash(self):
        graph=Mock()
        graph.collection.return_value=[self.version]
        graph.open.return_value=BytesIO(b"hello")
        buffer=dict(payloads={},remaining=10)
        with patch("source_inventory.hashlib.sha256",side_effect=AssertionError):
            row=read_revisions(graph,"item",self.item,"current",buffer=buffer,trust_import=True)[0]
            self.assertNotIn("sha256",row)
            blob=Mock()
            stage_revision(blob,graph,"item/content",row,{},buffer["payloads"]["item/content"])
            self.assertEqual(blob.upload_blob.call_args.kwargs["metadata"],dict(verification="metadata"))

    def test_acknowledged_stage_and_final_metadata_never_download(self):
        job=LibraryJob(self.state,Mock(),Mock())
        self.child.request=Mock(return_value=self.item)
        save=Mock()
        with patch("trial_import.inventory",side_effect=AssertionError), patch("library_job.inventory",side_effect=AssertionError):
            self.child.read_back(save)
            self.assertEqual(save.call_args.kwargs["assurance"],"metadata")
            with self.assertRaises(TrialError):
                self.child.read_back(save,recovering=True)
            self.child.request.return_value=dict(value=[self.version])
            self.assertTrue(job.revalidate(self.child,self.item))
            for bad in (dict(size=4),dict(lastModifiedBy={}),dict(lastModifiedDateTime="2026-01-02T00:00:00Z")):
                self.child.request.return_value=dict(value=[dict(self.version,**bad)])
                self.assertFalse(job.revalidate(self.child,self.item))
            self.assertFalse(any("/content" in call.args[1] for call in self.child.request.call_args_list))

    def test_unpublished_metadata_rejection_separates_size_and_tag_without_another_request(self):
        for change, fields, extra in (
                (dict(eTag=None), "missingETag", {}),
                (dict(eTag=" "), "missingETag", {}),
                (dict(eTag={"private":"value"}), "missingETag", {}),
                (dict(size=None), "invalidSize", {}),
                (dict(size=True), "invalidSize", {}),
                (dict(size=-1), "invalidSize", {}),
                (dict(size="sensitive"), "invalidSize", {}),
                (dict(size=2**63), "invalidSize", {}),
                (dict(size=5.0), "invalidSize", {}),
                (dict(size=0), "bytes", dict(stagedbytes="0")),
                (dict(size=10), "bytes", dict(stagedbytes="10")),
                (dict(size=1,eTag=""), "missingETag,bytes", dict(stagedbytes="1"))):
            with self.subTest(change=change):
                self.child.request=Mock(return_value=dict(self.item,**change))
                save=Mock()
                self.child.read_back(save)
                save.assert_called_once_with("mismatch",fields=fields,differences=str(len(fields.split(","))),**extra)
                self.child.request.assert_called_once()
                self.assertEqual(self.child.request.call_args.args[0],"destination-item")

    def section_observation(self):
        self.child.saved("intent.json")["name"]="private.ONE"
        self.child.confirmed_current_import=True
        self.child.section_versions=True
        return dict(self.item,size=7,file={},parentReference=dict(id="folder",driveId="dst"),versions=[
            dict(self.version,id="2.0",size=7,**{"@microsoft.graph.downloadUrl":"signed"}),
            dict(self.version,private="secret")])

    def test_isolated_section_observes_numeric_version_evidence_without_approving_a_mismatch(self):
        item=self.section_observation()
        self.child.request=Mock(return_value=item)
        save=Mock()
        self.child.read_back(save)
        self.child.request.assert_called_once()
        self.assertIn("$expand=versions",self.child.request.call_args.args[1])
        save.assert_called_once_with("mismatch",fields="bytes",differences="1",stagedbytes="7",
                                     sectionversions="2",sectioninitialbytes="5")
        for change in (dict(parentReference=dict(id="other",driveId="dst")),dict(remoteItem={}),
                       dict(parentReference=dict(id="folder",driveId="other")),dict(folder={}),dict(file=None)):
            with self.subTest(change=change):
                save.reset_mock()
                self.child.request.return_value=dict(item,**change)
                self.child.read_back(save)
                save.assert_called_once_with("mismatch",fields="bytes",differences="1",stagedbytes="7")
        # A foreign file identity can never supply diagnostic evidence.
        save.reset_mock()
        self.child.request.return_value=dict(item,sharepointIds=dict(listItemUniqueId=str(uuid4())))
        with self.assertRaisesRegex(TrialError,"DestinationIdentityMismatch"):
            self.child.read_back(save)
        save.assert_not_called()

    def test_untrusted_or_incomplete_section_versions_supply_no_evidence(self):
        from section_lock import initial_revision_sizes
        item=self.section_observation()
        for change in ({"versions@odata.nextLink":"private"},{"versions@odata.count":3},
                       dict(versions=[]),dict(versions="secret"),dict(versions=[self.version]*2),
                       dict(versions=[dict(self.version,size=True)]),dict(versions=[dict(self.version,size=-1)]),
                       dict(versions=[dict(self.version,size=2**63)]),dict(versions=[None]),
                       dict(versions=[dict(id=str(n),size=n) for n in range(17)])):
            self.assertEqual(initial_revision_sizes(dict(item,**change)),{})
        self.assertEqual(initial_revision_sizes(dict(versions=[dict(id="other",size=1)])),dict(sectionversions="1"))

    def test_unsupported_section_expansion_uses_the_same_unexpanded_check_and_keeps_backoff(self):
        item=self.section_observation()
        self.child.request=Mock(side_effect=[TrialError("HTTP400"),item])
        save=Mock()
        self.child.read_back(save)
        urls=[call.args[1] for call in self.child.request.call_args_list]
        self.assertEqual(urls[0],urls[1]+",parentReference,remoteItem,folder,package,deleted&$expand=versions")
        self.assertNotIn("/content",urls[0])
        save.assert_called_once_with("mismatch",fields="bytes",differences="1",stagedbytes="7")
        for code in ("HTTP429","HTTP503","HTTP404"):
            self.child.request=Mock(side_effect=TrialError(code))
            save=Mock()
            with self.assertRaises(TrialError):
                self.child.read_back(save)
            self.child.request.assert_called_once()
            save.assert_not_called()

    def test_unrelated_or_successful_readback_never_keeps_expanded_section_records(self):
        item=self.section_observation()
        self.child.request=Mock(return_value=dict(item,size=5))
        for scope,change in ((self.child.state,dict(sync="history")),(vars(self.child),dict(section_versions=False)),
                             (vars(self.child),dict(confirmed_current_import=False)),
                             (self.child.saved("intent.json"),dict(name="book.onetoc2")),({},{})):
            with patch.dict(scope,change):
                save=Mock()
                self.child.read_back(save)
                self.assertEqual("$expand=versions" in self.child.request.call_args.args[1],not change)
                save.assert_called_once_with("verified",assurance="metadata",stagedid="id",
                                             destinationetag="etag",differences="0")

    def test_author_fallback_is_bound_to_the_same_revision_and_time(self):
        job=LibraryJob(self.state,Mock(),Mock())
        missing=dict(self.version,lastModifiedBy={})
        for change in ({},dict(id="other"),dict(lastModifiedDateTime="2026-02-01T00:00:00Z"),
                       dict(lastModifiedBy={"user":{"id":"foreign"}})):
            self.child.request=Mock(side_effect=[{"value":[missing]},dict(self.version,**change)])
            self.assertEqual(job.revalidate(self.child,self.item),not change)
            self.assertTrue(self.child.request.call_args.args[1].endswith("/listItem/versions/1.0"))
        for key,reason in (("id","version-label"),("size","version-size"),("lastModifiedDateTime","version-time")):
            version=dict(self.version)
            del version[key]
            self.child.request=Mock(return_value={"value":[version]})
            self.assertFalse(job.revalidate(self.child,self.item))
            self.assertEqual(self.child.metadata_fields,reason)

    def test_missing_path_gets_one_read_after_a_confirmed_move_without_another_write(self):
        job=LibraryJob(dict(self.state,job=str(uuid4())),Mock(),Mock())
        self.child.state.update(phase="verified",parent=job.job,package=str(uuid4()),
                                lastInPackage=False,destinationetag="before")
        self.child.request=Mock(return_value={"value":[self.version]})
        row=dict(path="folder/doc",id="source",etag="original",versions=[dict(bytes=5)])
        moved=dict(self.item,name="doc",parentReference=dict(id="p",driveId="dst"),cTag="new")
        for replies,reason in (([None,moved],None),([None,None],"path-missing"),
                ([None,dict(moved,parentReference=dict(id="wrong",driveId="dst"))],"path-missing"),
                ([dict(moved,id="wrong")],"path-item"),([dict(moved,sharepointIds={})],"path-guid")):
            with self.subTest(reason=reason):
                job.request=Mock(side_effect=[dict(self.item,eTag="before"),moved])
                job.optional_item=Mock(side_effect=replies)
                job.baseline_blob=Mock()
                outcome={"import":self.child.state}
                progress=dict(inline=True,folders={"folder":{"id":"p"}},outcomes={"source":outcome})
                job.publish(row,progress,self.child,None)
                self.assertEqual(job.optional_item.call_count,len(replies))
                self.assertEqual(sum(c.kwargs.get("method")=="PATCH" for c in job.request.call_args_list),1)
                if reason:
                    self.assertEqual(outcome["reason"],"PublishedVerificationMismatch")
                    self.assertEqual(outcome["import"]["fields"],reason)
                    job.baseline_blob.assert_not_called()
                else:
                    self.assertTrue(outcome["pathVisibleOnSecondRead"])
                    self.assertEqual(outcome["outcome"],"created")
                    job.baseline_blob.return_value.upload_blob.assert_called_once()

    def test_tilde_move_requires_a_fresh_parent_and_identical_file_by_id(self):
        job=LibraryJob(dict(self.state,job=str(uuid4())),Mock(),Mock())
        self.child.state.update(phase="verified",parent=job.job,package=str(uuid4()),
                                lastInPackage=False,destinationetag="before")
        self.child.request=Mock(return_value={"value":[self.version]})
        row=dict(path="folder/files~1.cab",id="source",etag="original",versions=[dict(bytes=5)])
        moved=dict(self.item,name="files~1.cab",parentReference=dict(id="p",driveId="dst"),cTag="new")
        parent=dict(folder={},id="p")
        for change in ({},{"id":"else"},{"name":"other"},{"eTag":"later"},{"cTag":"later"},{"size":6},
                       {"remoteItem":{}},{"folder":{}},{"deleted":{}},{"file":None},{"sharepointIds":{}},
                       {"parentReference":dict(id="p",driveId="other")},{"parentReference":dict(id="x",driveId="dst")}):
            with self.subTest(change=change):
                job.request=Mock(side_effect=[dict(self.item,eTag="before"),moved,dict(moved,**change)])
                job.optional_item=Mock(side_effect=[parent])
                job.guard=Mock()
                job.guard.pressure.low=True
                job.baseline_blob=Mock()
                outcome={"import":self.child.state}
                progress=dict(inline=True,folders={"folder":{"id":"p"}},outcomes={"source":outcome})
                job.publish(row,progress,self.child,None)
                self.assertEqual([c.args[0] for c in job.optional_item.call_args_list],["folder"])
                self.assertEqual(sum(c.kwargs.get("method")=="PATCH" for c in job.request.call_args_list),1)
                self.assertIn("/drives/dst/items/id?",job.request.call_args.args[1])
                self.assertNotIn("~",job.request.call_args.args[1])
                if change:
                    self.assertEqual(outcome["reason"],"PublishedVerificationMismatch")
                    job.baseline_blob.assert_not_called()
                else:
                    self.assertEqual(outcome["pathIdentity"],"bound")
                    self.assertEqual(outcome["outcome"],"created")
                    job.baseline_blob.return_value.upload_blob.assert_called_once()

    def test_identity_checks_cannot_accept_a_new_parent_or_mask_service_pressure(self):
        from path_identity import anchored_item
        job=LibraryJob(self.state,Mock(),Mock())
        job.request=Mock(side_effect=[TrialError("HTTP404"),TrialError("HTTP429")])
        job.optional_item=Mock(side_effect=[None,dict(id="new",folder={}),dict(id="p",file={}),
                                           dict(id="p",folder={}),dict(id="p",folder={})])
        for expected in ["parent","parent","parent","missing"]:
            self.assertEqual(anchored_item(job,"dir/file~1.cab","id","p","guid"),(None,expected))
        with self.assertRaisesRegex(TrialError,"HTTP429"):
            anchored_item(job,"dir/file~1.cab","id","p","guid")

    def test_diagnosing_a_tilde_path_by_id_never_reclassifies_a_failure(self):
        from publication_audit import inspect_metadata
        from uuid import uuid5,UUID
        job=LibraryJob(self.state,Mock(),Mock())
        job.guard=Mock()
        job.checkpoint=Mock()
        key=str(uuid5(UUID(job.job),"work"))
        row=dict(id="source",path="folder/file~1.cab",workid="work")
        guid=str(uuid5(UUID(key),"file~1.cab"))
        self.child.saved=Mock(return_value=dict(target=dict(fileId=guid)))
        job.optional_item=Mock(return_value=dict(id="p",folder={}))
        job.request=Mock(return_value=dict(self.item,cTag="new",name="file~1.cab",
                         sharepointIds=dict(listItemUniqueId=guid),parentReference=dict(id="p",driveId="dst")))
        state=dict(self.state,parent=job.job,job=key,stagedid="id",sourceitem="source",
                   phase="verified",fields="identity")
        result=dict(outcome="failed",reason="PublishedVerificationMismatch",moveobserved=True,
                    metadataAudit="path-missing",child=key,**{"import":state})
        progress=dict(batch=dict(documents=[row]),folders={"folder":dict(id="p")},outcomes={"source":result})
        with patch("publication_audit.Trial",return_value=self.child):
            inspect_metadata(job,progress)
            inspect_metadata(job,progress)
        job.request.assert_called_once()
        self.assertEqual(result["pathAudit"],"bound")
        self.assertEqual(result["metadataAudit"],"path-missing")
        self.assertEqual(result["outcome"],"failed")
        self.assertNotIn("written",result)

    def test_identity_diagnosis_is_bounded_per_page_and_never_promotes_a_failure(self):
        from publication_audit import inspect_metadata
        from uuid import uuid5,UUID
        job=LibraryJob(self.state,Mock(),Mock())
        job.guard=Mock()
        job.checkpoint=Mock()
        job.optional_item=Mock(side_effect=[None,self.item])
        rows=[dict(id=str(n),path="file"+str(n),workid=str(n)) for n in range(10)]
        outcomes={}
        for row in rows:
            key=str(uuid5(UUID(job.job),row["workid"]))
            state=dict(self.state,parent=job.job,job=key,stagedid="id",sourceitem=row["id"],
                       phase="verified",fields="identity")
            outcomes[row["id"]]=dict(outcome="failed",reason="PublishedVerificationMismatch",
                                     moveobserved=True,child=key,**{"import":state})
        progress=dict(batch=dict(documents=rows),outcomes=outcomes)
        with patch("publication_audit.Trial",return_value=self.child):
            self.child.request=Mock(return_value={"value":[self.version]})
            inspect_metadata(job,progress)
            inspect_metadata(job,progress)
        self.assertEqual(job.optional_item.call_count,2)
        self.assertEqual(outcomes["0"]["metadataAudit"],"path-missing")
        self.assertEqual(outcomes["1"]["metadataAudit"],"matches-later")
        self.assertTrue(all(o["outcome"]=="failed" and "written" not in o for o in outcomes.values()))

    def test_read_only_diagnosis_keeps_failed_outcome(self):
        from publication_audit import inspect_metadata
        from uuid import uuid5,UUID
        job=LibraryJob(self.state,Mock(),Mock())
        job.guard=Mock()
        job.checkpoint=Mock()
        job.optional_item=Mock(return_value=self.item)
        key=str(uuid5(UUID(job.job),"work"))
        state=dict(self.state,parent=job.job,job=key,stagedid="id",sourceitem="src",phase="verified")
        result=dict(outcome="failed",reason="PublishedVerificationMismatch",moveobserved=True,
                    child=key,**{"import":state})
        progress=dict(batch=dict(documents=[dict(id="src",path="file",workid="work")]),outcomes={"src":result})
        changed=dict(self.version,lastModifiedDateTime="2026-02-01T00:00:00Z")
        with patch("publication_audit.Trial",return_value=self.child):
            self.child.request=Mock(return_value={"value":[changed]})
            inspect_metadata(job,progress)
            inspect_metadata(job,progress)
        self.child.request.assert_called_once()
        job.checkpoint.assert_called_once()
        self.assertEqual(result["metadataAudit"],"utc")
        self.assertEqual(result["outcome"],"failed")

    def test_history_requires_all_labels_and_rejects_foreign_next_link(self):
        job=LibraryJob(self.state,Mock(),Mock())
        self.child.state.update(versionmode="history")
        self.child.request=Mock(return_value=dict(value=[self.version]))
        self.assertFalse(job.revalidate(self.child,self.item))
        self.child.request.return_value=dict(value=[dict(self.version,id="3.0")])
        self.assertTrue(job.revalidate(self.child,self.item))
        self.child.request.return_value["@odata.nextLink"]="https://example.com/content"
        self.assertFalse(job.revalidate(self.child,self.item))


class PublicationRateTests(TestCase):
    def test_durable_hour_and_lifetime_include_idle_periods(self):
        state=dict(kind="library",sync="current",phase="preparing",ratestart="60",failed="500")
        for minute in range(1,181):
            state.update(created=str(minute),updated=str(minute),writtenbytes=str(minute*10**9))
            record(state,minute*60)
            record(state,minute*60+10)
            if minute<=60:
                self.assertNotIn("hourrate",rates(state,minute*60))
        self.assertLessEqual(len(state["ratewindow"]),1344)
        self.assertEqual(rates(dict(state),10800)["hourrate"],dict(documents=2,gb=60))
        self.assertGreater(rates(state,10800)["jobrate"]["gb"],60)
        record(state,14400)
        self.assertEqual(rates(state,14400)["hourrate"]["gb"],0)
        state.update(created="0")
        record(state,14401)
        self.assertNotIn("hourrate",rates(state,14401))
