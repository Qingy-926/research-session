"""Compatibility shim for research_session.governance.evidence_context."""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research_session.governance import evidence_context as _impl  # noqa: E402

globals().update({name: value for name, value in vars(_impl).items() if not name.startswith("__")})

# Serve the implementation module itself from this name so module-level state and
# monkeypatching stay shared with the package module.
if __name__ != "__main__":
    sys.modules[__name__] = _impl
else:
    raise SystemExit(_impl.main())
