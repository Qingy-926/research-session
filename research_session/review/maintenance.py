"""Local dispatch command for ledger backfill."""

from . import ledger as review_ledger


def dispatch_backfill(args, emit):
    if not args.ledger_backfill:
        return
    try:
        summary = review_ledger.backfill(args.ledger_backfill, args.ledger_dir, read_only=args.dry_run)
        emit({"ok": True, "stage": "ledger_backfill", "local_only": True, **summary}, 0)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "ledger_backfill", "error": str(exc)}, 2)
