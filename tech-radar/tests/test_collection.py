import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

SKILLS = Path(__file__).resolve().parents[1] / "skills"


class CollectionTests(unittest.TestCase):
    def test_flash_thresholds(self):
        app = runpy.run_path(str(SKILLS / "render-dashboard/render.py"))["APP"]
        js = """
const window={__RADAR__:{radar_hits:[]}};
for (const stance of ['context','competitor'])
  for (const temperature of [2,3,4]) {
    window.__RADAR__.radar_hits=[{topic:'db',stance,temperature,match:80}];
    console.log(radar().flashGroups().length);
  }
"""
        self.assertEqual(subprocess.check_output(["node", "-e", app + js], text=True).split(),
                         ["0", "0", "1", "0", "1", "1"])

    def test_recurring_collection(self):
        helper = runpy.run_path(str(SKILLS / "collect-news/collection.py"))
        items = [dict(topic="db", url=f"https://example.org/post?id={i}", title="T",
                      snippet="first", tags=["db", "en"]) for i in range(31)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def prepare(rows):
                return helper["prepare"](rows, root)
            rows = prepare(items + [dict(items[0], url=items[0]["url"] + "&utm_source=x")])
            self.assertEqual(len(rows), 31)
            self.assertNotEqual(rows[0]["batch"], rows[-1]["batch"])
            self.assertEqual(rows[0]["tags"], "db,en," + rows[0]["batch"])
            self.assertEqual(len(prepare(items)), 31)  # a crash before publication
            report = dict(generated_at="2026-12-17T10:00:00Z", radar_hits=rows,
                          hot_news={}, research=[])
            first = helper["publish"](report, root)
            self.assertEqual(prepare(items), [])
            changed = prepare([dict(items[0], snippet="corrected")])
            self.assertEqual(len(changed), 1)
            second = helper["publish"](dict(report, radar_hits=[], hot_news={"db":changed}), root)
            self.assertNotEqual(first, second)
            self.assertEqual(len(json.loads(first.read_text())["radar_hits"]), 31)
            self.assertEqual((root/"radar-latest.json").read_bytes(), second.read_bytes())
            parse = runpy.run_path(str(SKILLS / "show-result/show.py"))["parse_stamp"]
            self.assertIsNotNone(parse(second.name))

    def test_correction_on_shorter_duplicate_and_report_retry(self):
        helper = runpy.run_path(str(SKILLS / "collect-news/collection.py"))
        item = dict(topic="db", title="T", url="https://example.org/a", tags=[], snippet="long")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def rows(digest):
                return helper["prepare"]([item, dict(item, snippet="x", content_sha256=digest)], root)
            report = dict(generated_at="2026-12-17T10:00:00Z", radar_hits=rows("a"*64))
            path = helper["publish"](report, root)
            self.assertEqual(path, helper["publish"](report, root))
            self.assertEqual(rows("a"*64), [])
            self.assertEqual(len(rows("b"*64)), 1)
