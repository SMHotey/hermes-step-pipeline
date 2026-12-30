# -*- coding: utf-8 -*-
"""Тесты SEO-вывода собранного сайта на stdlib `unittest`: sitemap, robots, RSS,
JSON-LD и canonical на каждой HTML-странице."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPEN_BRACES = chr(123) * 2
JSONLD_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
CANONICAL_RE = re.compile(r'<link rel="canonical" href="([^"]+)"')
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


class SeoOutputTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="seo-test-")
        cls.out = Path(cls.tmp.name) / "dist"
        cls.result = subprocess.run(
            [sys.executable, "-m", "sitegen", "--out", str(cls.out)],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        cls.site = json.loads((ROOT / "site.json").read_text(encoding="utf-8"))
        cls.site_url = str(cls.site.get("url") or "")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def _html_files(self) -> list[Path]:
        return sorted(self.out.rglob("*.html"))

    def test_seo_files_exist(self) -> None:
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        for name in ("sitemap.xml", "robots.txt", "feed.xml", "404.html"):
            self.assertTrue((self.out / name).is_file(), name)

    def test_sitemap_contains_home_and_not_404(self) -> None:
        root = ET.fromstring((self.out / "sitemap.xml").read_text(encoding="utf-8"))
        self.assertEqual(root.tag, "{" + SITEMAP_NS + "}urlset")
        locs = [(node.text or "").strip()
                for node in root.findall("{" + SITEMAP_NS + "}url/{" + SITEMAP_NS + "}loc")]
        self.assertIn(self.site_url + "/", locs)
        self.assertFalse(any(loc.endswith("/404.html") for loc in locs), locs)

    def test_robots_has_rules_and_sitemap(self) -> None:
        text = (self.out / "robots.txt").read_text(encoding="utf-8")
        lines = [line.strip() for line in text.splitlines()]
        self.assertIn("User-agent: *", lines)
        self.assertIn("Allow: /", lines)
        self.assertIn("Sitemap: " + self.site_url + "/sitemap.xml", lines)

    def test_every_page_has_jsonld_with_context(self) -> None:
        files = self._html_files()
        self.assertTrue(files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(OPEN_BRACES, text, path)
            found = JSONLD_RE.findall(text)
            self.assertTrue(found, path)
            data = json.loads(found[0])
            self.assertEqual(data.get("@context"), "https://schema.org", path)
            self.assertIsInstance(data.get("@graph"), list, path)

    def test_every_page_has_canonical(self) -> None:
        for path in self._html_files():
            text = path.read_text(encoding="utf-8")
            found = CANONICAL_RE.findall(text)
            self.assertEqual(len(found), 1, path)
            self.assertTrue(found[0].startswith(self.site_url), (path, found[0]))

    def test_feed_is_rss(self) -> None:
        root = ET.fromstring((self.out / "feed.xml").read_text(encoding="utf-8"))
        self.assertEqual(root.tag, "rss")
        self.assertEqual(root.get("version"), "2.0")


if __name__ == "__main__":
    unittest.main()
