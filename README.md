# site-audit

site-audit checks small-business websites and writes a one-page report and a
short plain-text summary for each site. It also ranks a whole list of sites so
you know which ones to look at first. It only reads public pages, and it writes
files. It never sends email or posts anything.

It runs on your own computer, and it keeps your results on your machine.

## Before you start

You need:

- **Python 3.12 or newer.** Check with `python3 --version`.
- **uv**, a free tool that installs everything else. Install it from
  https://docs.astral.sh/uv/getting-started/installation/
- **A PageSpeed Insights key** (optional, but recommended). See "API keys" below.

## Get it running (about 5 minutes)

Open a terminal in the folder you downloaded this project into, then run:

```bash
uv sync                          # installs everything the tool needs
cp .env.example .env             # creates your private settings file
uv run site-audit doctor         # checks the setup and lists anything missing
```

`doctor` is safe to run any time. It never shows key values.

## Set your contact details (required)

Websites see a short identification line whenever this tool visits them. Before
you run any audit, open `config/site-audit.yaml` and replace every `CHANGE_ME`
in the `user_agent` line with your own details:

```yaml
user_agent: "site-audit/{version} (+https://your-site.example/bot; mailto:you@your-site.example; Your Business Name, doing a slow one-time check of public pages)"
```

Until you do, `doctor` and every audit print a warning. Use a real address that
you read, so a site owner who has a question can reach you.

## API keys

Keys go in the `.env` file. Open it in any text editor and paste the key after the `=` sign.
Keep the file private: git ignores it, so it is never uploaded.

| Key | Needed for | Where to get it |
|---|---|---|
| `PSI_API_KEY` | Google PageSpeed speed scores. Without it, Google allows far fewer checks | In Google Cloud Console, create an API key and enable the "PageSpeed Insights API". Restrict the key to that API. |

Example of a finished line in `.env`:

```
PSI_API_KEY=paste-your-key-here
```

## Try it

Audit one website:

```bash
uv run site-audit audit https://example.com
```

Audit a whole list of websites from a CSV file (the sample is in `tests/fixtures/`,
and your own file only needs a column with each website's address):

```bash
uv run site-audit batch path/to/your-list.csv
uv run site-audit status          # shows how far a batch has got
```

Batches are resumable. If you stop one, run the same command again and it
continues where it left off. Your input file is never changed.

## What a summary looks like

Each site gets a short plain-text summary you can copy into an email. Here is
a sample for a made-up business:

```
Quick website snapshot for Example Accounting LLC (example-accounting.com), checked Nov 18, 2026:
- Google's PageSpeed Insights scored the mobile version 49/100 on Nov 18, 2026 (check at pagespeed.web.dev; scores vary a few points).
- The homepage has no mobile viewport tag, so phones show it as a shrunken desktop page.
Working well: the security certificate is valid, and the site loads over HTTPS.
```

## Common commands

| Command | What it does |
|---|---|
| `doctor` | Checks the setup and lists anything missing |
| `audit URL` | Audits one website and writes its report |
| `batch CSV` | Audits every website in a list and writes a ranked summary |
| `status` | Shows the progress of batches |
| `export` | Rebuilds reports from saved results, without visiting any site |
| `checks` | Lists every check the tool runs |

Every command accepts `--help`, for example `uv run site-audit batch --help`.

## Where your files go

| Folder | What is in it | Shared? |
|---|---|---|
| `config/` | Your settings, including the contact line | Yours (keep private if it holds real contact details) |
| `data/` | Saved results and the cache | Never (git ignores it) |
| `output/` | Reports and summaries | Never (git ignores it) |
| `.env` | Your API key | Never (git ignores it) |
| `examples/` | Sample output for a made-up business | Yes |

To keep these somewhere else, for example on a larger drive, set the
environment variable `SITE_AUDIT_HOME` to that folder. `doctor` then looks there.

## Remove the demo and test data

The repo ships with a made-up sample and no real results. When you are ready for
real work, remove anything you do not need. Each step is safe, because the tool
rebuilds what is missing.

**1. Remove the sample output** (optional): delete the files in `examples/`.

**2. Empty the data and output folders** (keeps the folders):

```bash
rm -rf data/* output/*                   # Mac or Linux
```

On Windows, open `data` and `output` in File Explorer, select everything inside
each, and delete it.

**3. Clear placeholder values in `.env` and `config/site-audit.yaml`.** Delete the
text after `PSI_API_KEY=`, and make sure no `CHANGE_ME` placeholder is left in
the `user_agent` line once you have set your own.

**4. Check the setup:**

```bash
uv run site-audit doctor
```

**Test data.** The automated tests write only to temporary folders outside this
project, so `uv run pytest` does not change `data/`, `output/` or `config/`.

## Costs and limits

- Visiting websites is free, but site-audit waits at least two seconds between
  requests to the same site, and it stops when a site blocks it.
- PageSpeed Insights is free within Google's quota. Scores vary by a few points
  from one run to the next, so the report gives the date each score was taken.

## Being a good visitor

- It checks each site's robots.txt and follows it.
- It identifies itself with your contact line, and it never pretends to be a browser.
- If a site blocks it or shows a challenge page, it records that and moves on.
  It does not try to get around the block.

## More detail

- [docs/SPEC.md](docs/SPEC.md): how the checks work and how results are scored

## License

MIT. See [LICENSE](LICENSE).
