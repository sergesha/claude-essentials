"""Check the shipped instructions. No model or live memory service required."""

from pathlib import Path
import re
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
SKILL = (PACKAGE / "skills/continuous-learning/SKILL.md").read_text()
COMMAND = (PACKAGE / "commands/learn.md").read_text()
PROMOTE = SKILL.split("## `/learn`", 1)[1].split("## Lifecycle", 1)[0]


class PromotionTests(unittest.TestCase):
    def test_command_forwards_flags_without_an_alternate_memory_workflow(self):
        self.assertIn("$ARGUMENTS", COMMAND)
        self.assertIn("continuous-learning", COMMAND)
        self.assertIn("--dry-run", COMMAND)
        self.assertNotRegex(COMMAND, r"\bmem_\w+")

    def test_preview_uses_only_tagged_list_calls(self):
        # A search hit refreshes its TTL, even when the caller never saves.
        preview = PROMOTE.split("### Full review")[0]
        self.assertEqual(set(re.findall(r"\bmem_\w+", preview)), {"mem_list"})
        self.assertIn('mem_list(tag="continuous-learning", limit=20', preview)
        self.assertRegex(preview, r"(?i)double the limit")
        self.assertIn("100", preview)
        self.assertIn("incomplete", preview)
        self.assertIn("--dry-run", preview)

    def test_capture_and_promotion_examples_preserve_the_same_area(self):
        calls = re.findall(r"`(mem_\w+)\((.*?)\)`", SKILL)
        self.assertCountEqual(
            [name for name, _ in calls],
            ["mem_search", "mem_save", "mem_list", "mem_search", "mem_delete"],
        )
        for name, arguments in calls:
            with self.subTest(tool=name, arguments=arguments):
                self.assertIn("**area", arguments)
                if name != "mem_delete":
                    tag = "tag" if name == "mem_list" else "tags"
                    self.assertIn(f'{tag}="continuous-learning"', arguments)

    def test_cleanup_requires_identified_and_approved_findings(self):
        self.assertNotIn("`mem_list`/`mem_search`", PROMOTE)
        self.assertIn('mem_search(query=label, tags="continuous-learning"', PROMOTE)
        self.assertIn("full UUID", PROMOTE)
        self.assertIn("commit succeeds", PROMOTE)
        self.assertIn("explicitly approved", PROMOTE)
        self.assertLess(PROMOTE.index("commit succeeds"), PROMOTE.index("mem_delete"))
