from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from library_package import verify_member
from source_inventory import GRAPH
from staging_index import attach, listing, take_observation
from trial_import import Trial, TrialError


class StagingIndexTests(TestCase):
    def setUp(self):
        self.package=Mock(state=dict(destdrive="dst",phase="imported",versionmode="current",importid="ok"))
        self.package.prepared_package=True
        self.package.saved.return_value={"id":"folder"}
        self.items=[dict(id=str(n),name=f"{n}.txt",file={},size=3,eTag="v1",cTag="content",
                         parentReference=dict(id="folder",driveId="dst"),
                         sharepointIds=dict(listItemUniqueId=str(uuid4()))) for n in range(249)]
        self.children=[Trial(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",
                                  versionmode="current",file=item["name"],package="pkg"),Mock(),Mock())
                       for item in self.items]
        self.pending=[({},child) for child in self.children]
        self.next=GRAPH+"/drives/dst/items/folder/children?$skiptoken=next"
        self.intent=dict(name="0.txt",driveId="dst",folderId="folder",siteId="site",
                         target=dict(fileId=self.items[0]["sharepointIds"]["listItemUniqueId"]))

    def test_short_tilde_package_uses_its_bound_original_leaf_without_a_path_lookup(self):
        from staging_index import staged_by_name
        child=self.children[0]
        child.state.update(file="file~1.cab",sync="current",trustImport=True,destdrive="dst")
        intent=dict(self.intent,name=child.state["file"])
        item=dict(self.items[0],name=intent["name"])
        self.package.request.return_value={"value":[item]}
        attach(self.package,self.pending[:1])
        self.assertEqual(take_observation(child,intent),item)
        child.request=Mock(return_value={"value":[item]})
        self.assertEqual(staged_by_name(child,intent),item)
        self.assertIn("/items/folder/children?",child.request.call_args.args[1])
        self.assertNotIn("~",child.request.call_args.args[1])
        child.state["stagedid"]="other"
        with self.assertRaisesRegex(TrialError,"StagedIdentityMismatch"):
            staged_by_name(child,intent)
        for change in ({"parentReference":{"id":"else","driveId":"dst"}},{"sharepointIds":{}},
                       {"name":"FILE~1.cab"},{"remoteItem":{"id":"other"}}):
            child.request.return_value={"value":[dict(item,**change)]}
            self.assertIsNone(staged_by_name(child,intent))

    def test_number_observation_requires_complete_guid_binding_and_original_order(self):
        from uuid import UUID,uuid5
        from staging_index import observe_numbers
        members=self.pending[:8]
        work=dict(firstNumber=880,ids=[str(n) for n in range(8)])
        self.package.progress={"package":work}
        index={}
        for n,(_,child) in enumerate(members):
            child.state["sourceitem"]=str(n)
            identity=str(uuid5(UUID(child.job),child.state["file"]))
            index[n]={"sharepointIds":dict(listItemId=str(880+n+(100 if n==5 else 0)),listItemUniqueId=identity)}
        observe_numbers(self.package,members[:-1],index)
        observe_numbers(self.package,list(reversed(members)),index)
        for change in (dict(listItemUniqueId=str(uuid4())),dict(listItemId="880"),dict(listItemId="bad")):
            with patch.dict(index[1]["sharepointIds"],change):
                observe_numbers(self.package,members,index)
        self.assertNotIn("renumbered",work)
        observe_numbers(self.package,members,dict(reversed(index.items())))
        self.assertEqual(work["renumbered"],1)
        self.assertEqual((work["lowestNumber"],work["highestNumber"],work["outsideRange"]),(880,985,1))
        self.assertEqual(work["ids"],[str(n) for n in range(8)])

    def test_paged_folder_read_never_transfers_unverified_identity_or_aliases(self):
        self.package.request.side_effect=[{"value":self.items[:200],"@odata.nextLink":self.next},
                                          {"value":self.items[200:]}]
        self.children[1].metadata_only=True
        self.children[2].state["file"]="section.one"
        attach(self.package,self.pending)
        self.assertEqual(self.package.request.call_count,2)
        self.assertEqual(take_observation(self.children[0],self.intent),self.items[0])
        self.assertIsNone(take_observation(self.children[0],self.intent))
        for child in self.children[1:3]:
            self.assertNotIn("staged_observation",vars(child))
        for change in (dict(name="alias"),dict(folderId="other"),dict(driveId="other"),
                       dict(target=dict(fileId=str(uuid4())))):
            self.children[0].staged_observation=self.items[0]
            self.assertIsNone(take_observation(self.children[0],dict(self.intent,**change)))

    def test_duplicate_foreign_and_untrusted_continuations_fall_back_without_following(self):
        first=self.items[0]
        for page in ({"value":[first,first]}, {"value":[dict(first,remoteItem={"id":"x"})]},
                     {"value":[dict(first,parentReference=dict(id="other",driveId="dst"))]},
                     {"value":[first],"@odata.nextLink":"https://other.invalid/token"},
                     {"value":[first],"@odata.nextLink":GRAPH+"/drives/other/items/folder/children?x"}):
            self.package.request=Mock(return_value=page)
            self.assertEqual(listing(self.package),{})
            self.package.request.assert_called_once()
        self.package.request=Mock(side_effect=TrialError("HTTP429"))
        with self.assertRaises(TrialError):
            attach(self.package,self.pending)
        self.package.state["partial"]=True
        attach(self.package,self.pending)
        self.package.request.assert_called_once()

    def test_staged_listing_still_hashes_and_retries_drift_once_using_direct_lookup(self):
        child=self.children[0]
        child.guard=Mock()
        child.guard.pressure.destination_reads=Mock()
        row=dict(label="1.0",authorId="author",utc="2026-01-01T00:00:00Z",sha256="a"*64,bytes=3)
        records={"intent.json":self.intent,"inventory.json":{"revisions":[row]},
                 "resolutions.json":{"1.0":{"destinationAuthorId":"author"}}}
        child.saved=Mock(side_effect=records.__getitem__)
        child.report=Mock()
        child.request=Mock(return_value=dict(self.items[0],eTag="fresh"))
        self.package.request.return_value={"value":self.items}
        with patch("trial_import.inventory") as read:
            attach(self.package,self.pending)
            read.return_value={"revisions":[dict(row,sha256="b"*64)]}
            result=verify_member(child)
            self.assertEqual(result["phase"],"mismatch")
            child.request.assert_not_called()
            self.assertEqual(read.call_args.kwargs["staged_item"],self.items[0])
            attach(self.package,self.pending)
            read.side_effect=[ValueError("Source file changed during inventory"),{"revisions":[row]}]
            result=verify_member(child)
            self.assertEqual(result["phase"],"verified")
            self.assertEqual(result["destinationetag"],"fresh")
            self.assertNotIn("listed",result)
            child.request.assert_called_once()

    def test_publication_refresh_requires_acknowledged_verified_package(self):
        from staging_index import publication_index
        self.package.state.update(sync="current")
        progress=dict(package={"import":self.package.state},outcomes={i:{} for i in range(8)})
        self.assertEqual(publication_index(self.package,progress),{})
        self.package.state.update(phase="verified")
        self.package.request.return_value={"value":self.items}
        self.assertEqual(len(publication_index(self.package,progress)),249)
        self.package.request.assert_called_once()
        progress["outcomes"][1].update(publishing=True)
        self.assertEqual(publication_index(self.package,progress),{})
        progress["outcomes"][1].clear()
        self.package.state.update(partial=True)
        self.assertEqual(publication_index(self.package,progress),{})

    def test_publication_hint_requires_matching_guid_parent_etag_size_and_content_proof(self):
        from staging_index import publication_item
        child=self.children[0]
        child.state.update(destdrive="dst",destinationetag="v1",contentproof=dict(id="0",etag="v1",ctag="content"))
        row=dict(path="sub/0.txt",versions=[dict(bytes=3)])
        def lookup(**changes):
            return publication_item({"0.txt":dict(self.items[0],**changes)},child,self.intent,row)
        self.assertEqual(lookup(),self.items[0])
        for change in (dict(id="other"),dict(eTag="v2"),dict(cTag="other"),dict(size=4),
                       dict(sharepointIds=dict(listItemUniqueId=str(uuid4()))),
                       dict(parentReference=dict(id="another",driveId="dst"))):
            self.assertIsNone(lookup(**change))
        del child.state["contentproof"]
        self.assertIsNone(lookup())
        child.state.update(trustImport=True,stagedid="0")
        self.assertEqual(lookup(),self.items[0])
        for name in ("0.JPG","0.jpeg","0.png","0.AVI","0.MP4","0.Mov","0.MTS","0.m2ts"):
            item=dict(self.items[0],name=name)
            self.assertIsNone(publication_item({name:item},child,dict(self.intent,name=name),
                                               dict(row,path="sub/"+name)))
        row["path"]="sub/other.txt"
        self.assertIsNone(lookup())

    def test_move_reads_current_media_by_id_only_with_exact_staging_membership(self):
        from staging_index import current_media
        job=Mock(state=dict(destdrive="dst"))
        child=self.children[0]
        child.state.update(sync="current",trustImport=True,stagedid="0",destdrive="dst",
                           phase="verified",destinationetag="v1")
        for name in ("0.png","0.MP4","0.Mov","0.MTS","0.m2ts"):
            row=dict(path="sub/"+name,versions=[dict(bytes=3)])
            intent=dict(self.intent,name=name)
            current=dict(self.items[0],name=name,eTag="v2")
            job.request.return_value=current
            self.assertEqual(current_media(job,child,intent,row),current)
            self.assertTrue(job.request.call_args.args[1].startswith(GRAPH+"/drives/dst/items/0?$select="))
            self.assertNotIn("staged_observation",vars(child))
        for change in (dict(id="other"),dict(name="else"),dict(parentReference={}),
                       dict(parentReference=dict(id="another",driveId="dst")),
                       dict(sharepointIds=dict(listItemUniqueId=str(uuid4()))),dict(size=4),
                       dict(file=None),dict(remoteItem={}),dict(folder={}),dict(eTag="")):
            job.request.return_value=dict(current,**change)
            with self.assertRaisesRegex(TrialError,"StagedIdentityMismatch"):
                current_media(job,child,intent,row)
        job.request.reset_mock()
        for change in (dict(sync="history"),dict(trustImport=False),dict(stagedid=""),dict(phase="failed")):
            self.assertIsNone(current_media(job,Mock(state=dict(child.state,**change)),intent,row))
        job.request.assert_not_called()

    def test_media_refusal_is_classified_with_no_second_write(self):
        from library_job import LibraryJob
        child=self.children[0]
        child.state.update(sync="current",trustImport=True,stagedid="0",destdrive="dst",
                           phase="verified",destinationetag="v1")
        child.saved=Mock(return_value=dict(self.intent,name="0.mp4"))
        job=LibraryJob(dict(child.state),Mock(),Mock())
        job.revalidate=Mock(return_value=True)
        row=dict(path="sub/0.mp4",id="item",versions=[dict(bytes=3)])
        current=dict(self.items[0],name="0.mp4",eTag="v2")
        for response,kind in ((dict(current,eTag="v3"),"metadata"),(dict(current,cTag="new"),"content"),
                              (dict(current,id="other"),"identity"),(TrialError("HTTP404"),"unavailable")):
            outcome={}
            progress=dict(inline=True,folders={"sub":{"id":"final"}},outcomes={"item":outcome})
            job.request=Mock(side_effect=[current,TrialError("HTTP412"),response])
            job.publish(row,progress,child,None)
            self.assertEqual(outcome["moveObservation"],kind)
            self.assertEqual(outcome["outcome"],"conflicted")
            self.assertEqual(outcome["conflictStage"],"moveHTTP412")
            self.assertNotIn("written",outcome)
            self.assertEqual([x.args[0] for x in job.request.call_args_list],
                             ["read-staged-file","publish-new-file","read-staged-file"])
            self.assertEqual(job.request.call_args_list[1].kwargs["etag"],"v2")
        self.assertEqual(job.revalidate.call_count,4)
