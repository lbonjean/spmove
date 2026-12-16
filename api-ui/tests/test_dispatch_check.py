from unittest import TestCase
from unittest.mock import Mock
from urllib.error import HTTPError

from source_inventory import GRAPH
from document_import import ImportFailure,verify_before_dispatch


class DispatchCheckTests(TestCase):
    def setUp(self):
        self.items=[dict(id=str(i),eTag="tag"+str(i)) for i in range(199)]
        self.members=[Mock(state=dict(sourceitem=r["id"],sourceetag=r["eTag"],sourcedrive="drive"))
                      for r in self.items]
        self.work={}
        self.progress=dict(package=self.work,batch=dict(documents=[
            dict(id=r["id"],etag=r["eTag"],deltaparent="folder",parentcount=5900) for r in self.items]))
        self.source=Mock()
        self.base=GRAPH+"/drives/drive/items/folder"
        self.next=self.base+"/children?$skiptoken=next"
        self.folder=dict(id="folder",folder=dict(childCount=5900))

    def test_graph_literal_drive_punctuation_keeps_the_exact_folder_and_query(self):
        for member in self.members:
            member.state["sourcedrive"]="b!library"
        link=self.next.replace("/drive/","/b!library/")+"%21%2F"
        self.source.metadata.side_effect=[{"value":self.items[:101],"@odata.nextLink":link},
                                          {"value":self.items[101:]}]
        verify_before_dispatch(self.source,self.members,self.progress)
        self.assertIn("/b%21library/",self.source.metadata.call_args_list[0].args[0])
        self.source.metadata.assert_called_with(link)
        self.assertEqual(self.work["sourcecheck"],dict(requests=2,matched=199))

    def test_punctuation_never_permits_a_different_origin_drive_or_folder(self):
        from source_inventory import children_page
        root=self.base.replace("/drive/","/b%21library/")+"/children"
        literal=root.replace("%21","!")
        for path in (literal.replace("graph.microsoft.com","other.invalid"),
                     literal.replace("library","foreign"),literal.replace("folder","other"),
                     literal+"/../children",literal.replace("!","%2521"),literal+"#"):
            self.assertFalse(children_page(root,path+"?token=next"))
        for suffix in ("","?","?token=next#","?token=next\r\n"):
            self.assertFalse(children_page(root,literal+suffix))

    def test_exact_etag_observations_and_unlisted_or_changed_direct_checks(self):
        first=self.items[:100]
        second=self.items[101:]+[dict(self.items[100],eTag="different")]
        def fetch(url):
            if url==self.next:
                return dict(value=second)
            if url.startswith(self.base+"/children?"):
                return {"value":first[1:],"@odata.nextLink":self.next}
            key=url.split("/items/")[1].split("?")[0]
            return self.items[int(key)]
        self.source.metadata.side_effect=fetch
        verify_before_dispatch(self.source,self.members,self.progress)
        self.assertEqual(self.work["sourcecheck"],dict(requests=2,matched=197))
        self.assertEqual(self.source.metadata.call_count,4)
        self.source.metadata.side_effect=lambda url: (dict(eTag="new") if "/items/100?" in url else fetch(url))
        with self.assertRaisesRegex(ImportFailure,"SourceChangedSincePreview") as error:
            verify_before_dispatch(self.source,self.members,self.progress)
        self.assertEqual(error.exception.member_index,100)

    def test_hostile_links_repeated_identity_and_oversized_folder_force_direct_reads(self):
        for folder,page in ((self.folder,{"value":self.items,"@odata.nextLink":"https://other.invalid"}),
                            (self.folder,{"value":self.items+[self.items[0]]}),
                            (dict(id="folder",folder=dict(childCount=99999)),None)):
            for row in self.progress["batch"]["documents"]:
                row["parentcount"]=folder["folder"]["childCount"]
            calls=[]
            def fetch(url):
                self.assertTrue(url.startswith(GRAPH+"/drives/drive/items/"))
                if url.startswith(self.base+"/children?"):
                    self.assertIsNotNone(page)
                    return page
                key=url.split("/items/")[1].split("?")[0]
                calls.append(key)
                return self.items[int(key)]
            self.source.metadata.side_effect=fetch
            verify_before_dispatch(self.source,self.members,self.progress)
            self.assertCountEqual(calls,[r["id"] for r in self.items])
            self.assertEqual(self.work["sourcecheck"]["matched"],0)

    def test_small_group_requires_direct_confirmation_of_missing_member(self):
        for row in self.progress["batch"]["documents"][:8]:
            row["parentcount"]=999
        self.source.metadata.side_effect=[dict(value=self.items[:7]),dict(eTag="changed")]
        with self.assertRaisesRegex(ImportFailure,"SourceChangedSincePreview") as error:
            verify_before_dispatch(self.source,self.members[:8],self.progress)
        self.assertEqual(error.exception.member_index,7)
        self.assertEqual(self.work["sourcecheck"],dict(requests=1,matched=7))
        self.source.metadata.assert_called_with(GRAPH+"/drives/drive/items/7?$select=eTag")

    def test_throttle_is_never_replaced_by_individual_checks(self):
        self.source.metadata.side_effect=HTTPError(GRAPH,429,"quota",{},None)
        with self.assertRaises(HTTPError):
            verify_before_dispatch(self.source,self.members,self.progress)
        self.source.metadata.assert_called_once()

    def test_unknown_or_large_parent_never_hides_a_smaller_eligible_group(self):
        rows=self.progress["batch"]["documents"]
        for row in rows[:150]:
            row["parentcount"]=20000
        for row in rows[150:180]:
            del row["parentcount"]
        for row in rows[180:]:
            row.update(deltaparent="small",parentcount=19)
        def fetch(url):
            if "/children?" in url:
                self.assertIn("/items/small/children?",url)
                return {"value":self.items[180:]}
            return self.items[int(url.split("/items/")[1].split("?")[0])]
        self.source.metadata.side_effect=fetch
        verify_before_dispatch(self.source,self.members,self.progress)
        self.assertEqual(self.work["sourcecheck"],dict(requests=1,matched=19))
        self.assertEqual(self.source.metadata.call_count,181)

    def test_large_mail_folder_limits_and_fallback_for_partial_or_changed_members(self):
        self.progress["sync"]=dict(mode="current")
        for member,row in zip(self.members,self.progress["batch"]["documents"]):
            member.state["trustImport"]=True
            row.update(parentcount=11867,path=row["id"]+".eml")
        pages=[]
        def fetch(url):
            if "/children?" in url:
                pages.append(url)
                return {"value":self.items[:99],"@odata.nextLink":self.next+str(len(pages))} if len(pages)==1 else {
                    "value":[],"@odata.nextLink":self.next+str(len(pages))}
            return self.items[int(url.split("/items/")[1].split("?")[0])]
        self.source.metadata.side_effect=fetch
        verify_before_dispatch(self.source,self.members,self.progress)
        self.assertEqual(self.work["sourcecheck"],dict(requests=16,matched=0))
        self.assertEqual(self.source.metadata.call_count,16+len(self.items))
        for count,limit in ((15985,17),(22837,23),(24*999+1,0),(31*999+1,0)):
            with self.subTest(count=count):
                pages.clear()
                for row in self.progress["batch"]["documents"]:
                    row["parentcount"]=count
                verify_before_dispatch(self.source,self.members,self.progress)
                self.assertEqual(self.work["sourcecheck"],dict(requests=limit,matched=0))
        for row in self.progress["batch"]["documents"]:
            row["parentcount"]=11867
        self.members[3].state["trustImport"]=False
        verify_before_dispatch(self.source,self.members,self.progress)
        self.assertEqual(self.work["sourcecheck"],dict(requests=0,matched=0))
        self.members[3].state["trustImport"]=True
        self.source.metadata.side_effect=[{"value":self.items[:-1]},dict(eTag="new")]
        with self.assertRaisesRegex(ImportFailure,"SourceChangedSincePreview"):
            verify_before_dispatch(self.source,self.members,self.progress)

    def test_incomplete_listing_obeys_request_budget_and_never_approves_partial_hits(self):
        pages=[]
        def fetch(url):
            if url.startswith(self.base+"/children?"):
                pages.append(url)
                return {"value":[self.items[len(pages)]],"@odata.nextLink":self.next+str(len(pages))}
            return self.items[int(url.split("/items/")[1].split("?")[0])]
        self.source.metadata.side_effect=fetch
        verify_before_dispatch(self.source,self.members,self.progress)
        self.assertEqual(len(pages),8)
        self.assertEqual(self.source.metadata.call_count,8+len(self.items))
        self.assertEqual(self.work["sourcecheck"]["matched"],0)
