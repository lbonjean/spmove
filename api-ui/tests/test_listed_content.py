from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from listed_content import Listing


HOST="tenant.sharepoint.com"
BASE="https://graph.microsoft.com/v1.0/drives/d/items/"
ROUTE="/sites/source/_layouts/15/download.aspx"


def path(key,signature="temporary"):
    return ROUTE+"?UniqueId="+str(UUID(int=int(key)+1))+"&Translate=false&tempauth="+signature+"&ApiVersion=2.0"


def item(key):
    return {"@microsoft.graph.downloadUrl":"https://"+HOST+path(key),
            "sharepointIds":{"listItemUniqueId":str(UUID(int=int(key)+1))}}


class ListingTests(TestCase):
    def setUp(self):
        self.listing=Listing(HOST,BASE)
        self.keys=[str(i) for i in range(64)]
        self.pilots={"0","32","63"}

    def offer(self):
        for key in self.keys:
            self.listing.offer(key,item(key))

    def activate(self):
        for key in self.pilots:
            self.listing.observe(self.listing.content(key),path(key,"independent"))
        self.listing.activate(self.pilots)

    def test_scoped_delivery_uses_each_path_at_most_once_and_never_uses_pilot_urls(self):
        self.offer()
        self.assertIsNone(self.listing.take(self.listing.content("1")))
        self.activate()
        self.assertTrue(self.listing.active)
        self.assertIsNone(self.listing.take(self.listing.content("0")))
        self.assertEqual(self.listing.take(self.listing.content("1")),path("1"))
        self.assertIsNone(self.listing.take(self.listing.content("1")))
        self.assertIsNone(self.listing.take(BASE.replace("/d/","/other/")+"2/content"))
        self.listing.clear()
        self.assertFalse(self.listing.paths)
        self.assertFalse(self.listing.offered)
        self.assertFalse(self.listing.confirmed)
        self.assertFalse(self.listing.active)

    def test_expired_location_is_dropped_before_use(self):
        self.offer()
        self.activate()
        with patch("listed_content.monotonic",return_value=self.listing.deadline):
            self.assertIsNone(self.listing.take(self.listing.content("3")))
        self.assertNotIn(self.listing.content("3"),self.listing.paths)

    def test_only_fixed_categories_count_rejections(self):
        field="@microsoft.graph.downloadUrl"
        self.listing.offer("4",{})
        self.listing.offer("4",{field:"https://other.invalid/private"})
        self.listing.offer("4",{field:"https://"+HOST+"/private"})
        self.listing.offer("4",dict(item("4"),**{field:item("4")[field]+"&sensitiveName=private"}))
        self.listing.offer("4",dict(item("4"),**{field:item("5")[field]}))
        self.assertEqual(self.listing.rejected,dict(missingLocation=1,differentOrigin=1,
                         missingItemId=1,extraParameters=1,differentItemId=1))
        self.assertFalse(self.listing.paths)

    def test_unrelated_or_ambiguous_paths_never_become_credentials(self):
        url=item("3")["@microsoft.graph.downloadUrl"]
        for bad in (url.replace("https:","http:"),url.replace(HOST,HOST+".invalid"),
                    url.replace(HOST,"who@"+HOST),url.replace(HOST,HOST+":443"),
                    url.replace(ROUTE,"/sites/source/../_layouts/15/download.aspx"),
                    url.replace(ROUTE,"//cdn.invalid/_layouts/15/download.aspx"),
                    url.replace(ROUTE,"/_api/site"),url.replace("tempauth","other"),
                    url+"#fragment",url+"\\x",url+"\n",url+"&UniqueId=something",
                    url+"&url=evil",url+"&TeMpAuTh=another",url+"a"*16384,
                    item("4")["@microsoft.graph.downloadUrl"],None):
            value=item("3")
            value["@microsoft.graph.downloadUrl"]=bad
            self.listing.offer("3",value)
            self.assertFalse(self.listing.paths)

    def test_duplicate_guid_or_distinct_site_path_stops_entire_optimization(self):
        self.offer()
        self.listing.offer("other",item("3"))
        self.activate()
        self.assertFalse(self.listing.active)
        self.listing=Listing(HOST,BASE)
        self.offer()
        self.listing.observe(self.listing.content("0"),path("0").replace("/source/","/other/"))
        self.activate()
        self.assertFalse(self.listing.active)

    def test_incomplete_coverage_or_missing_pilot_stays_on_graph(self):
        self.offer()
        self.listing.observe(self.listing.content("0"),path("0"))
        self.listing.activate(self.pilots)
        self.assertFalse(self.listing.active)
        self.listing=Listing(HOST,BASE)
        self.keys.remove("8")
        self.offer()
        self.activate()
        self.assertFalse(self.listing.active)

    def test_one_unrelated_site_route_blocks_every_temporary_location(self):
        self.offer()
        other=item("700")
        key="@microsoft.graph.downloadUrl"
        other[key]=other[key].replace("/source/","/other/")
        self.listing.offer("700",other)
        self.activate()
        self.assertFalse(self.listing.active)
        self.assertFalse(self.listing.paths)
