# Browser-level editor tests

These tests exercise the real WebUI in Chromium: panel drawing, move, resize,
split, merge, delete, undo/redo, candidate switching, zoom-region editing,
simulated Guided View preview, save, approval, persistence after reload, and
coordinate mapping at two display sizes.

```bash
cd tests/browser
npm install
# start a disposable PanelForge demo instance first (see docs/panel-editor.md)
PANELFORGE_URL=http://127.0.0.1:8099 \
PANELFORGE_USER=u PANELFORGE_PASSWORD='<local-token>' \
PANELFORGE_SHOTS=/tmp/panelforge-editor-shots \
npm test
```

The browser test intentionally modifies the demo book's overrides. Use a
disposable `/config`, `/metadata`, `/output` and a copied sample; never point it
at production libraries.
