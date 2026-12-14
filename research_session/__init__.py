"""Shared runtime for the research-session plugin.

All runtime implementations now live in this package. Legacy ``scripts/*.py``
files are compatibility shims, not an import dependency.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "10.0.1"
