from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from selection_rules import Drive, Rules
from selection_fixtures import item
from document_import import ImportFailure


CASES = json.loads((Path(__file__).parents[2]/"frontend/tests/selection-cases.json").read_text())


def entry(key):
    return dict(CASES["entries"][key], id=key, drive=CASES["drive"])


def choice(key, include=True):
    return dict(entry(key), include=include)


def fixture_items():
    rows = {"root":item("root", None, folder=True, root={})}
    for key, row in CASES["entries"].items():
        if row["path"]:
            rows[key] = item(key,row["ancestors"][-1],row["path"][-1],row["kind"]=="folder")
    return rows


class RuleTests(TestCase):
    def setUp(self):
        self.reads = []
        self.items = fixture_items()

        def metadata(url):
            key = url.split("?")[0].split("/")[-1]
            self.reads.append(key)
            return self.items[key]
        self.source = Drive("src",metadata)

    def test_same_input_and_effective_outputs_as_browser(self):
        for case in CASES["cases"]:
            with self.subTest(case=case["name"]):
                choices = []
                for key, include in case["steps"]:
                    choices = [rule for rule in choices if key not in [rule["id"],*rule["ancestors"]]]
                    choices.append(choice(key, include))
                if not case["rules"]:
                    with self.assertRaises(ValueError):
                        Rules("src",choices)
                    continue
                rules = Rules("src", choices)
                self.assertEqual(rules.rules,[choice(*args) for args in case["rules"]])
                rules.verify(self.source, choices)
                for key in CASES["entries"]:
                    self.assertEqual(rules.matches(entry(key)),key in case["included"],key)
        self.assertEqual(self.reads.count("root"),1)
        self.assertEqual(self.reads.count("projects"),1)
        self.assertEqual(self.source.resolve("doc")["path"],["Projects","Read  me.md"])

    def test_empty_invalid_contradictory_duplicate_or_excessive_choices(self):
        include = choice("projects")
        for rules in (None, [], [choice("projects",False)], [dict(include,drive="else")], [include,include],
                      [include,choice("projects",False)], [dict(include,ancestors=["projects"])],
                      [dict(include,id="..")], [dict(include,path=["../Projects"])], [dict(include,include=1)],
                      [dict(include,unknown="other")], [dict(include,kind="other")],
                      [dict(include,path="projects")], [dict(include,path=["Projects"],ancestors=[])],
                      [include]*257):
            with self.subTest(rules=str(rules)[:100]), self.assertRaises(ValueError):
                Rules("src",rules)

    def test_exclusion_replaced_moved_or_ambiguous_never_broadens_scope(self):
        rules = Rules("src",[choice("projects"),choice("archive",False),choice("keep")])
        for change in (dict(id="new-archive"), dict(name="ARCHIVE"), dict(remoteItem={}),
                       dict(parentReference=dict(id="empty",driveId="src")),
                       dict(parentReference=dict(id="projects",driveId="other")),
                       dict(parentReference=dict(id="keep",driveId="src"))):
            with self.subTest(change=change):
                self.items["archive"]=dict(fixture_items()["archive"],**change)
                with self.assertRaisesRegex(ImportFailure,"SelectionReviewRequired"):
                    rules.verify(Drive("src",self.source.read))
        with self.assertRaises(ImportFailure):
            rules.matches(dict(entry("archive"),id="new-archive"))
        self.items["archive"] = fixture_items()["archive"]
        self.items["projects"]["name"]="Renamed"
        with self.assertRaises(ImportFailure):
            rules.verify(self.source)

    def test_cycle_foreign_drive_and_missing_implicit_parent(self):
        rules=Rules("src",[choice("keep")])
        for parent in ("missing","keep","archive"):
            self.items["projects"]["parentReference"]["id"]=parent
            with self.subTest(parent=parent),self.assertRaises(ImportFailure):
                rules.verify(Drive("src",self.source.read))
        self.items["projects"]["parentReference"]=dict(id="root",driveId="other")
        with self.assertRaises(ImportFailure):
            rules.verify(Drive("src",self.source.read))

    def test_large_validation_uses_bounded_independent_gets_and_shares_actual_parents(self):
        requests = []
        for i in range(256):
            key = "entry-"+str(i)
            self.items[key] = item(key,"projects",key)
            requests.append(dict(choice("doc"),id=key,path=["Projects",key]))
        rules = Rules("src",requests)
        reader = SimpleNamespace(metadata=self.source.read)
        source = Drive.runtime("src",reader)
        with patch("selection_rules.graph_metadata.readers",return_value=nullcontext(reader)) as readers, \
                patch("selection_rules.ThreadPoolExecutor",wraps=ThreadPoolExecutor) as pool:
            rules.verify(source)
            rules.verify(source)
            readers.assert_called_once_with(reader)
            pool.assert_called_once_with(max_workers=4)
        self.assertEqual(len(self.reads),258)
        self.assertEqual(self.reads.count("root"),1)
        self.assertEqual(self.reads.count("projects"),1)

    def test_throttling_stops_the_next_group_and_discards_partial_observations(self):
        requests = [choice(key) for key in ("projects","keep","empty","doc","archive","other")]
        def metadata(url):
            row = self.source.read(url)
            if row["id"]=="projects":
                raise HTTPError(url,429,"",{},None)
            return row
        source = Drive("src",metadata)
        with self.assertRaises(HTTPError):
            Rules("src",requests).verify(source,requests)
        self.assertEqual(set(source.cache),{"root"})
        self.assertEqual(source.pending,{})
        self.assertLessEqual(len(self.reads),5)
        self.assertNotIn("other",self.reads)
