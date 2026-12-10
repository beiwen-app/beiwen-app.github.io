# beiwen-app.github.io

## Cross-app directory

`data/other-apps.json` is the source of truth for the homepage app cards, localized links, and official icon sources. Icon files are kept under `assets/apps/`. After editing the data, regenerate the crawlable HTML with `python3 scripts/generate-app-directory.py`; use `python3 scripts/generate-app-directory.py --check` to verify the generated section is current. The cards are present in static HTML, while `js/main.js` only switches their displayed language and locale-specific URLs.

## Local preview and responsive tests

This is a static site; no development-server or browser-test runner is configured. For local preview, bind only to loopback:

```sh
python3 -m http.server 8000 --bind 127.0.0.1
```

Open `http://127.0.0.1:8000/` in a browser or point Playwright at that URL. If port 8000 is occupied, choose another available local port and use it in both the command and URL. Test mobile and tablet layouts with browser viewport/device emulation; do not expose the server over Wi-Fi for phone testing. Never bind to `0.0.0.0`, `::`, or a LAN address, or use tunnels or port forwarding. Stop the preview server when testing is finished.