# beiwen-app.github.io

## Cross-app directory

`data/other-apps.json` is the source of truth for the homepage app cards, localized links, and official icon sources. Icon files are kept under `assets/apps/`. After editing the data, regenerate the crawlable HTML with `python3 scripts/generate-app-directory.py`; use `python3 scripts/generate-app-directory.py --check` to verify the generated section is current. The cards are present in static HTML, while `js/main.js` only switches their displayed language and locale-specific URLs.

## Local preview and responsive tests

This is a static site; no development-server or browser-test runner is configured. For local preview, bind only to loopback:

```sh
python3 -m http.server 8000 --bind 127.0.0.1
```

Open `http://127.0.0.1:8000/` in a browser or point Playwright at that URL. If port 8000 is occupied, choose another available local port and use it in both the command and URL. Test mobile and tablet layouts with browser viewport/device emulation; do not expose the server over Wi-Fi for phone testing. Never bind to `0.0.0.0`, `::`, or a LAN address, or use tunnels or port forwarding. Stop the preview server when testing is finished.

## SEO discovery and IndexNow

`sitemap.xml` and `sitemap.txt` list the same canonical HTTPS URLs in the same order, and `robots.txt` declares both sitemap URLs. Only verified content-change dates are set in `<lastmod>`.

`49411edc4fac169c79b7c4d9012ee4f6.txt` is the existing public IndexNow ownership verification file at the site root; it is not a secret or credential and should remain unchanged.

### Validation and unit tests

Run checks and mocked unit tests (no network calls):

```sh
python3 scripts/seo_discovery.py --check
python3 -m unittest scripts/test_seo_discovery.py
```

### Dry-run plan (no network)

Compute which canonical HTML URLs were added or modified between two published commits:

```sh
python3 scripts/seo_discovery.py --before <BEFORE_SHA> --after <AFTER_SHA>
```

Non-HTML changes (sitemap-only, key, script, CSS, or JS changes), removed files, and non-canonical HTML paths are excluded. JS-only page updates are deliberately not guessed and require separate manual review and approval.

### Manual post-deploy IndexNow notification

Submission is **not** an automated workflow or cron job. Only after the target commit is live and explicitly approved for submission, run with both `--submit` and the exact full 40-character `--after` commit SHA:

```sh
python3 scripts/seo_discovery.py \
  --before <BEFORE_SHA> \
  --after <FULL_AFTER_SHA> \
  --submit \
  --confirm-published <FULL_AFTER_SHA>
```

The script verifies local `HEAD` matches `--after`, checks that `sitemap.xml`, `sitemap.txt`, `robots.txt`, and `49411edc4fac169c79b7c4d9012ee4f6.txt` match the committed bytes, confirms the live key file and every planned canonical URL return HTTP 200 without redirects and match the committed bytes, and then sends one POST to `https://api.indexnow.org/indexnow`. Only HTTP `200`/`202` are accepted (meaning **notification accepted, not indexed**); failures are never retried automatically.