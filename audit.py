#!/usr/bin/env python3
"""Grant Readiness Auditor: bounded, read-only website checks."""
from __future__ import annotations

import argparse
import csv
from collections import Counter, deque
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET

VERSION = "0.1.0"
AGENT = "GrantReadinessAuditor"
POLICY = "https://support.google.com/nonprofits/answer/1657899"
ACCOUNT_POLICY = "https://support.google.com/nonprofits/answer/117827"
MAX_BYTES = 2_000_000
SKIP_EXT = re.compile(r"\.(?:pdf|jpg|jpeg|png|webp|gif|svg|avif|ico|zip|gz|mp4|mp3|docx?|xlsx?|pptx?|css|js|xml|json|woff2?)$", re.I)
SKIP_PATH = re.compile(r"(?:^|/)(?:wp-admin|wp-login\.php|wp-json|login|logout|sign-out|cart|checkout|account|my-account|feed|cgi-bin)(?:/|$)", re.I)
PLACEHOLDERS = re.compile(r"\b(?:lorem ipsum|under construction|coming soon|sample page|hello world|dummy text|placeholder text)\b", re.I)
CTA = re.compile(r"\b(?:donat(?:e|ion|ions)|volunteer|book|tickets?|register|sign up|join|contact|membership|give today)\b", re.I)
MISSION = re.compile(r"\b(?:mission|nonprofit|non-profit|charity|501\s*\(c\)\s*\(3\)|charitable|our purpose|our impact)\b", re.I)


def normalize(url: str, base: str | None = None) -> str | None:
    """Normalize HTTP(S) links; avoid query/action URLs, fragments, and other schemes."""
    try:
        p = urlsplit(urljoin(base or "", url.strip()))
        if p.scheme.lower() not in ("http", "https") or not p.hostname or p.username or p.password or p.query:
            return None
        if p.port not in (None, 80 if p.scheme == "http" else 443):
            return None
        host = p.hostname.lower().rstrip(".")
        if ":" in host:
            host = "[" + host + "]"
        return urlunsplit((p.scheme.lower(), host, p.path or "/", "", ""))
    except (ValueError, AttributeError):
        return None


def site_key(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def crawlable(url):
    path = urlsplit(url).path
    return not (SKIP_EXT.search(path) or SKIP_PATH.search(path))


def origin(url):
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


@dataclass
class Response:
    url: str
    status: int | None
    body: str = ""
    kind: str = ""
    elapsed: float = 0.0
    error: str = ""
    target: str = ""
    truncated: bool = False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Fetcher:
    def __init__(self, root, delay=1.0, timeout=12.0):
        self.site = site_key(root)
        self.delay = delay
        self.timeout = timeout
        self.last = 0.0
        self.opener = build_opener(NoRedirect())

    def get(self, url, permitted=None):
        """Follow only in-scope redirects, checking robots before each page request."""
        current = url
        visited = set()
        for _ in range(6):
            if current in visited:
                return Response(current, None, error="Redirect loop")
            visited.add(current)
            if site_key(current) != self.site:
                return Response(url, None, error="Off-site request not made", target=current)
            if permitted and not permitted(current):
                return Response(current, None, error="Blocked by robots.txt or unavailable robots policy")
            wait = self.delay - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            start = self.last
            try:
                request = Request(current, headers={"User-Agent": AGENT + "/" + VERSION, "Accept": "text/html, application/xml, text/plain;q=0.9, */*;q=0.1"})
                try:
                    response = self.opener.open(request, timeout=self.timeout)
                except HTTPError as error:
                    response = error
                with response as r:
                    status = r.code
                    if 300 <= status < 400:
                        raw = r.headers.get("Location", "")
                        target = normalize(raw, current) if raw else None
                        if not target or site_key(target) != self.site or (permitted and SKIP_PATH.search(urlsplit(target).path)):
                            return Response(current, status, target=urljoin(current, raw), error="Redirect target not followed")
                        current = target
                        continue
                    data = r.read(MAX_BYTES + 1)
                    charset = r.headers.get_content_charset() or "utf-8"
                    try:
                        body = data[:MAX_BYTES].decode(charset, errors="replace")
                    except LookupError:
                        body = data[:MAX_BYTES].decode("utf-8", errors="replace")
                    return Response(current, status, body, r.headers.get_content_type(), time.monotonic()-start, truncated=len(data)>MAX_BYTES)
            except (URLError, TimeoutError, OSError, ssl.SSLError, ValueError) as e:
                return Response(current, None, error=str(e))
        return Response(current, None, error="Redirect limit exceeded")


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.text = []
        self.links = []
        self.assets = []
        self.forms = []
        self.h1 = 0
        self.viewport = False
        self.description = False
        self.noindex = False
        self.base = ""
        self.refresh = False
        self.body = False
        self.in_title = False
        self.ignore = Counter()
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "body":
            self.body = True
        if tag == "title":
            self.in_title = True
        if tag in ("script", "style", "noscript", "svg", "template", "nav", "header", "footer"):
            self.ignore[tag] += 1
        if tag == "h1":
            self.h1 += 1
        if tag == "base" and not self.base:
            self.base = a.get("href", "")
        if tag == "meta":
            name = a.get("name", "").lower()
            self.viewport |= name == "viewport" and bool(a.get("content", "").strip())
            self.description |= name == "description" and bool(a.get("content", "").strip())
            self.noindex |= name in ("robots", "googlebot") and "noindex" in a.get("content", "").lower()
            self.refresh |= a.get("http-equiv", "").lower() == "refresh"
        if tag == "a" and "href" in a:
            self.anchor = [a["href"], a.get("aria-label", "") + " " + a.get("title", "")]
            self.links.append(self.anchor)
        for attr in ("src", "poster", "data"):
            if tag in ("script", "img", "iframe", "video", "audio", "source", "object", "embed") and a.get(attr):
                self.assets.append(a[attr])
        if tag == "link" and a.get("href") and any(v in a.get("rel", "").lower().split() for v in ("stylesheet", "preload", "icon", "modulepreload")):
            self.assets.append(a["href"])
        if tag == "form":
            self.forms.append(a.get("action", ""))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "body":
            self.body = False
        if tag == "title":
            self.in_title = False
        if self.ignore[tag] > 0:
            self.ignore[tag] -= 1
        if tag == "a":
            self.anchor = None

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.body and not any(self.ignore.values()):
            self.text.append(data)
        if self.anchor is not None:
            self.anchor[1] += " " + data


@dataclass
class Finding:
    level: str
    check: str
    url: str
    evidence: str
    action: str


@dataclass
class Page:
    url: str
    final_url: str
    status: int | None
    title: str
    words: int
    h1: int
    seconds: float
    state: str


MANUAL = [
    ("Domain control", "Confirm the nonprofit controls the domain and site content; verify all intended ad destinations."),
    ("Mission and original content", "Review homepage, about, program, and service pages for mission relevance, nonprofit identity, accuracy, and original value."),
    ("Navigation and conversions", "Test navigation, forms, donations, ticketing, and external checkout paths on a real device; never submit test donations without permission."),
    ("Mobile and speed", "Run PageSpeed Insights and inspect responsive layouts. Raw HTML timing is not a Core Web Vitals assessment."),
    ("Commercial activity", "Review the balance of mission versus sales, how proceeds support programs, third-party advertising, and financial disclosures."),
    ("Account compliance", "Review conversion setup, geographic targeting, account CTR and assets in Google Ads; this public-site scanner has no account access."),
]


class Auditor:
    def __init__(self, root, max_pages=50, delay=1.0, fetcher=None, min_words=100):
        self.root = root
        self.max_pages = max_pages
        self.min_words = min_words
        self.fetcher = fetcher or Fetcher(root, delay)
        self.robots = {}
        self.sitemaps = []
        self.findings = []
        self.pages = []
        self.sources = {}
        self.skipped = Counter()
        self.frontier_remaining = 0

    def add(self, level, check, url, evidence, action):
        self.findings.append(Finding(level, check, url, evidence, action))

    def allowed(self, url):
        o = origin(url)
        if o not in self.robots:
            resp = self.fetcher.get(o + "/robots.txt")
            if resp.status in (404, 410):
                self.robots[o] = True
            elif resp.status == 200 and not resp.truncated and resp.kind in ("text/plain", "application/octet-stream"):
                rp = RobotFileParser()
                rp.parse(resp.body.splitlines())
                self.robots[o] = rp
                for line in resp.body.splitlines():
                    if line.lower().startswith("sitemap:"):
                        candidate = normalize(line.split(":", 1)[1], o)
                        if candidate and site_key(candidate) == site_key(self.root):
                            self.sitemaps.append(candidate)
                d = rp.crawl_delay(AGENT) or rp.crawl_delay("*")
                if d is not None and hasattr(self.fetcher, "delay"):
                    self.fetcher.delay = max(self.fetcher.delay, d)
            else:
                self.robots[o] = False
                self.add("Not tested", "Robots unavailable", o, f"Status {resp.status or 'unavailable'}; conservatively skipped requests.", "Confirm robots.txt availability and permissions.")
        rp = self.robots[o]
        return rp if isinstance(rp, bool) else rp.can_fetch(AGENT, url)

    def sitemap_urls(self):
        q = deque(dict.fromkeys(self.sitemaps + [origin(self.root) + "/sitemap.xml"]))
        visited, pages = set(), []
        for _ in range(5):
            if not q:
                break
            url = q.popleft()
            if url in visited:
                continue
            visited.add(url)
            if not self.allowed(url):
                continue
            resp = self.fetcher.get(url, self.allowed)
            if resp.status != 200 or resp.truncated or "<!DOCTYPE" in resp.body.upper() or "<!ENTITY" in resp.body.upper():
                continue
            try:
                tree = ET.fromstring(resp.body)
            except ET.ParseError:
                continue
            tag = tree.tag.rsplit("}", 1)[-1]
            for elem in tree.iter():
                if elem.tag.rsplit("}", 1)[-1] != "loc" or not elem.text:
                    continue
                candidate = normalize(elem.text, url)
                if not candidate or site_key(candidate) != site_key(self.root):
                    continue
                if tag == "sitemapindex":
                    if candidate not in visited and len(q) < 50:
                        q.append(candidate)
                elif tag == "urlset" and crawlable(candidate):
                    if len(pages) < self.max_pages * 4:
                        pages.append(candidate)
        return list(dict.fromkeys(pages))

    def run(self):
        if not self.allowed(self.root):
            self.add("Not tested", "Start URL blocked", self.root, "Robots policy did not permit crawling.", "Review permissions; no page content was requested.")
            return self
        queue = deque([self.root])
        scheduled = {self.root}
        visited = set()
        found_mission, found_cta = False, False

        def schedule(candidate, source):
            if not candidate or site_key(candidate) != site_key(self.root) or not crawlable(candidate):
                return
            if source and len(self.sources.setdefault(candidate, [])) < 10 and source not in self.sources[candidate]:
                self.sources[candidate].append(source)
            if candidate not in scheduled and len(scheduled) < self.max_pages * 20:
                scheduled.add(candidate)
                queue.append(candidate)

        for url in self.sitemap_urls():
            schedule(url, "")
        attempts = 0
        while queue and attempts < self.max_pages:
            url = queue.popleft()
            if url in visited:
                continue
            visited.add(url)
            attempts += 1
            if not self.allowed(url):
                self.skipped["robots"] += 1
                self.pages.append(Page(url, url, None, "", 0, 0, 0, "Not tested: robots"))
                continue
            r = self.fetcher.get(url, self.allowed)
            if r.status is None or r.error:
                level = "Issue" if r.target and site_key(r.target) != site_key(self.root) and url == self.root else "Review"
                self.add(level, "Redirect / fetch", url, r.error + (": " + r.target if r.target else ""), "Check destination and access manually.")
                self.pages.append(Page(url, r.url, r.status, "", 0, 0, r.elapsed, "Not fully tested"))
                continue
            if r.status in (404, 410) or r.status >= 500:
                self.add("Issue", "HTTP error", url, f"HTTP {r.status}", "Fix the destination, restore the page, or update inbound links.")
                self.pages.append(Page(url, r.url, r.status, "", 0, 0, r.elapsed, "HTTP error"))
                continue
            if r.status != 200:
                self.add("Review", "HTTP status", url, f"HTTP {r.status}", "Verify the destination is accessible to visitors.")
                self.pages.append(Page(url, r.url, r.status, "", 0, 0, r.elapsed, "Not fully tested"))
                continue
            if urlsplit(r.url).scheme != "https":
                self.add("Issue", "HTTPS", url, "Final response uses HTTP.", "Serve the page over HTTPS and redirect HTTP requests.")
            if r.kind not in ("text/html", "application/xhtml+xml"):
                self.pages.append(Page(url, r.url, r.status, "", 0, 0, r.elapsed, "Not tested: non-HTML"))
                continue
            if r.truncated:
                self.add("Not tested", "Large HTML response", url, "Response exceeded the 2 MB parsing limit.", "Inspect content and performance manually.")
                self.pages.append(Page(url, r.url, r.status, "", 0, 0, r.elapsed, "Not tested: size limit"))
                continue
            if r.url != url and r.url in visited:
                self.pages.append(Page(url, r.url, r.status, "", 0, 0, r.elapsed, "Redirect to audited URL"))
                continue
            visited.add(r.url)
            p = PageParser()
            p.feed(r.body)
            p.close()
            title = " ".join(" ".join(p.title).split())
            content = " ".join(p.text)
            words = len(re.findall(r"\b[\w’'-]+\b", content))
            self.pages.append(Page(url, r.url, r.status, title, words, p.h1, r.elapsed, "HTML reviewed"))
            def review(check, evidence, action):
                self.add("Review", check, r.url, evidence, action)
            if words < self.min_words:
                review("Limited HTML text", f"{words} words outside common navigation/boilerplate; screening threshold {self.min_words}.", "Review original mission-related content; this is not a Google minimum.")
            if PLACEHOLDERS.search(title + " " + content):
                review("Possible placeholder", "Found: " + PLACEHOLDERS.search(title+" "+content).group(0), "Confirm context; replace unfinished template content where appropriate.")
            if not title:
                review("Missing page title", "No non-empty HTML title.", "Write a descriptive title.")
            if not p.description:
                review("Missing meta description", "No non-empty description meta tag.", "Add an informative description where useful; this is SEO guidance, not a Grants requirement.")
            if p.h1 == 0:
                review("Missing H1", "No HTML h1 element.", "Provide a clear main heading if appropriate; this is a usability heuristic.")
            if not p.viewport:
                review("Mobile viewport", "No viewport meta tag.", "Check responsive layout on mobile devices.")
            if p.noindex:
                review("Noindex", "HTML robots metadata contains noindex.", "Confirm this is intentional; noindex is not automatically a Grants violation.")
            if p.refresh:
                review("Meta refresh", "HTML includes a refresh instruction.", "Verify the destination and ensure visitors are not unexpectedly redirected.")
            def join(base, target):
                try:
                    return urljoin(base, target)
                except ValueError:
                    return ""
            base = join(r.url, p.base) or r.url
            mixed = [x for x in p.assets if join(base, x).lower().startswith("http://")]
            if urlsplit(r.url).scheme == "https" and mixed:
                self.add("Issue", "HTTP resource references", r.url, f"{len(mixed)} apparent insecure embedded resource(s), e.g. {mixed[0][:180]}", "Use HTTPS resources; verify actual mixed-content behavior in the browser.")
            if any(join(base, x).lower().startswith("http://") for x in p.forms):
                review("HTTP form destination", "At least one form has an HTTP action.", "Check that the form submits over HTTPS.")
            if "pagead2.googlesyndication.com" in r.body or "adsbygoogle" in r.body:
                review("Possible AdSense", "HTML contains an AdSense-related string.", "Confirm whether third-party advertising is active and review policy.")
            found_mission |= bool(MISSION.search(title+" "+content))
            if CTA.search(title+" "+content):
                found_cta = True
            for href, label in p.links:
                if not href.strip() or href.strip() in ("#", "javascript:void(0)", "javascript:void(0);"):
                    if CTA.search(label):
                        review("Possible inactive CTA", label.strip()[:120] or "Empty link", "Manually verify this control works in a browser.")
                    continue
                absolute = join(base, href)
                if CTA.search(label+" "+href):
                    found_cta = True
                candidate = normalize(absolute)
                if candidate:
                    schedule(candidate, r.url)
                else:
                    try:
                        if urlsplit(absolute).query:
                            self.skipped["query links"] += 1
                    except ValueError:
                        pass
        self.frontier_remaining = sum(x not in visited for x in queue)
        if self.pages and any(p.state == "HTML reviewed" for p in self.pages):
            if not found_mission:
                self.add("Review", "Mission visibility", self.root, "No common mission/nonprofit terms in reviewed HTML.", "Verify that the nonprofit's mission, identity, and activities are obvious; keyword detection is limited.")
            if not found_cta:
                self.add("Review", "Conversion paths", self.root, "No common conversion-action terms in reviewed HTML.", "Verify important actions, such as donations, bookings, memberships or contact.")
        for finding in self.findings:
            if finding.check == "HTTP error" and self.sources.get(finding.url):
                finding.evidence += "; linked from " + ", ".join(self.sources[finding.url][:3])
        return self


def safe_cell(value):
    value = str(value if value is not None else "")
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def write_csv(path, records, cls):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(cls.__dataclass_fields__))
        writer.writeheader()
        for rec in records:
            writer.writerow({k: safe_cell(v) for k, v in asdict(rec).items()})


def write_report(a, out):
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "findings.csv", a.findings, Finding)
    write_csv(out / "pages.csv", a.pages, Page)
    stamp = datetime.now(timezone.utc).isoformat()
    data = {"version": VERSION, "scanned_at": stamp, "root": a.root, "page_limit": a.max_pages,
            "remaining_discovered": a.frontier_remaining, "skipped": a.skipped,
            "pages": [asdict(p) for p in a.pages], "findings": [asdict(f) for f in a.findings],
            "manual_checks": MANUAL}
    (out / "audit.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    e = lambda s: html.escape(str(s), quote=True)
    counts = Counter(f.level for f in a.findings)
    rows = []
    for f in sorted(a.findings, key=lambda f: {"Issue": 0, "Review": 1, "Not tested": 2}.get(f.level, 3)):
        rows.append(f'<tr data-level="{e(f.level)}"><td><span class="pill" data-level="{e(f.level)}">{e(f.level)}</span></td><td><b>{e(f.check)}</b><small>{e(f.url)}</small></td><td>{e(f.evidence)}</td><td>{e(f.action)}</td></tr>')
    pages = "".join(f"<tr><td><b>{e(p.title or '(no title)')}</b><small>{e(p.url)}</small></td><td>{e(p.status or '—')}</td><td>{e(p.words)}</td><td>{e(p.state)}</td></tr>" for p in a.pages)
    manual = "".join(f"<li><b>{e(k)}</b><p>{e(v)}</p></li>" for k,v in MANUAL)
    css = """
*{box-sizing:border-box}body{font:15px/1.5 system-ui,sans-serif;color:#172739;background:#f3f6f8;margin:0}
main{max-width:1220px;margin:auto;padding:36px 24px 65px} header{background:#123c43;color:#fff;padding:36px;border-radius:18px}
h1{font-size:clamp(26px,4vw,42px);line-height:1.1;margin:0 0 12px} h2{margin:28px 0 12px;font-size:22px}p{margin:8px 0}
.eyebrow{font-size:12px;text-transform:uppercase;letter-spacing:.14em;color:#a8e3d9;margin-bottom:15px}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:18px 0}
.metric,.panel{background:white;border:1px solid #dce4e8;border-radius:12px;padding:20px}.metric strong{display:block;font-size:31px;line-height:1.2}
.metric span,small{color:#516775}small{display:block;overflow-wrap:anywhere;margin-top:5px}
.table-wrap{overflow:auto;border:1px solid #dce4e8;border-radius:12px;background:white}
table{border-collapse:collapse;width:100%;min-width:670px}th,td{text-align:left;border-bottom:1px solid #e1e8eb;padding:13px;vertical-align:top}th{background:#eaf1f1;font-size:13px}
td:nth-child(2){max-width:290px;overflow-wrap:anywhere}td{overflow-wrap:anywhere}.pill{padding:4px 9px;border-radius:20px;white-space:nowrap;font-weight:700;font-size:12px;background:#f1f4f5}.pill[data-level="Issue"]{background:#fce0dc;color:#843322}.pill[data-level="Review"]{background:#fff0cd;color:#6d4e05}
.filters{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:10px 0}select,input{padding:10px 12px;border:1px solid #aebec4;border-radius:8px;background:white;font:inherit}input{flex:1;min-width:180px}
.notice{border-left:4px solid #207c75;padding:16px;background:#e8f5f2;border-radius:8px}li{margin:10px 0}a{color:#246c71}header small{color:#d1e4e4}
@media print{body{background:white}main{max-width:none;padding:0}header{background:white;color:black;border:1px solid #aaa}.eyebrow,header small{color:#444}.filters{display:none}tr{break-inside:avoid}}
"""
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Grant Readiness Auditor | {e(a.root)}</title><style>{css}</style></head><body><main>
<header><div class="eyebrow">Website assessment · v{VERSION}</div><h1>Grant readiness report</h1><p>{e(a.root)}</p><small>Generated {e(stamp[:10])} UTC · Page limit: {a.max_pages}</small></header>
<section class="metrics">
<div class="metric"><strong>{len(a.pages)}</strong><span>URLs attempted</span></div>
<div class="metric"><strong>{sum(p.state == 'HTML reviewed' for p in a.pages)}</strong><span>HTML pages reviewed</span></div>
<div class="metric"><strong>{counts['Issue']}</strong><span>Observed issues</span></div>
<div class="metric"><strong>{counts['Review']}</strong><span>Review flags</span></div>
<div class="metric"><strong>{counts['Not tested']}</strong><span>Explicit untested findings</span></div></section>
<div class="notice"><b>Screening, not certification.</b> Issues are technical observations; review flags require human judgment. {a.frontier_remaining} discovered URLs remain queued. Some resource types, query links, and robots-blocked URLs were not crawled. A report with no findings is not proof of compliance.</div>
<h2>Prioritized findings</h2><div class="filters"><label for="level">Filter</label><select id="level"><option value="">All findings</option><option>Issue</option><option>Review</option><option>Not tested</option></select><input id="search" aria-label="Search findings" placeholder="Search findings"></div>
<div class="table-wrap"><table id="findings"><thead><tr><th>Priority</th><th>Check / URL</th><th>Evidence</th><th>Recommended action</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="4">No findings recorded. Review scope and manual checks below.</td></tr>'}</tbody></table></div>
<h2>Manual policy checklist</h2><div class="panel"><ul>{manual}</ul><p>Official guidance: <a href="{POLICY}">Website policy</a> · <a href="{ACCOUNT_POLICY}">Account management policy</a> · <a href="https://pagespeed.web.dev/">PageSpeed Insights</a></p></div>
<h2>Page inventory</h2><div class="table-wrap"><table><thead><tr><th>Page</th><th>HTTP</th><th>Words (approx.)</th><th>Coverage</th></tr></thead><tbody>{pages or '<tr><td colspan="4">No URLs attempted.</td></tr>'}</tbody></table></div>
<p><small>Independent open-source tool. Not affiliated with Google. Static HTML and limited same-site crawling only. External links and JavaScript interactions are not tested.</small></p></main>
<script>const level=document.querySelector('#level'), search=document.querySelector('#search');function filter(){{for(const row of document.querySelectorAll('#findings tr[data-level]')){{row.hidden=Boolean((level.value&&row.dataset.level!==level.value)||!row.textContent.toLowerCase().includes(search.value.toLowerCase()));}}}}level.addEventListener('change',filter);search.addEventListener('input',filter);</script></body></html>"""
    (out / "report.html").write_text(body, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Screen a public nonprofit website for potential Google Ad Grants readiness issues.")
    parser.add_argument("url", help="Public homepage URL you are authorized to audit")
    parser.add_argument("--max-pages", type=int, default=50, help="Maximum URL attempts (1–250; default 50)")
    parser.add_argument("--delay", type=float, default=1.0, help="Minimum seconds between requests (1–30)")
    parser.add_argument("--min-words", type=int, default=100, help="Heuristic review threshold, not a Google rule")
    parser.add_argument("--output", type=Path, default=Path("audit-output"), help="Report directory")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    root = normalize(args.url if "://" in args.url else "https://" + args.url)
    if not root or not crawlable(root):
        parser.error("Use a valid HTTP(S) homepage or landing-page URL without queries or credentials.")
    if not 1 <= args.max_pages <= 250 or not 1 <= args.delay <= 30 or not 0 <= args.min_words <= 10000:
        parser.error("Use 1–250 pages, 1–30 seconds delay, and 0–10,000 minimum words.")
    a = Auditor(root, args.max_pages, args.delay, min_words=args.min_words).run()
    write_report(a, args.output)
    print(f"Reviewed {sum(p.state == 'HTML reviewed' for p in a.pages)} HTML pages; {len(a.findings)} findings.")
    print(f"Report: {args.output / 'report.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
