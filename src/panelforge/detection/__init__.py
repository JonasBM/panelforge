"""Panel detection backends.

Phase 1 ships the ``manual`` backend only. Automatic Kumiko/Pannello detection
is Phase 2 and is deliberately not importable here until its dependencies,
licence and fallback policy have been validated.
"""

from .base import Detector, DetectorResult
from .manual import FullPageDetector, ManualDetector

__all__ = ["Detector", "DetectorResult", "FullPageDetector", "ManualDetector"]
