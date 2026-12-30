# Grant Readiness Auditor

An independent, open-source website screening tool for nonprofits and the people who support them. Turn a website crawl into a prioritized list of technical problems and questions to investigate before applying for, or maintaining, Google Ad Grants.

**This is not an official Google tool, a compliance certification, or a guarantee of approval.** It checks observable signals from public HTML and leaves subjective and account-specific requirements to a human reviewer.

[View a sample report](examples/sample-report.html) generated from fictional pages. No real nonprofit data is included.

## What it does

- Discovers same-site pages from links and up to five sitemap files.
- Checks HTTP errors, redirects that can't be followed, HTTPS, and apparent insecure resource references.
- Flags potentially unfinished pages, sparse HTML content, missing title, headings, viewport and meta descriptions.
- Looks for signs of mission visibility, relevant conversion paths, and potential AdSense.
- Provides a separate manual policy checklist.
- Exports a searchable offline HTML report, two CSVs for remediation, and structured JSON.

The content thresholds and SEO checks are heuristics, **not Google-mandated metrics**.

## Quick start (macOS, Windows, Linux)

Install [Python 3.10 or later](https://www.python.org/downloads/). Download or clone this repository, then open a terminal in the project folder.

```sh
python3 audit.py https://www.example.org --max-pages 50 --output audit-output
```

On Windows, substitute `py -3` for `python3` if needed. Replace the example URL with a nonprofit website you have permission to audit. The crawler uses only Python's standard library; there are no API keys or package installs.

Open `audit-output/report.html` in your browser. Use `findings.csv` to assign remediation, `pages.csv` for an inventory, and `audit.json` for integrations.

To keep a prior audit, choose a new output directory for each run. The same directory will overwrite prior report files.

### Optional settings

```sh
python3 audit.py https://www.example.org --max-pages 100 --delay 2 --min-words 75 --output audit-2026
python3 audit.py --help
```

| Setting | Default | Purpose |
| --- | --- | --- |
| `--max-pages` | 50 | Limit URL attempts (1–250) |
| `--delay` | 1 | Minimum seconds between requests (1–30) |
| `--min-words` | 100 | Flag low visible-text estimates for human review; not a policy cutoff |
| `--output` | audit-output | Local output directory |

## Interpretation

- **Issue:** an observed technical problem, such as an HTTP error or HTTP resource reference on an HTTPS page. Confirm before remediation.
- **Review:** a possible problem or general quality indicator requiring judgment.
- **Not tested:** an explicit coverage limitation. A missing finding does **not** mean compliance.

Start with broken ad destinations and conversion paths. Review the mission, purpose and quality of key pages before spending time on cosmetic SEO improvements.

## Policy mapping and limitations

| Official policy area | Automated screen | Manual confirmation |
| --- | --- | --- |
| Domain control | Off-site start-page redirect observation | Ownership and control of approved domains |
| Original content | Approximate text count; placeholder keywords | Originality, substance, relevance, accuracy |
| Mission and activities | English mission-related terms | Clear purpose, nonprofit identity, activities and impact |
| Navigation | Sampled same-site HTTP status and link signals | All links, external destinations, scripts and interactive controls |
| Mobile / performance | Viewport meta tag | Real device and PageSpeed Insights testing |
| HTTPS | Final scheme and static HTTP resource/form references | TLS coverage, dynamic mixed content, HTTP-to-HTTPS redirects across the site |
| Commercial activity | AdSense-related HTML strings | Actual ads, disclosures, sales focus, donation security |
| Google Ads account | None | Conversion setup, campaign assets, targeting and account performance |

Sources (reviewed December 30, 2026): [Google Ad Grants website policy](https://support.google.com/nonprofits/answer/1657899), [account management policy](https://support.google.com/nonprofits/answer/117827), [policy compliance guide](https://support.google.com/nonprofits/answer/9314402). Policies can change; check the official pages before relying on a report.

### Crawl scope and privacy

Run locally against authorized public websites. The scanner uses read-only HTTP GET requests, sequential access, a minimum one-second delay, a bounded response size, same-host scope (including www/non-www), and Python's robots parser. It conservatively stops crawling an origin when its robots policy cannot be determined. Python's parser may not implement every robots wildcard or extension; follow site-owner requirements and stop if asked.

The tool skips query-string links, common login/cart/checkout/account paths, external hosts, and many non-HTML resources. It does not authenticate, submit forms, run JavaScript, test external links, verify donations, or render pages in a browser. It does not upload reports or fetch Google Ads account data. HTTPS checks are limited to fetched responses and static references. The scanner does not issue a compliance score or estimate acceptance odds.

Output may contain public URLs or page titles that should not be published without permission. Do not use this as a hosted, untrusted-URL scanning service without building additional network isolation, abuse controls, and SSRF protections.

## Development

```sh
python3 -m unittest discover -s tests -v
```

Tests use synthetic pages and do not need network access. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## Roadmap

- Improve support for multilingual content and sitemap indexes.
- Add optional browser-rendered mobile and performance checks.
- Add structured, user-confirmed conversion path tests.
- Evaluate false positives with permission from nonprofit pilot users.

## License

MIT. See [LICENSE](LICENSE).
