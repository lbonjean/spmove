import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from library_inventory import scan_group, select_tree, start_scan
from source_inventory import GRAPH


class ParallelInventoryTests(unittest.TestCase):
    def test_multiple_continuations_survive_restart_with_empty_and_nested_folders(self):
        class Source:
            def metadata(self, url):
                if "/root/children" in url:
                    return {"value":[dict(id=n,name=n,folder={},eTag="e") for n in "ABCD"]}
                if "/items/" in url:
                    n = url.split("/items/")[1].split("/")[0]
                    if n=="E":
                        return {"value":[]}
                    barrier.wait(timeout=3)
                    return {"value":[dict(id=n+"1",name="first",file={},eTag="e")],
                            "@odata.nextLink":GRAPH+"/next/"+n}
                n = url[-1]
                extra = [dict(id="E",name="empty",folder={},eTag="e")] if n=="C" else []
                return {"value":[dict(id=n+"2",name="last",file={},eTag="e"),*extra]}
        barrier = Barrier(4)
        scan, rows = start_scan("source"), []
        with ThreadPoolExecutor(max_workers=4) as pool:
            while scan["pending"]:
                rows.extend(scan_group(Source(),scan,pool))
                scan = json.loads(json.dumps(scan))
        selection = select_tree(rows,None)
        self.assertEqual(scan["documents"],8)
        self.assertEqual([x["path"] for x in selection["documents"]],[n+"/"+f for n in "ABCD" for f in ("first","last")])
        self.assertEqual(selection["folders"][-1]["path"],"C/empty")

    def test_one_failed_read_or_repeated_link_preserves_all_cursors(self):
        class Source:
            def metadata(self,url):
                if url.endswith("/broken"):
                    raise TimeoutError
                if url.endswith("/loop"):
                    return {"value":[],"@odata.nextLink":GRAPH+"/previous"}
                return {"value":[dict(id="1",name="ok",file={},eTag="e")]}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for tail,exception in [("broken",TimeoutError),("loop",ValueError)]:
                scan=start_scan("src")
                scan["pending"].append(["items/a","a/",["a"],GRAPH+"/"+tail,[GRAPH+"/previous"]])
                before=json.dumps(scan)
                with self.assertRaises(exception):
                    scan_group(Source(),scan,pool)
                self.assertEqual(before,json.dumps(scan))
