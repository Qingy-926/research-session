"""Read a predecessor receipt for continuation or version review."""
import json
import os

from . import reader as review_receipt
from .reader import load_receipt, open_bytes


def cycle_of(receipt):
    value = receipt.get("cycle", 1)
    if type(value) is not int or value < 1:
        raise ValueError("复核回执 cycle 无效")
    return value


def related_receipts(pack_path, binding, checklist_count):
    """Receipts for the same object in the pack directory."""
    found = []
    with os.scandir(os.path.dirname(os.path.abspath(pack_path))) as entries:
        for entry in entries:
            if not entry.is_file() or not entry.name.endswith(".review.json"):
                continue
            try:
                raw = open_bytes(entry.path)
                candidate = json.loads(raw)
            except (ValueError, OSError):
                continue
            scope = candidate.get("binding", {}) if isinstance(candidate, dict) else {}
            if (isinstance(candidate, dict) and "unattended" not in candidate
                    and scope.get("review_id") == binding["review_id"]
                    and scope.get("point") == binding["point"]):
                receipt, _, _ = review_receipt.validate_receipt_data(candidate, checklist_count)
                found.append((entry.path, receipt))
    return found


def read_predecessor(args, count):
    if review_receipt.identity(os.path.dirname(args.pack)) != review_receipt.identity(os.path.dirname(args.previous)):
        raise ValueError("复核包与上一轮回执须在同一目录")
    return load_receipt(args.previous, count)
