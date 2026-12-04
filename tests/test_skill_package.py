import re
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "skills" / "a-share-macro-sector"


class SkillPackagingTest(unittest.TestCase):
    def test_all_local_markdown_targets_travel_with_the_skill(self):
        for scope in (PACKAGE, ROOT / "evals"):
            for source in scope.rglob("*.md"):
                for target in re.findall(r"\]\(([^)\s]+)\)", source.read_text(encoding="utf-8")):
                    parsed = urlsplit(target)
                    if parsed.scheme or not parsed.path:
                        continue
                    with self.subTest(source=source.name, target=target):
                        resolved = (source.parent / unquote(parsed.path)).resolve()
                        self.assertTrue(resolved.is_file(), resolved)
                        home = PACKAGE if scope == PACKAGE else ROOT
                        self.assertIn(home, resolved.parents)

    def test_each_handbook_is_reachable_from_entrypoint(self):
        pending = [PACKAGE / "SKILL.md"]
        seen = set()
        while pending:
            page = pending.pop().resolve()
            if page in seen:
                continue
            seen.add(page)
            for target in re.findall(r"\]\(([^)\s]+\.md)\)", page.read_text(encoding="utf-8")):
                if not urlsplit(target).scheme:
                    pending.append(page.parent / target)
        self.assertTrue(set((PACKAGE / "references").rglob("*.md")) <= seen)
