# Vendored: official Kumiko

`src/panelforge/_vendor/kumiko/` is the official Kumiko package as vendored by
Pannello, trimmed by Pannello to the runtime modules.

- Upstream: https://github.com/njean42/kumiko
- Upstream commit: 9d587ae9498bc84dfda06fc19c6ad89f421bec14
- Reference vendor: https://github.com/marcopiraccini/pannello (kumiko_vendor)
- License: GNU Affero General Public License v3 (see the vendored LICENSE)
- Local change: imports converted from top-level `lib...` to package-relative
  `..lib...`; Pannello's deterministic `remove` guard is retained.

PanelForge uses it only as a CPU computer-vision fallback when the gutter
segmenter finds fewer than two panels. No model, Magi, YOLO, PyTorch, CUDA or
network call is used.
