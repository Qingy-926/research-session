"""Read and publish unified review receipts."""

from __future__ import annotations

import json
import os

from research_session.core.fs import publish_bytes, read_bytes
from research_session.core.jsonio import json_bytes

from .receipt import Receipt


def read_receipt(path: str | os.PathLike[str]) -> Receipt:
    data = json.loads(read_bytes(path).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("receipt must be a JSON object")
    return Receipt.from_dict(data)


def receipt_bytes(receipt: Receipt | dict) -> bytes:
    model = receipt if isinstance(receipt, Receipt) else Receipt.from_dict(receipt)
    return json_bytes(model.to_dict(), ensure_ascii=False)


def write_receipt(path: str | os.PathLike[str], receipt: Receipt) -> bytes:
    raw = receipt_bytes(receipt)
    publish_bytes(path, raw)
    return raw
