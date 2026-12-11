"""Local dispatch commands for recovery and ledger backfill."""

import review_ledger

_RECOVERY_EVIDENCE_FLAGS = ("--recovery-evidence", "--recovery-sha256", "--confirm-recovery-review")

# 动作登记项包含旧旗标（可为 None）、输出 stage 和处理函数。保留 stage 字面量供契约检查。
# 新操作在此登记，诊断对应关系只改 _recovery_options，不在 _dispatch_main 按族加分支。
_RECOVERY_COMMANDS = {
    "send-lock": (_RECOVERY_EVIDENCE_FLAGS, {
        "template": ("--recovery-template", {"stage": "recovery_template"},
                     review_ledger.send_lock_recovery_template),
        "apply": ("--recover-send-lock", {"stage": "send_lock_recovery"}, review_ledger.recover_send_lock),
        "revoke": ("--revoke-send-recovery", {"stage": "recovery_revocation"}, review_ledger.revoke_send_recovery),
    }),
    "fixture": (("--fixture-attestation", "--fixture-sha256", "--confirm-independent-review"), {
        "template": ("--fixture-template", {"stage": "fixture_template"}, review_ledger.fixture_attestation_template),
        "apply": ("--resolve-fixture", {"stage": "fixture_resolution"}, review_ledger.resolve_reviewed_fixture),
        "revoke": ("--revoke-fixture", {"stage": "fixture_revocation"}, review_ledger.revoke_false_receipt_resolution),
    }),
    "deadlock": (("--deadlock-attestation", "--deadlock-sha256", "--confirm-independent-review"), {
        "template": ("--deadlock-template", {"stage": "deadlock_template"}, review_ledger.deadlock_attestation_template),
        "apply": ("--resolve-deadlock", {"stage": "deadlock_resolution"}, review_ledger.resolve_deadlock),
        "revoke": ("--revoke-deadlock", {"stage": "deadlock_revocation"}, review_ledger.revoke_deadlock_resolution),
    }),
    "intent": ((), {
        "apply": ("--resolve-ledger", {"stage": "ledger_resolution"}, review_ledger.resolve_intent),
    }),
}


def _recovery_options(target):
    options = {
        "send_intent": {"intent": "核对原请求和已登记回执，缺少终态证据时保留未知"},
        "lock": {"send-lock": "核对锁实例、原进程、完整发送历史和独立核查记录",
                 "deadlock": "仅用于来源不明的历史残留，先独立核实并留存原件"},
        "receipt": {"fixture": "核对非权威夹具的原件、生成来源和独立审核记录",
                    "deadlock": "核查原回执的位置、来源及其与台账的绑定"},
        "unreadable": {"deadlock": "核对不可解析的条目及其独立审核证据"},
        "coverage": {"deadlock": "先恢复扫描可读性。历史残留须独立审核并绑定扫描根"},
    }
    return options.get(target["kind"], {})


def _run_recovery(args, family, action, entry_id, evidence_flags, evidence_values, emit):
    home = args.ledger_dir
    _, actions = _RECOVERY_COMMANDS[family]
    _, stage, handle = actions[action]
    if family == "intent":
        if not args.ledger_note or not args.ledger_note.strip():
            emit({"ok": False, "stage": "args", "error": "--resolve-ledger 须同时给 --ledger-note 说明核查依据"}, 2)
        try:
            result = handle(home, entry_id, args.ledger_note.strip(), receipt_path=args.ledger_receipt)
            emit({"ok": True, **stage, "local_only": True, **result}, 0)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, **stage, "error": str(exc)}, 2)

    base = {"ok": True, "local_only": True, "gate_passed": False}
    try:
        if action == "template":
            emit({**base, **stage, "template": handle(home, entry_id)}, 0)
        if action == "revoke":
            result = handle(home, entry_id, args.ledger_note)
            fields = result if family == "send-lock" else {"resolution": result}
            emit({**base, **stage, **fields}, 0)
        evidence, digest, confirmed = evidence_values
        if not evidence or not digest:
            raise ValueError(f"须提供 {evidence_flags[0]} 和 {evidence_flags[1]}")
        if not args.dry_run and not confirmed:
            raise ValueError(f"应用前须核对独立核查原件并给出 {evidence_flags[2]}")
        result = handle(home, entry_id, evidence, digest, dry_run=args.dry_run)
        fields = result if family == "send-lock" else {"resolution": result, "applied": not args.dry_run}
        emit({**base, **stage, **fields}, 0)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # 旧命令的错误输出沿用该族的 apply stage。
        _, error_stage, _ = actions.get("apply", actions[action])
        emit({**base, **error_stage, "ok": False, "error": str(exc)}, 2)


def dispatch_recovery(args, argv, emit):
    used = {arg.partition("=")[0] for arg in argv if arg.startswith("--")}
    parsed = {"--" + name.replace("_", "-"): value for name, value in vars(args).items()}
    # Detect parsed aliases too: argparse abbreviations must not fall through to sending.
    unified = any(value is not None for value in (args.review_recovery, args.recovery_type, args.recovery_action))
    legacy = next(((family, action, flag, evidence_flags)
                   for family, (evidence_flags, actions) in _RECOVERY_COMMANDS.items()
                   for action, (flag, _, _) in actions.items() if flag and parsed[flag] is not None), None)
    allowed = {"--ledger-dir"}
    evidence_flags = ()
    if unified:
        action = args.recovery_action or "diagnose"
        family, entry_id = args.recovery_type, args.review_recovery
        allowed.update(("--review-recovery", "--recovery-action"))
        if action != "diagnose":
            allowed.add("--recovery-type")
        evidence_flags = _RECOVERY_EVIDENCE_FLAGS
    elif legacy:
        family, action, flag, evidence_flags = legacy
        entry_id = parsed[flag]
        allowed.add(flag)
    else:
        auxiliary = {flag for flags, _ in _RECOVERY_COMMANDS.values() for flag in flags}
        if any(parsed[flag] not in (None, False) for flag in auxiliary | {"--ledger-note", "--ledger-receipt"}):
            emit({"ok": False, "stage": "args", "error": "复核恢复参数须配合对应的恢复命令"}, 2)
        return

    _, actions = _RECOVERY_COMMANDS.get(family, ((), {}))
    if action == "apply":
        if family == "intent":
            allowed.update(("--ledger-note", "--ledger-receipt"))
        else:
            allowed.update((*evidence_flags, "--dry-run"))
    elif action == "revoke":
        allowed.add("--ledger-note")
    valid_action = family is None if action == "diagnose" else action in actions
    extra = " ".join(sorted(used - allowed))
    if not entry_id:
        emit({"ok": False, "stage": "args", "error": "复核恢复须给出台账记录编号"}, 2)
    if extra:
        emit({"ok": False, "stage": "args", "error": "复核恢复不接受这些参数：" + extra}, 2)
    if not valid_action:
        emit({"ok": False, "stage": "args", "error": "该恢复动作不适用于所选类型"}, 2)

    # 旧命令沿用各处理函数的目标校验；孤锁撤销接收的是 recovery_id。
    if unified and (family, action) != ("send-lock", "revoke"):
        try:
            target = review_ledger.recovery_target(args.ledger_dir, entry_id)
            options = _recovery_options(target)
            if action == "diagnose":
                emit({"ok": True, "stage": "recovery_diagnosis", "local_only": True,
                      "target": target, "recovery_options": options}, 0)
            if family not in options:
                raise ValueError("所选恢复类型不适用于该台账记录")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "recovery_diagnosis", "local_only": True, "error": str(exc)}, 2)
    _run_recovery(args, family, action, entry_id, evidence_flags,
                  tuple(parsed[flag] for flag in evidence_flags), emit)


def dispatch_backfill(args, emit):
    if args.ledger_backfill:
        try:
            summary = review_ledger.backfill(args.ledger_backfill, args.ledger_dir, read_only=args.dry_run)
            emit({"ok": True, "stage": "ledger_backfill", "local_only": True, **summary}, 0)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "ledger_backfill", "error": str(exc)}, 2)
