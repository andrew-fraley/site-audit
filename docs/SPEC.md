# site-audit — SPEC

> **Source of truth.** Read this before changing the tool.
> If code and SPEC disagree, stop and ask which one is right, then fix the loser.
> **[GATE]** = the owner decides before it is changed.

---

## 1. Purpose and goals

`site-audit` is a standalone, local-first Python CLI that audits small-business websites and produces:

1. **SQLite results**: one row per check per site, with status, severity, confidence, plain-English finding, and an overall 0-100 score.
2. **A one-page HTML report per site** that prints cleanly to PDF with Ctrl+P.
3. **A short plain-text summary per site** (3-5 lines) to paste into a cold email. Nothing is linked or attached.
4. **A batch summary** (Markdown + CSV) ranking sites so the owner can decide whom to contact first.

Primary use (v1): batch mode over `prospector.csv` from zone-prospector. Secondary: one-off `audit <url>`.

Principles, in priority order:

- **Accuracy beats volume.** A missing finding is better than a wrong one. The reader is a business owner who has never heard of this tool, and the findings may be pasted into a cold email.
- **Deterministic.** No LLM in any check, score, or finding, and none in the summaries either.
- **Thorough but small.** Many checks, each one a small pure function in a small file. Adding check #40 must cost the same as adding check #4.
- **Polite.** Honest user agent, robots.txt respected, rate-limited, cached, resumable.

## 2. Non-goals

- No LLM inside checks, scoring, or finding text.
- No crawling. Each site gets a fixed, small page budget (section 6).
- No editing of the input CSV, ever.
- No GUI, web app, or server.
- No auditing of non-websites (Facebook, Yelp, directories). Those are recorded and skipped.
- No competitor comparisons, no ranking/traffic/revenue claims, no legal-compliance claims (ADA etc.).
- No screenshots (zone-prospector already makes them).
- No stealth: no browser-UA spoofing, proxy rotation, stealth plugins, or CAPTCHA solving. Ever.
- Not in v1, but do not design against: pre-launch QA on client sites, and monthly health checks with diffs against the previous audit. The schema keeps full run history for this (section 10).

## 3. Context: how this fits the other tools

- Separate repo from zone-prospector and topic-miner. Tools exchange **files**, never imports (for now).
- zone-prospector already records quick checks in `prospector.csv` (`https`, `has_viewport`, `psi_mobile`, `copyright_year`, `issues`, `opener`). Those quick checks have produced wrong results (a site with HTTPS flagged "no HTTPS"; "not linked on Maps" for a listing that links to the site; an LLM opener claiming "no HTTPS" for a business with no website). **site-audit never trusts those columns.** It reads only the identity/location columns listed in section 4 and re-derives everything.
- **Integration path** (the "should this live inside zone-prospector?" question): keep the repos separate, and make the file contract the integration point.
  - site-audit writes `audits.csv`, keyed by `place_id`, with `sa_`-prefixed columns. It never touches the input.
  - Optionally it also writes `<input-stem>.audited.csv` = all original columns + `sa_` columns (a new file).
  - Later, zone-prospector can get a small `import-audit` step that left-joins `audits.csv` on `place_id` and uses `sa_score` in its own tiering. That merge belongs in zone-prospector, which owns its CSV.
  - The code is library-first (`site_audit.api`), so importing it from zone-prospector later is a small step, not a rewrite. **[DECIDE LATER]** once v1 works.
- Reason to stay separate: the future uses (pre-launch QA, monthly client health checks) have nothing to do with prospecting.

## 4. Inputs and normalization

### 4.1 Columns (configurable, never assumed)

Defaults in `config/site-audit.yaml`, overridable by CLI flags (`--url-column`, `--name-column`, `--id-column`, `--phone-column`):

| Role | Default column | Required | Used for |
|---|---|---|---|
| URL | `website` | yes | what to audit |
| Name | `name` | no | reports and summaries |
| Row ID | `place_id` | no | join key back to the CSV; fallback is `row-<n>` |
| Phone | `phone` | no | the `contact.nap_phone_match` check |

If the URL column is missing, fail fast and list the columns that exist. All other columns are carried through untouched into `<input-stem>.audited.csv` only.

### 4.2 Row classification

Every input row ends up with exactly one `input_status`:

| input_status | Meaning | Audited? |
|---|---|---|
| `audit` | usable URL, first row for this site | yes |
| `duplicate` | same site key as an earlier row; points at that row's result | no (shares result) |
| `no_website` | blank URL cell. A **sales signal**, recorded as a result | no |
| `invalid_url` | cannot be parsed into a host (see 4.3) | no |
| `not_a_website` | host is on `config/directory_domains.txt` (Facebook, Yelp, directories) | no |
| `skipped_not_target` | host or TLD on `config/skip_domains.txt` (national brands, `.gov`). these are not prospects | no (unless `--include-skipped`) |

Directory hosts are classified before deduplication, so two businesses' Facebook pages are never marked as duplicates of each other.

**Site key** = lowercased host with a leading `www.` removed. `www.x.com` and `x.com` are one site. Different subdomains are different sites. (No public-suffix dependency.)

### 4.3 Normalization rules (all table-tested)

- Trim whitespace, surrounding quotes, and trailing junk (`)`, `;`, `,`, `.`).
- If several URLs share a cell (separated by space, comma, `;`, `|`), take the first.
- Missing scheme: add `https://`. Remember the original in `url_raw`.
- Lowercase scheme and host. Convert IDN hosts to punycode. Drop fragments.
- Strip tracking parameters (`utm_*`, `gclid`, `fbclid`, `msclkid`, `otppartnerid`, `campaignid`) from `url_norm`.
- Reject as `invalid_url`: `mailto:`, `tel:`, bare email addresses, IP addresses, `localhost`, single-label hosts.
- **Deep links.** The audit target is always the site's homepage (`scheme://host/`). The original path is kept in `url_norm` and in the CSV, but is not audited. (14 of the 49 URLs in a sample CSV are deep links, such as `/contact` and branch pages.)
- Redirect to another domain: audit the final host. Record `redirect.cross_domain` (info). If the final host is on the directory list, reclassify as `not_a_website`.
- Parked, default-server, "coming soon", and "under construction" pages are detected by `reach.live_site` and treated as findings, not errors.

### 4.4 Reference numbers from a sample CSV (76 rows)

27 blank websites; 49 with a URL; 42 unique site keys; 7 duplicate rows (`site10.example` ×3, `office.jacksonhewitt.com` ×3, `hrblock.com` ×2, `site15.example` ×2, `site26.example` ×2); 9 URLs with tracking parameters; 14 deep links; 21 plain `http://`. With the seeded skip list (section 4.5) about 36 sites will actually be audited. These numbers are the test target for the input step.

### 4.5 Config lists (plain text, one entry per line, `#` comments)

- `config/directory_domains.txt`: facebook.com, fb.com, instagram.com, linkedin.com, x.com, twitter.com, yelp.com, yellowpages.com, mapquest.com, bbb.org, manta.com, nextdoor.com, thumbtack.com, angi.com, linktr.ee, google.com/maps, and similar.
- `config/skip_domains.txt`: seeded with national brands visible in the current CSV (hrblock.com, jacksonhewitt.com, libertytax.com, loansbyworld.com, worldacceptance.com, securityfinance.com, courtesyfinance.net) plus the `.gov` TLD. the owner edits this list freely.

## 5. Architecture

```
CSV / URL
  → inputs        normalize, classify, dedupe           (no network)
  → fetch layer   throttle + robots + cache + bot ladder (all network I/O lives here)
  → snapshot      one SiteSnapshot per site             (plain data)
  → checks        pure functions: snapshot → CheckResult
  → scoring       CheckResults → score, coverage
  → SQLite        the single store of results
  → reports       HTML, summary.txt, batch CSV/MD       (read only from SQLite)
```

**Layering rules (enforced in review):**

1. Checks never do I/O. They receive a `SiteSnapshot` and return a `CheckResult`.
2. The fetch layer never judges. It records what happened; checks decide what it means.
3. Reports read only from SQLite, so `export` can re-render everything with no network.
4. One module per concern. If a file passes about 250 lines, split it before adding more.
5. Public library surface lives in `site_audit/api.py` (`audit_url(url, ...) -> AuditResult`). The CLI is a thin Typer layer over it.

## 6. Fetching, politeness, caching, resume

### 6.1 Per-site page budget (fixed, no crawling)

Homepage (canonical https variant) · the `http://` variant (to see the redirect chain) · the www/non-www variant · `robots.txt` · sitemap (from `robots.txt` or `/sitemap.xml`) · one contact page discovered from homepage links (link text or path contains "contact", else "about") · link probes (up to 25 unique internal and 10 external links from the homepage, HEAD with GET fallback) · one PageSpeed Insights call.

`--no-links` skips link probes for a fast pass.

### 6.2 Politeness rules

- User agent (config): `site-audit/<version> (+https://example.com/bot; mailto:<contact>)`. **Human to-do for the owner:** put a short "what is this bot" page at that URL before the first real batch.
- Obey `robots.txt` for every fetch our own client makes. Fetch and cache it per host. A 4xx or 5xx robots.txt means no rules. If robots.txt gets no response at all (DNS, refused, timeout), the page fetch is not attempted and records that error, so the site reads as unreachable rather than robots-disallowed. If robots disallows `/` for us (or `*`), mark the run `robots_disallowed`, skip raw fetches **and** PSI, and flag `needs_manual_review`.
- At least 2.0 s between requests to the same host (config), plus small jitter. Sequential by default (sync `httpx`). **[DECIDE LATER]**: concurrency, only if a real batch is too slow.
- Timeouts: connect 10 s, read 20 s (PSI: 120 s). Max 8 redirects, followed manually so the chain is recorded. Max body 2 MB.
- Honor `Retry-After` up to 60 s.

### 6.3 Cache

- Filesystem cache under `data/cache/`. Key = sha256 of `method + normalized URL + kind` (`raw`, `psi`, `robots`, `probe`). Stores body and a small JSON sidecar (status, headers, fetched_at).
- Default TTL 7 days (config). `--refresh` bypasses it. Successful responses and 4xx are cached. Connection errors and timeouts are not.
- Re-running a batch inside the TTL makes no network calls for already-fetched items. **Re-run with `--refresh` shortly before sending any email**, since sites change.

### 6.4 Resume

- The unit of work is one site. A site's results are written in one SQLite transaction when its audit finishes; the run is then marked `finished_at`.
- `batch` is resumable by default. Re-running the same batch (same name and same source hash) skips sites that already have a finished run and continues with the rest. `--fresh` starts a new batch. `--retry-failed` re-queues `error`, `partial`, `unreachable`, and `blocked` runs.
- Ctrl+C is graceful: finish the current site, flush, print what is left, exit non-zero.

### 6.5 Bot-blocking ladder (applied per site, stops at the first step that works)

1. **Plain GET** with the honest user agent.
2. (Page fetches only; robots.txt and link probes are not retried.) If the response is 403, 429, or 503, or the body matches a challenge signature (Cloudflare "Just a moment", `cf-chl`, "Attention Required", Sucuri, Incapsula, DataDome, PerimeterX captcha): wait (honoring `Retry-After`, otherwise about 20 s) and retry **once**.
3. Still blocked: run status `blocked`. All raw-HTML checks become `unknown`. **PSI still runs**; Google's fetcher is usually allowed through, so Lighthouse-derived checks can still be filled in.
4. **No rendered fetch.** A test found no JS shells in 25 real homepages, so the tool never runs a browser. A page that looks like an empty JavaScript shell (section 6.6) gets run status `needs_render`.
5. **`needs_manual_review`** is set on the run and listed in the batch summary.

**Unreachable is a strong claim, because some sites block traffic from other countries.** Some US sites geo-block foreign traffic. A site is `unreachable` only if our fetch fails twice (at least 60 s apart, DNS error, refused, or timeout) **and** PSI also fails to load the document. If our fetch fails but PSI loads the page, the status is `blocked`, not `unreachable`. Findings and summaries for `unreachable` say "we could not reach it on <date>" and carry `needs_manual_review`.

**Dead sites are unreachable too.** If at least one homepage address (https, http, www twin) answers and every answer is an HTTP error (4xx/5xx other than 401, 403, 407, 429, which can be access control or bot blocking), the run is `unreachable`: the server is up but the website is gone (a host's "404 Not Found", a Cloudflare DNS error). `reach.reachable` then says the site "showed an error page instead of the website on <date>", never "we could not reach it". This rule runs after the bot ladder, so a blocked site is never called dead. **Exception:** if Google's PSI test (run from the US) reports a 2xx for the page (Lighthouse audit `http-status-code`), the error pages were only for us, usually a site refusing non-US traffic, so the run is `blocked`: PSI results count, and `reach.http_status` and `security.https_works` are `unknown` instead of judging our error page. **On any `blocked` run,** a failing `security.https_works` (error page, certificate or encryption error, redirect to http) and an invalid certificate (`security.cert_valid`, and `security.cert_expiry`, which depends on it) are `unknown`: a blocked site can show us a different certificate than its visitors get. Passes still count.

### 6.6 JS-shell detection

A homepage is a "JS shell" when its visible text is under 200 characters **and** it has an SPA root marker (`#root`, `#app`, `#__next`, `ng-app`) or a `<noscript>` asking to enable JavaScript. For such a shell, every *absence* check (phone, tel link, form, h1, text-based) returns `unknown`, never `fail`.

## 7. PageSpeed Insights (PSI)

- One call per site: `strategy=mobile`, categories `performance`, `accessibility`, `best-practices`, `seo`, target = the final homepage URL our fetch reached (https when it works, otherwise the http URL the site serves), or `https://<host>/` when our fetch reached nothing (the unreachable cross-check). API key from env `PSI_API_KEY` (free Google Cloud key, restricted to the PSI API). Without a key the tool still works at a much lower rate; `doctor` warns.
- PSI is Google running Lighthouse, so the prospect can re-run the same test at pagespeed.web.dev. That is why PSI is the only performance source. **No local Lighthouse backend.**
- Retries: 429 and 5xx with exponential backoff, max 3. A PSI failure sets run status `partial`, and every PSI-derived check is `unknown`.
- Parse **defensively**: audit IDs change between Lighthouse versions. A missing audit means `unknown`, never a crash and never a fail.
- Scores vary a few points between runs. The `verify_hint` for PSI checks says so, and the report states the date.

## 8. Check interface (how a new check is added)

```python
# src/site_audit/checks/seo.py  (one file per category; one small class per check)
from site_audit.checks import register, Check
from site_audit.models import CheckResult, Status, Severity, Confidence, SiteSnapshot

@register
class MetaDescription(Check):
    id = "seo.meta_description"
    category = "seo"
    title = "Meta description"
    severity = Severity.MINOR
    confidence = Confidence.HIGH      # default; run() may override
    summary_eligible = True           # may appear in the email summary

    def run(self, snap: SiteSnapshot) -> CheckResult:
        if snap.homepage is None or snap.homepage.is_unrendered_shell:
            return self.unknown("Homepage text could not be read.")
        desc = snap.homepage.meta("description")
        if not desc:
            return self.fail(
                finding="The homepage has no meta description.",
                summary_line="The homepage has no meta description, so search results show whatever text Google picks.",
                verify="View the page source and search for name=\"description\".",
            )
        ...
```

**Adding a check = one class, one test, nothing else.** The registry auto-imports every module in `checks/`; scoring, DB, and reports pick the check up with no edits. Rules for checks:

- Pure: no network, no clock (use `snap.fetched_at`), no randomness, no filesystem.
- Return one `CheckResult` with: `status` (`pass|warn|fail|info|na|unknown`), `value` (short string or number), `finding` (full plain-English sentence), `summary_line` (one sentence, 25 words or fewer, for the email; on a `pass` it is instead a short strength phrase such as "the site loads over HTTPS", used for the "Working well" line), `verify` (how a human can check it), `evidence` (dict for debugging), and optional `confidence` override.
- `unknown` is the correct answer whenever the data needed was not obtained. Never guess.
- `na` means the check does not apply (for example, no `<img>` tags on the page).
- Finding text follows the language rules in section 12.3.
- Each check has a pytest file using hand-written HTML fixtures in `tests/fixtures/`. Every check needs at least a pass case, a fail case, and an `unknown` case.
- `site-audit checks` lists every registered check with id, category, severity, confidence, and summary eligibility.

`SiteSnapshot` (plain dataclasses, built by `snapshot.py`) holds: the input row; site key; final URL; redirect chains for the http, www, and canonical variants; `homepage` and `contact_page` (`Page`: url, status, headers, html, visible text, `is_unrendered_shell`, helpers like `.meta()`, `.links()`, `.images()`); `robots_txt`, `sitemap`; `tls` (valid, error, not_after, days_left); `psi` (parsed result or `None`); `link_probes`; `maps_phone` (from the CSV); `fetched_at`; and `notes`.

## 9. Check catalog (v1)

Severity sets scoring weight. **Conf** = default confidence. **Sum** = eligible for the email summary by default. Every absence check ("no phone", "no form") returns `unknown` on an unrendered JS shell.

| ID | What it tests | Sev | Conf | Sum |
|---|---|---|---|---|
| **reach** | | | | |
| `reach.reachable` | DNS resolves and the homepage answers (ladder in 6.5) | critical | high | yes |
| `reach.http_status` | final status is 2xx | critical | high | yes |
| `reach.live_site` | not a parked, default-server, or "coming soon" page | critical | medium | yes |
| `reach.ttfb` | our time to first byte (value only; run from a distant location, so not representative) | info | low | no |
| **security** | | | | |
| `security.https_works` | `https://` loads | critical | high | yes |
| `security.cert_valid` | trusted, hostname matches, not expired (incomplete chain = warn, medium) | critical | high | yes |
| `security.cert_expiry` | days left: 14 or fewer = fail, 30 or fewer = warn | major | high | yes |
| `security.http_to_https` | `http://` redirects to https with a 301/308; an http error page is named as one. Not emailed: browsers now upgrade to https on their own, so an owner cannot reproduce it | major | high | no |
| `security.www_consistency` | www and non-www resolve to one canonical host | minor | high | no |
| `security.redirect_chain` | more than 2 hops = warn | minor | high | no |
| `security.mixed_content` | https page requests `http://` subresources | minor | medium | no |
| `security.hsts` | `Strict-Transport-Security` header present | info | high | no |
| **mobile** | | | | |
| `mobile.viewport` | `<meta name="viewport">` with `width=device-width`. Missing tag or a fixed width (`width=1024`) = fail; a tag that only sets the zoom = warn, no email line | major | high | yes |
| `mobile.psi_score` | PSI mobile performance: 90+ pass, 50-89 warn, below 50 fail; only a fail has an email line. Carries Lighthouse's final mobile screenshot in `evidence` for the report | major | high | yes |
| `mobile.lcp` | PSI lab LCP: 2.5 s or less pass, 4 s or less warn | info | medium | no |
| `mobile.cls` | 0.1 or less pass, 0.25 or less warn | info | medium | no |
| `mobile.tbt` | 200 ms or less pass, 600 ms or less warn | info | medium | no |
| `mobile.page_weight` | total bytes: 2 MB or less pass, 4 MB or less warn | info | medium | no |
| **seo** | | | | |
| `seo.title` | present, 15-65 characters, not generic ("Home", "Untitled") | major | high | no |
| `seo.meta_description` | present, 70-160 characters | minor | high | no |
| `seo.h1` | exactly one non-empty `<h1>` | minor | high | no |
| `seo.canonical` | present and same host | minor | high | no |
| `seo.noindex` | no `noindex` in meta robots or `X-Robots-Tag` | critical | high | yes |
| `seo.robots_txt` | exists and does not `Disallow: /` for all | minor | high | no |
| `seo.sitemap` | found and parses as XML | minor | high | no |
| `seo.open_graph` | `og:title`, `og:description`, `og:image` | minor | high | no |
| `seo.structured_data` | JSON-LD with a LocalBusiness-family type and valid JSON | minor | medium | no |
| `seo.image_alt` | share of content images missing an `alt` attribute (fail above 30%; `alt=""` counts as present) | minor | high | no |
| `seo.html_lang` | `<html lang>` present | minor | high | no |
| `seo.thin_content` | visible word count under 150 | minor | low | no |
| **contact** | | | | |
| `contact.phone_visible` | US phone number in visible text, homepage or contact page | major | medium | no (worth checking) |
| `contact.click_to_call` | at least one `tel:` link | major | medium | no (worth checking) |
| `contact.email_visible` | `mailto:` link or email in visible text | minor | medium | no |
| `contact.form` | form with a text/email input and submit, or a known embed (Gravity, Jotform, Wufoo, HubSpot, Calendly, and so on) | major | medium | no (worth checking) |
| `contact.contact_page` | a contact page link exists and returns 200 | minor | medium | no (worth checking) |
| `contact.nap_phone_match` | phone on the site matches the CSV phone (digits only); `na` without CSV phone | minor | medium | no (worth checking) |
| `contact.privacy_policy` | link text or path contains "privacy" | minor | medium | no |
| **freshness** | | | | |
| `freshness.copyright_year` | footer "©" year: current or previous year = pass, older = fail; `na` if no © found; email line only when 5 or more years old | minor | high | yes |
| `freshness.broken_links` | links to the site's own pages returning 404/410/DNS failure after one GET retry (1-2 = minor, 3 or more = major); external links and Cloudflare `/cdn-cgi/` links are never judged | minor | high | yes |
| **tech** | | | | |
| `tech.platform` | WordPress, Wix, Squarespace, GoDaddy, Weebly, Shopify, Webflow, Joomla, Drupal, or custom/unknown (value only) | info | medium | no |
| `tech.analytics` | GA4/GTM/Meta Pixel/Plausible/Matomo present (value only) | info | medium | no |
| `tech.psi_accessibility` | PSI accessibility score: 90+ pass, 70-89 warn, below 70 fail | minor | high | no |
| `tech.psi_best_practices` | PSI best-practices score (value only) | info | high | no |

**Deliberately cut or deferred:** deep schema validation; per-page alt-text across a crawl; security-header suites beyond HSTS; legal-accessibility conformance; domain expiry via RDAP (**[DECIDE LATER]**, a cheap stretch if RDAP proves reliable).

**Confidence assignment.** High = protocol-level facts, or presence/absence on a server-rendered page where the fact is verifiable by viewing source. Medium = heuristic detection (forms, phone regex, tel links that may be injected by JS, link probes that can fail transiently, platform guesses). Low = subjective (thin content). A check may downgrade itself at run time (for example, `contact.click_to_call` becomes `unknown` on an unrendered shell).

## 10. Scoring

- Severity → points: **critical 10, major 6, minor 3, info 0** (config-overridable).
- Status → fraction earned: `pass` 1.0, `warn` 0.5, `fail` 0.0. `info`, `na`, and `unknown` are excluded from the denominator.
- `score = round(100 × earned / possible)` over included checks. Also store per-category sub-scores in `evidence`.
- **Critical cap:** if any critical check fails, the score is at most **49**, so every seriously broken site ranks above every working one.
- `coverage = possible_known / possible_all_applicable` (0-1). If coverage is under 0.6 the score is **provisional**: shown with an asterisk, sorted last, never presented as a clean number.
- `score_version` is stored on every run. Changing weights or thresholds bumps it, so old and new scores are never mixed silently.
- `unreachable` runs: score 0, status shown. That includes a site whose every homepage address answers with an HTTP error page (4xx/5xx other than 401/403/407/429): the server is up but the website is gone. `blocked` and `robots_disallowed` runs: score `NULL` (excluded from ranking, listed under manual review).
- Weights and thresholds were tuned after the first real batches. Changing them is still a **[GATE]**.

## 11. SQLite schema

One database at `data/site_audit.db`. Migrations follow topic-miner: numbered SQL scripts in a `MIGRATIONS` dict in `db.py`, and a `schema_version` table that records the highest one applied, so `init_db` is safe to re-run. Timestamps are ISO-8601 UTC strings. Every audit belongs to a batch (`audit <url>` uses a batch named `oneoff`), which keeps history ready for monthly diffs later.

```sql
CREATE TABLE batches (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  source_path TEXT, source_sha256 TEXT, tool_version TEXT, config_json TEXT,
  created_at TEXT NOT NULL, finished_at TEXT);

CREATE TABLE sites (                       -- one per site key
  id INTEGER PRIMARY KEY, host TEXT UNIQUE NOT NULL, first_seen TEXT NOT NULL);

CREATE TABLE batch_rows (                  -- one per input CSV row
  id INTEGER PRIMARY KEY,
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  row_number INTEGER NOT NULL, row_key TEXT NOT NULL,   -- place_id or row-<n>
  name TEXT, url_raw TEXT, url_norm TEXT,
  site_id INTEGER REFERENCES sites(id),
  input_status TEXT NOT NULL, input_note TEXT, extra_json TEXT,
  UNIQUE (batch_id, row_number));

CREATE TABLE audit_runs (
  id INTEGER PRIMARY KEY,
  site_id INTEGER NOT NULL REFERENCES sites(id),
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT NOT NULL,   -- complete|partial|unreachable|blocked|robots_disallowed|needs_render|error
  score REAL, coverage REAL, score_version INTEGER NOT NULL, tool_version TEXT NOT NULL,
  final_url TEXT, platform TEXT,
  needs_manual_review INTEGER NOT NULL DEFAULT 0, note TEXT,
  UNIQUE (batch_id, site_id));

CREATE TABLE check_results (               -- one row per check per run
  id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES audit_runs(id) ON DELETE CASCADE,
  check_id TEXT NOT NULL, category TEXT NOT NULL,
  status TEXT NOT NULL,       -- pass|warn|fail|info|na|unknown
  severity TEXT NOT NULL,     -- critical|major|minor|info
  confidence TEXT NOT NULL,   -- high|medium|low
  value TEXT, finding TEXT NOT NULL, summary_line TEXT, verify_hint TEXT,
  evidence_json TEXT,
  points REAL NOT NULL, points_possible REAL NOT NULL,
  summary_eligible INTEGER NOT NULL,
  UNIQUE (run_id, check_id));

CREATE TABLE fetch_log (                   -- audit trail of every request (cached or not)
  id INTEGER PRIMARY KEY,
  run_id INTEGER REFERENCES audit_runs(id) ON DELETE CASCADE,
  url TEXT NOT NULL, via TEXT NOT NULL,    -- http|psi|render
  status_code INTEGER, error TEXT, elapsed_ms INTEGER,
  from_cache INTEGER NOT NULL, fetched_at TEXT NOT NULL);

CREATE VIEW latest_runs AS
  SELECT r.* FROM audit_runs r
  WHERE r.id = (SELECT MAX(id) FROM audit_runs WHERE site_id = r.site_id AND status <> 'error');
```

## 12. Outputs

All outputs for a batch go under `output/<batch>/`. `<slug>` = site key with dots → dashes.

```
output/<batch>/
  audits.csv                    # sa_ columns, one row per INPUT row, keyed by row_key
  <input-stem>.audited.csv      # optional: original columns + sa_ columns (new file)
  batch-summary.md              # ranked table + manual-review + no-website sections
  batch-summary.csv
  reports/<slug>.html           # printable one-page report
  reports/<slug>.summary.txt    # copy-paste email block
```

### 12.1 `audits.csv` columns

`row_key, name, url_raw, site_key, input_status, sa_status, sa_score, sa_coverage, sa_provisional, sa_critical_count, sa_major_count, sa_top_findings` (up to 3 short lines joined with ` | `), `sa_summary_text` (the pasteable block, `\n`-escaped), `sa_report_path, sa_platform, sa_psi_mobile, sa_https_ok, sa_viewport, sa_phone_visible, sa_click_to_call, sa_contact_form, sa_copyright_year, sa_needs_manual_review, sa_audited_at, sa_tool_version, sa_score_version`.

Blank-website rows appear with `input_status=no_website` and empty `sa_` fields, so they stay visible as a sales signal. `duplicate` rows carry the same `sa_` values as the row they duplicate.

### 12.2 Batch summary

Sections of `batch-summary.md`, in order:

1. **Ranked audits**: worst score first (most to talk about). Columns: rank, name, site, score (asterisk if provisional), status, top 3 findings, report file.
2. **Needs manual review**: `blocked`, `robots_disallowed`, `needs_render`, `unreachable`, `partial`. Each with the reason.
3. **No website** (from the CSV), count plus names.
4. **Not audited**: `not_a_website`, `skipped_not_target`, `invalid_url`, and duplicate mappings, each with the reason.

`batch-summary.csv` mirrors section 1 for sorting in a spreadsheet.

### 12.3 Language rules (apply to every `finding`, `summary_line`, `verify`, and template)

- State what was observed and when. Never state causes or outcomes ("you are losing customers").
- No traffic, ranking, or revenue claims. No comparisons to other firms.
- No legal or alarm words: ADA, lawsuit, violation, breach, hacked, negligent.
- A finding describes a verifiable fact about the site, and carries a "How to check" line.
- Use "we could not confirm" for `unknown`; never present unknowns as problems.
- Always mention strengths (passes) somewhere in the report. Tone: neutral, helpful, polite.
- PSI numbers always carry the date and the note that scores vary by a few points.

### 12.4 Per-site HTML report

Two self-contained files per site: `<slug>.html`, the deliverable a prospect may see (no "Worth checking" list, no check table), and `<slug>.internal.html`, the owner's copy with every section. Inline CSS, no JavaScript, no external requests. Print stylesheet for US Letter, sensible margins, no page break inside a finding. Target: one page, two at most.

```
┌────────────────────────────────────────────────────────┐
│ Website snapshot — Example Accounting LLC              │
│ example-accounting.com · checked Nov 18, 2026          │
│                                                        │
│ Overall: 61 / 100        (coverage 92%)  [phone shot] │
│                                                        │
│ Key findings (max 5; exactly what the email may say)   │
│  1. <finding>   Why it shows up: <one factual line>    │
│     How to check: <verify hint>                        │
│  ...                                                   │
│ Worth checking (max 5 contact items to confirm by eye) │
│ What's working (3-5 passes)                            │
│ All checks (compact table: check · result)             │
│   Not verified: <unknowns, labelled as such>           │
│ Footer: method note, date, sender name / contact line  │
└────────────────────────────────────────────────────────┘
```

- "Key findings" use the same rule as the email (12.5): `summary_eligible` checks with `status in (fail, warn)`, a `summary_line`, and confidence `high` (config `summary.min_confidence`), ordered by severity points then category variety (at most 2 per category).
- The phone screenshot is Lighthouse's final mobile render from the PSI call (no extra request), floated top right, so a person can spot layout problems no check can prove (overlapping elements, broken galleries). Omitted when PSI returned none.
- "Worth checking" lists, in this order, `contact.phone_visible`, `contact.click_to_call`, `contact.form`, `contact.contact_page` (each when `fail`, `warn` or `unknown`) and `contact.nap_phone_match` (only on `fail`/`warn`), with the finding and its verify hint. These are strong sales angles that pop-ups, iframes and bot walls can fool, so they are confirmed by eye and never emailed. The section is left out when empty.
- Low-confidence and `unknown` results appear only in the details table, as "Not verified".
- The footer states: automated checks, run on <date>, sites change, scores can vary. Sender name, business name, and contact line come from `[report]` config.
- Jinja2 template at `src/site_audit/reports/templates/report.html.j2`; the template contains no logic beyond loops and conditionals.

### 12.5 Plain-text summary (no LLM)

Built from check `summary_line` fields. Top `summary.max_findings` (default 3) eligible findings by the same ordering, plus one "working well" line (up to 2 passes).

**Illustrative example (fictional site, fictional numbers):**

```
Quick website snapshot for Example Accounting LLC (example-accounting.com), checked Nov 18, 2026:
- The page has no mobile viewport tag, so phones show it as a shrunken desktop page.
- Google's PageSpeed Insights scored the mobile version 49/100 on Nov 17, 2026 (check at pagespeed.web.dev; scores vary a few points).
- The footer says © 2019.
Working well: the site uses valid HTTPS, and the homepage has a title and description.
```

**Illustrative example when the first-choice findings are all unknown/low-confidence:** the block says "Quick website snapshot … nothing in the automated checks stood out as a high-confidence issue" and lists passes, rather than inventing problems.

### 12.6 Terminal output

Rich table per site for `audit <url>`: status, score, then one line per non-pass check. For `batch`: a progress bar with counts (done/skipped/blocked/failed) and the current site.

## 13. CLI

Naming should match zone-prospector (Typer, same verb style); **[GATE]** on any deviation.

| Command | Purpose |
|---|---|
| `site-audit audit <url> [--name N] [--refresh] [--no-links] [--no-psi] [--out DIR]` | one-off audit; prints the table and writes the report files |
| `site-audit batch <csv> [--name BATCH] [--url-column C] [--name-column C] [--id-column C] [--phone-column C] [--limit N] [--dry-run] [--fresh] [--refresh] [--retry-failed] [--include-skipped] [--no-links] [--with-input] [--out DIR]` | batch audit. `--dry-run` prints the classification plan (what gets audited, skipped, duplicated) and writes nothing |
| `site-audit export <batch> [--with-input CSV] [--out DIR]` | rebuild reports and CSV/MD from SQLite (no network) |
| `site-audit status [<batch>]` | counts by status; what is left to do |
| `site-audit checks` | list registered checks |
| `site-audit doctor [--no-psi-call]` | verify config, user agent, cache dir, PSI key (one test call) |

There is no `cache` command: `--refresh` bypasses the cache, and deleting `data/cache/` clears it.

Exit codes: 0 success; 1 usage or config error; 2 finished with sites needing manual review; 130 interrupted.

## 14. Summary generation and the optional LLM

- v1 output is fully deterministic (12.5). This is the baseline the owner judges first.
- If yes: a `Summarizer` provider interface with `template` (default), `ollama` (local, qwen3.5:4b), and `cloud` (explicit opt-in, key via env). The LLM may only rephrase the already-verified lines. Output is validated: every number, domain, and year in the result must appear in the input, otherwise fall back to the template text. Never used by checks, scoring, or the HTML report's findings.
- At about 40 sites per batch, cost and speed are not meaningful differences between local and cloud; the only real difference is prose quality.

## 15. Config (`config/site-audit.yaml`) and secrets

YAML validated by pydantic models in `config.py`, matching zone-prospector and topic-miner. Every loader takes its path as a required argument; a bad file fails fast with a readable error.

```yaml
http:
  # {version} is filled in at runtime. Set the real contact before any real batch.
  user_agent: "site-audit/{version} (+https://example.com/bot; mailto:CHANGE_ME)"
  min_delay_seconds: 2.0       # between requests to the same host, plus small jitter
  connect_timeout: 10
  read_timeout: 20
  max_redirects: 8
  max_body_bytes: 2000000

cache:
  dir: data/cache
  ttl_days: 7

input:                         # CSV column names; each can be overridden by a CLI flag
  url_column: website
  name_column: name
  id_column: place_id
  phone_column: phone

links:
  max_internal: 25
  max_external: 10

psi:
  timeout: 120

scoring:
  severity_points: {critical: 10, major: 6, minor: 3, info: 0}

summary:
  max_findings: 3
  min_confidence: high         # contact checks go to "worth checking"

report:
  business_name: ""
  sender_name: ""
  contact_line: ""
```

Secrets only in `.env` (git-ignored; `.env.example` committed), read with `python-dotenv`: `PSI_API_KEY`, and later any LLM key. `data/` and `output/` are git-ignored.

## 16. Testing strategy

- `pytest` + `ruff`. No test touches the real network (conftest blocks sockets); HTTP is mocked with `respx`; TLS is represented by plain `TlsInfo` data.
- **Per check:** pass, fail, and unknown cases using small hand-written HTML fixtures.
- **Inputs:** a large parametrized table of messy URLs (scheme-less, trailing junk, multi-URL cells, tracking params, deep links, `mailto:`, IPs, directories, duplicates).
- **Fetch layer:** cache hit makes zero network calls; robots disallow blocks; 403 → one retry → `blocked`; `Retry-After` honored and capped; redirect chain recorded; body cap respected.
- **Scoring:** weights, `unknown` exclusion, coverage, provisional flag.
- **Reports:** golden-file tests for HTML and summary text rendered from a fixed DB fixture.
- **Pipeline:** whole-site audit against a fake transport; resume test (interrupt after N sites, rerun, assert no refetch and no duplicate rows).
- **Live smoke** tests are marked `@pytest.mark.live` and excluded by default.
