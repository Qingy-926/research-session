"""Compatibility shim for research_session.figures.research."""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research_session.figures import research as _impl  # noqa: E402

globals().update({name: value for name, value in vars(_impl).items() if not name.startswith("__")})

if __name__ != "__main__":
    sys.modules[__name__] = _impl
else:
    raise SystemExit(_impl.main())
