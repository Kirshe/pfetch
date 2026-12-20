# LinkedIn public profile lookups: ToS check

Checked on 2026-12-20 before implementing the `pfetch linkedin` / `--linkedin` fetch path.

## Findings

- **LinkedIn User Agreement §8.2** ("Don'ts") prohibits members from:

  > "Develop, support or use software, devices, scripts, robots or any other means or
  > processes (such as crawlers, browser plugins and add-ons or any other technology) to
  > scrape or copy the Services, including profiles and other data from the Services"

  Source: <https://www.linkedin.com/legal/user-agreement> (fetched 2026-12-20).

- **LinkedIn robots.txt** ends with a catch-all rule for all other agents:

  ```text
  User-agent: *
  Disallow: /

  # Notice: If you would like to crawl LinkedIn,
  # please email whitelist-crawl@linkedin.com to apply
  # for white listing.
  ```

  Source: <https://www.linkedin.com/robots.txt> (fetched 2026-12-20). Public
  `/in/<name>` profile URLs are therefore disallowed for non-whitelisted agents.

## Decision

The product owner reviewed the findings and explicitly chose to keep **live scraping of
public LinkedIn profile pages** (`pfetch linkedin <url>`, `pfetch show --linkedin <url>`,
`pfetch export --linkedin <url>`) despite the ToS language above.

Consequences documented for users:

- LinkedIn may answer with HTTP 999/403/429, a login wall, or altered markup at any time.
  The tool treats all of those as a graceful failure with an explicit message; in
  `show`/`export` the remaining sources are still rendered.
- Automated scraping can violate LinkedIn's User Agreement and may lead to rate limits or
  account restrictions. Use it only where you accept that risk.
- `--linkedin-json FILE` is the ToS-safe alternative: supply profile data yourself
  (for example from a data export or manual notes) and pfetch never contacts
  linkedin.com. Schema: `name`, `headline`, `location`, `about`, `experiences`
  (`title`, `organization`, `dates`, `description`), `education` (`school`, `degree`,
  `dates`), `email`, `phone`, `website`, `links`.
- LinkedIn has no public API for looking up arbitrary public profiles; its API only
  exposes the signed-in member's own limited profile via OpenID Connect.

The `tests/fixtures/linkedin.html` fixture is synthetic markup matching the public profile
structure pfetch expects (JSON-LD `Person` plus DOM sections); tests never contact
linkedin.com.
