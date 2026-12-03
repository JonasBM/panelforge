# Vendored: calibre KFX Output `kfxlib`

`src/panelforge/_vendor/kfxlib/` is a verbatim copy (minus three Kindle Previewer
authoring modules that PanelForge does not use) of the `kfxlib` package from
John Howell's **calibre KFX Output** plugin, as vendored by the `kckfxgen`
project at commit `29200c94ec2b743e1015944e492fd361be5a8e60`.

- Upstream: https://github.com/dstaley/calibre-kfx-output (kfxlib)
- Reference vendor: https://github.com/Exhen/kckfxgen
- Author: John Howell <jhowell@acm.org> and contributors
- License: GNU General Public License v3 (see `COPYING`)

The library implements the KPF → KFX container serializer used by the calibre
KFX Output plugin. PanelForge uses it only for that serialization step; the KDF
(KPF database) is authored by PanelForge. The library is unmodified.

Removed (unused, Kindle Previewer-only): `generate_kpf_common.py`,
`generate_kpf_using_cli.py`, `previewer_prep_epub.py`.

Because PanelForge links this GPLv3 code, PanelForge itself is distributed
under AGPL-3.0-or-later (AGPLv3 is compatible with, and incorporates, GPLv3).
