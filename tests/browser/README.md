# Browser tests

Install once:

```bash
cd tests/browser
npm install
npx playwright install chromium
```

Run against a local service (legacy token or session credentials as required):

```bash
PANELFORGE_URL=http://127.0.0.1:8099 \
PANELFORGE_USER=u PANELFORGE_PASSWORD=demo \
node rc4_check.mjs
```

The RC4 suite covers series policy and alias forms, per-book policy, gallery
thumbnails/filtering and one-click audit ZIP download. The editor suite covers
panel editing, candidates, zoom preview, save/re-export, approval and
persistence. The auth suite starts from a fresh `/setup` token and verifies
session/cookie/CSRF/password behavior.
