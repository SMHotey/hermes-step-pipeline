# -*- coding: utf-8 -*-
"""Тесты контент-кита собранного сайта на stdlib `unittest`: обязательные страницы,
реквизиты оператора на контактах и в политике, отсутствие заглушек в HTML."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPEN_BRACES = chr(123) * 2
STUB_RE = re.compile(r"(?<![a-z])(todo|tbd)(?![a-z])")

PAGES = (
    "index.html",
    "o-proekte/index.html",
    "kak-my-proveryaem/index.html",
    "kontakty/index.html",
    "politika-konfidencialnosti/index.html",
    "soglasie-na-obrabotku/index.html",
    "reklama-i-partnerskie-ssylki/index.html",
    "stati/kak-vybrat-partnerskuyu-programmu/index.html",
)


class ContentKitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="content-test-")
        cls.out = Path(cls.tmp.name) / "dist"
        cls.result = subprocess.run(
            [sys.executable, "-m", "sitegen", "--out", str(cls.out)],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
        cls.site = json.loads((ROOT / "site.json").read_text(encoding="utf-8"))
        cls.legal = cls.site.get("legal") or {}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_build_succeeds(self) -> None:
        self.assertEqual(self.result.returncode, 0, self.result.stderr)

    def test_required_pages_exist(self) -> None:
        for relative in PAGES:
            self.assertTrue((self.out / relative).is_file(), relative)

    def test_requisites_on_contacts_and_policy(self) -> None:
        self.assertTrue(self.legal.get("operator"))
        self.assertTrue(self.legal.get("email"))
        for slug in ("kontakty", "politika-konfidencialnosti"):
            text = (self.out / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn(self.legal["operator"], text, slug)
            self.assertIn(self.legal["email"], text, slug)

    def test_no_placeholders_or_stubs_in_html(self) -> None:
        files = sorted(self.out.rglob("*.html"))
        self.assertTrue(files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(OPEN_BRACES, text, path)
            lowered = text.casefold()
            self.assertNotIn("lorem ipsum", lowered, path)
            self.assertIsNone(STUB_RE.search(lowered), path)


if __name__ == "__main__":
    unittest.main()
