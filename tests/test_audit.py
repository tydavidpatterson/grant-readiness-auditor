import csv
import json
from pathlib import Path
import tempfile
import unittest

from audit import Auditor, Response, normalize, PageParser, safe_cell, write_report

ROOT = "https://museum.example/"
ROBOTS = "User-agent: *\nDisallow: /private\nSitemap: https://museum.example/sitemap.xml\n"
HOME = """<!doctype html><html><head><title>Example Community Museum</title>
<meta name="description" content="A museum"><meta name="viewport" content="width=device-width"></head>
<body><header>Menu</header><main><h1>Our mission</h1><p>We are a nonprofit preserving local history.</p>
<a href="/missing">Exhibits</a><a href="/private">Private</a><a href="/about">About</a>
<a href="/cart?add-to-cart=1">Cart</a><a href="https://external.example">Outside</a>
<a href="#">Donate</a><img src="http://museum.example/photo.jpg"></main></body></html>"""
ABOUT = """<html><head><title>Sample Page</title></head><body><p>Lorem ipsum</p></body></html>"""
SITEMAP = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://museum.example/about</loc></url><url><loc>https://museum.example/private</loc></url>
</urlset>"""


class FakeFetcher:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []
        self.delay = 1
    def get(self, url, permitted=None):
        self.calls.append(url)
        return self.responses.get(url, Response(url, 404))


def run_fixture(limit=10):
    f = FakeFetcher({
        ROOT + "robots.txt": Response(ROOT+"robots.txt", 200, ROBOTS, "text/plain"),
        ROOT + "sitemap.xml": Response(ROOT+"sitemap.xml", 200, SITEMAP, "application/xml"),
        ROOT: Response(ROOT, 200, HOME, "text/html", .15),
        ROOT + "about": Response(ROOT+"about", 200, ABOUT, "text/html"),
        ROOT + "missing": Response(ROOT+"missing", 404),
    })
    return Auditor(ROOT, limit, fetcher=f).run(), f


class TestAudit(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(normalize("/about#details", ROOT), ROOT+"about")
        self.assertIsNone(normalize("https://user:pass@museum.example/"))
        self.assertIsNone(normalize("/cart?add=1", ROOT))
        self.assertIsNone(normalize("mailto:hi@example.org", ROOT))
        self.assertIsNone(normalize("https://museum.example:8443/"))
    def test_scope_and_robots(self):
        a, f = run_fixture()
        self.assertNotIn(ROOT+"private", f.calls)
        self.assertNotIn("https://external.example/", f.calls)
        self.assertFalse(any("cart" in url for url in f.calls))
        self.assertEqual(a.skipped["robots"], 1)
        self.assertTrue(any(x.state == "Not tested: robots" for x in a.pages))
    def test_findings_and_source(self):
        a, _ = run_fixture()
        checks = {f.check for f in a.findings}
        self.assertTrue({"HTTP error", "Possible placeholder", "HTTP resource references",
                         "Possible inactive CTA", "Mobile viewport"} <= checks)
        failure = next(f for f in a.findings if f.check == "HTTP error")
        self.assertIn("linked from "+ROOT, failure.evidence)
        self.assertNotIn("Mission visibility", checks)
    def test_robot_unavailable(self):
        f = FakeFetcher({ROOT+"robots.txt": Response(ROOT+"robots.txt", 503)})
        a = Auditor(ROOT, fetcher=f).run()
        self.assertEqual(f.calls, [ROOT+"robots.txt"])
        self.assertEqual(a.pages, [])
        self.assertTrue(any(x.level == "Not tested" for x in a.findings))
    def test_cap(self):
        a, _ = run_fixture(1)
        self.assertEqual(len(a.pages), 1)
        self.assertGreater(a.frontier_remaining, 0)
    def test_html_parse(self):
        p = PageParser()
        p.feed(HOME)
        self.assertEqual(p.h1, 1)
        self.assertNotIn("Menu", p.text)
        self.assertTrue(p.viewport)
        self.assertEqual(len(p.assets), 1)
    def test_export(self):
        a, _ = run_fixture()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            write_report(a, path)
            self.assertEqual({x.name for x in path.iterdir()}, {"findings.csv", "pages.csv", "audit.json", "report.html"})
            data = json.loads((path/"audit.json").read_text())
            self.assertEqual(data["root"], ROOT)
            with (path/"findings.csv").open(encoding="utf-8-sig") as file:
                self.assertEqual(len(list(csv.DictReader(file))), len(a.findings))
            text = (path/"report.html").read_text()
            self.assertIn("Screening, not certification", text)
            self.assertIn("Prioritized findings", text)
    def test_spreadsheet_formula_safety(self):
        self.assertEqual(safe_cell("=SUM(1,2)"), "'=SUM(1,2)")
        self.assertEqual(safe_cell("  @test"), "'  @test")
        self.assertEqual(safe_cell("normal"), "normal")


if __name__ == "__main__":
    unittest.main()
