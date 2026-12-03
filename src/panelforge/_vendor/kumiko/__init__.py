"""Vendored official Kumiko (AGPL-3.0), as used by Pannello.

Upstream: https://github.com/njean42/kumiko commit
9d587ae9498bc84dfda06fc19c6ad89f421bec14. Only local change: package-relative
imports. See VENDOR.md and LICENSE.
"""

from .kumikolib import Kumiko

__all__ = ["Kumiko"]
