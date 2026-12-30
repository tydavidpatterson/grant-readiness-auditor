# Contributing

The goal is to help nonprofits identify actionable website problems while avoiding misleading compliance claims.

## Open an issue

Describe the observed behavior, what you expected, the tool version and operating system. Include a minimal synthetic example or public URL only if you have permission. Remove personal data, credentials, private client details and sensitive URLs.

## Submit a change

1. Fork the repository and create a focused branch.
2. Keep new checks tied to a documented policy area or explicitly label them as general quality heuristics.
3. Add a regression test that runs without network access.
4. Run `python3 -m unittest discover -s tests -v`.
5. Explain expected user impact and limitations in your pull request.

Reviewers should prioritize reliable evidence, readable actionable recommendations, privacy, low-impact crawling, and accessibility. Do not add claims that the tool certifies Google Ad Grants eligibility.

## Security

Do not submit secrets or live exploit details in a public issue. Ask the maintainer to identify an appropriate private contact channel before sharing sensitive details.
