"""Review-domain models and adapters.

The on-disk format for new receipts is ``research-session/review`` with an
integer ``format``. Historical v1/v2 receipts are read through the same model
so callers never branch on the schema string.
"""

from __future__ import annotations

from .io import read_receipt, receipt_bytes, write_receipt
from .receipt import Lineage, Receipt, Review
from .schema import FORMAT, LEGACY_SCHEMAS, SCHEMA

__all__ = [
    "FORMAT",
    "LEGACY_SCHEMAS",
    "SCHEMA",
    "Lineage",
    "Receipt",
    "Review",
    "read_receipt",
    "receipt_bytes",
    "write_receipt",
]
