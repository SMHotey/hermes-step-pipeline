# -*- coding: utf-8 -*-
"""Тесты собранного сайта на stdlib `unittest`: сборка во временный каталог, маршруты,
отсутствие неподставленных плейсхолдеров, `title` и ровно один `h1` на странице."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPEN_BRACES = chr(123) * 2


class SiteBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="site-test-")
        cls.out = Path(cls.tmp.name) / "dist"
        cls.result = subprocess.run(
            [sys.executable, "-m", "sitegen", "--out", str(cls.out)],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        cls.partners = json.loads(
            (ROOT / "data" / "partners.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_build_succeeds(self) -> None:
        self.assertEqual(self.result.returncode, 0, self.result.stderr)

    def test_index_and_404_exist(self) -> None:
        self.assertTrue((self.out / "index.html").is_file())
        self.assertTrue((self.out / "404.html").is_file())

    def test_auto_pages_and_styles(self) -> None:
        self.assertTrue((self.out / "programy" / "index.html").is_file())
        self.assertTrue((self.out / "stati" / "index.html").is_file())
        self.assertTrue((self.out / "static" / "site.css").is_file())

    def test_program_pages_exist(self) -> None:
        self.assertTrue(self.partners)
        for entry in self.partners:
            page = self.out / "programy" / entry["id"] / "index.html"
            self.assertTrue(page.is_file(), page)
            text = page.read_text(encoding="utf-8")
            self.assertIn("<title>", text)
            self.assertEqual(text.count("<h1"), 1, page)

    def test_all_html_have_title_single_h1_and_no_placeholders(self) -> None:
        files = sorted(self.out.rglob("*.html"))
        self.assertTrue(files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(OPEN_BRACES, text, path)
            self.assertIn("<title>", text, path)
            self.assertEqual(text.count("<h1"), 1, path)

    def test_no_placeholder_anywhere_in_output(self) -> None:
        for path in self.out.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn(OPEN_BRACES, text, path)


if __name__ == "__main__":
    unittest.main()
