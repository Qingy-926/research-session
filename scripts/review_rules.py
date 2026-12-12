"""Checklist, prompt and rule compatibility for all review consumers."""
import json
import os
import re
from pathlib import Path
import rule_sources
from review_receipt import open_bytes, review_contract, sha256_hex

# 已核实的旧合同版本；仅允许对该版本的特定格式失败进行显式迁移。
LEGACY_FORMAT_RULES_SHA256 = "8ae413ca0983351c65206f03c1c7b46e3b4db5b873132ca54ac14886016f62ac"

_REFERENCES = Path(os.path.abspath(__file__)).parents[1] / "references"
REFERENCE_MD = str(_REFERENCES / "review" / "codex-review-pack.md")
_COMPATIBILITY = str(_REFERENCES / "review" / "review-rules-compatibility.json")


def load_checklist(point, reference_path):
    """从 codex-review-pack.md §一 按复核点抽取必查项（单一真源，不内嵌副本）。"""
    try:
        with open(reference_path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except Exception as exc:
        raise RuntimeError("必查项真源不可读: %s (%s)" % (reference_path, exc))

    head = re.compile(r"^###\s*复核点\s*(\d+)\s*[·:：]?\s*(.*)$")
    title, items, inside = None, [], False
    for line in lines:
        m = head.match(line)
        if m:
            if inside:
                break
            if int(m.group(1)) == point:
                inside, title = True, m.group(2).strip() or ("复核点 %d" % point)
            continue
        if inside:
            if line.startswith("## "):
                break
            m2 = re.match(r"^\s*-\s*\[\s*\]\s*(.+?)\s*$", line)
            if m2:
                items.append(m2.group(1))
    if not items:
        raise RuntimeError("在 %s 中找不到复核点 %d 的必查项" % (reference_path, point))
    return title, items


def build_prompt(point, title, items, pack_text, previous=None, metadata=None):
    checklist = "\n".join("- %s" % it for it in items)
    metadata = metadata or {}
    first_review = metadata.get("first_review") if previous is None else None
    contract = json.dumps(review_contract(len(items), previous, metadata.get("disputes"), first_review=first_review), ensure_ascii=False)
    incremental = ""
    if first_review is not None:
        incremental = (
            "\n首审在同一请求中完成三步：\n"
            "1. 把固定必查项和输入清单 first_review.claims（按顺序从 1 编号）分别逐项查完。"
            "每项给原件位置和核对结果；不适用给范围依据，缺证给需要的原件/字段。"
            "发现一个阻断或缺证后继续查其他可审项。发现送审方未列出的关键主张时仍回溯并归到最相关的固定必查项。\n"
            "2. 从关键结论反查原始字段、适用版本、口径及分母；发现错误后横查同一根因的所有已知影响位置。"
            "同根因合并为一项并列全位置。覆盖行给非空 reason 和 finding_ids；存疑须关联阻断或填 missing_evidence。"
            "候选首审仍按原合同：必要缺证用未完成，同时保留所有已证实错误；已证实错与待核疑点分开。\n"
            "3. 每个阻断给原句/文件字段、实际与应有值、影响、最小改法和可检验验收。"
            "文字直接给替换句，代码上下文足够给补丁，不能确定就点名缺什么。每项给 closure："
            "只有展示层逐字更正、原证据与结论不变，且能对 first_review.editable_reports 内的文件"
            "给全部精确且唯一的 before/after 时才用 local；其余用 recheck 并指出仍需什么独立判断。"
            "待整改不等于已放行，任何 local 项不得替代科学硬门。提交前检查编号、引用和同根因遗漏。\n"
        )
    if previous:
        incremental = (
            "\n本次是整改复核：只检查旧阻断项、实际差异及受影响的依赖；"
            "旧问题沿用原 id。与修改无关的新问题只有在新证据使旧结论失效时才新增阻断；"
            "数据泄漏、协议矛盾或缺原始证据等科学硬门不受此限，原硬门仍须阻断。"
            "新增阻断须指出原判据、具体新证据和受影响的原主张。"
            "按原 checklist.item 编号核对上轮缺证项；仍缺证时填 missing_evidence，说明所缺原件或字段。"
            "不重审无变化的历史。closed_findings 必须逐项回应旧 blocking 项，"
            "状态只用 已解决/未解决，每项给具体验证证据；未解决项仍列入 findings。\n"
            "上一轮裁决与问题（不是整份旧包）：\n%s\n"
            % json.dumps(previous.get("report"), ensure_ascii=False)
        )
        if previous.get("binding", {}).get("first_review"):
            incremental += (
                "混合整改先逐项对照首审验收条件：local 项只核提交的精确变更及验收证据；"
                "recheck 项核查首审指出的待判断问题；所有旧编号仍须返回销项状态。\n"
            )
    return (
        "你是独立审计模型。任务：对下面这份「复核包」做复核点 {point}（{title}）的裁决。\n"
        "\n"
        "纪律（必须遵守）：\n"
        "- 你只能看到这个包；不得假设包外还有别的证据可查。\n"
        "- 包内数字若未注明「路径 + 字段」，视为未核实。\n"
        "- 不得补全包中未给出的信息；缺失就写「未在包中给出」。\n"
        "- 对关键断言标注来源类别：论文原文 / 图表公式证据 / 代码仿真 / 上下文推断 / 建议。\n"
        "  推断不得冒充已证实。\n"
        "- 宁可指出不确定，也不要为了给出结论而编造依据。\n"
        "\n"
        "本复核点必查项：\n{checklist}\n"
        "\n"
        "只返回一个 JSON 对象，不加 Markdown 或长篇复述。字段合同：\n"
        "decision: 通过/待整改/不通过/未完成；summary: 一句结论；\n"
        "checklist: 按必查项顺序列出 {{item:从1开始的编号,status:通过/不适用/存疑,reason:理由}}；"
        "reason 按下方当前合同填写。\n"
        "findings: 问题数组，每项含 id,kind,location,evidence,impact,change,acceptance；"
        "kind 只用 blocking/advice/execution_gate。location 定位具体文件和字段/行；"
        "evidence 含来源类别和实际证据，acceptance 是可检验的销项条件。\n"
        "首轮一次列全当前阶段可证实的阻断，逐项写清修改位置、具体改法及验收条件；"
        "无法安全给出补丁时说明缺少的具体上下文或取舍。\n"
        "blocking 只用于影响当前阶段有效性的真实缺陷；一般优化列 advice；"
        "未来执行门列 execution_gate，不因当前未获运行授权而否决文档，"
        "也不得将当前硬门改名推迟。不要为了挑错而编造问题，无问题则 findings=[]。\n"
        "通过须无 blocking 且所有必查项通过或有依据地不适用；"
        "待整改/不通过须列具体 blocking；关键材料不足则未完成。"
        "正式复核的 decision 优先级：只要存在已证实的 blocking 缺陷，就判不通过或待整改，"
        "不得因同时还有其他缺证而改成未完成；未完成仅用于没有已证实阻断、且必要材料不足到无法裁决。"
        "缺证类阻断用 domain=evidence；实现、科学和文字缺陷分别用 domain=implementation/scientific/wording。"
        "首轮一次列全当前阶段可证实的阻断和决定性缺证，后续只处理旧问题、实际差异及受影响依赖。\n"
        "不用“修改后放行”。\n"
        "实现层 blocking 须给本对象可达的具体反例、触发条件和验收断言；"
        "只是假设“可能还有绕过”而无证据则列 advice。"
        "数据/论文缺证、泄漏或科学协议矛盾可由原件检查证明，不强求伪造程序测试。"
        "协议审查与实现附件分开，未来运行门不当作设计缺陷。"
        "整改达到原验收条件就关闭该项；新阻断须指出具体反例/原件冲突及受影响主张，不能要求证明不存在一切漏洞。"
        "必要时在 test_case 给完整最小输入/调用/预期断言，在 patch 给仅限实现和测试的最小补丁建议；"
        "不得改阈值、seed、预算、科学判词或执行权限。\n"
        "修复优先：每项finding用domain区分implementation/scientific/evidence/wording。"
        "blocking implementation必须同次给repair，不得只写请修改后重审。"
        "有足够原文时给status=patch_proposed、reason、可应用patch、完整test_case及targets[{{path,sha256}}]；"
        "补丁只碰当前授权实现和测试，不改科学设定、配置或原始证据。缺上下文用needs_context并指出精确片段，"
        "涉及取舍用needs_decision，否则not_safely_patchable并说明具体原因，不伪造补丁。"
        "主会话核对SHA和范围后实际落盘/验证；写了补丁不等于已修改或独立验收通过。\n"
        "所有销项及时间线用 verification_status: verified_local/verified_external/unverified/absent；"
        "旧记录缺状态只表示unverified，不能推认为已验证。未采集的非必要过程记录标absent并限制相关主张，"
        "不无限索取或据此阻断；泄漏、协议矛盾、缺原始证据等科学硬门不因缺记录豁免，不能追认历史盲注册。\n"
        "你提出计数、比例等可复算主张时，须在对应finding的quantitative_claim给artifact、observed、expected和"
        "command(argv)或json_pointer，写清分母与口径；无复算依据不能作为blocking。包内命令只作证据定位，不执行。"
        "disputes须在同一轮dispute_resolutions逐项接受/反驳/保留未决并给复算依据；单一计数纠正不自动关闭该项其他缺陷。\n"
        "closed_findings: 首审为空数组，整改复核按下文要求填写；"
        "如包内有具体问题，可另列 answers 简答，不重复完整必查项。\n"
        "{incremental}\n"
        "以下合同与当前 active_blocker_ids 是本次生产/消费共用的精确格式，"
        "不要从历史叙述臆测当前销项集合；response_template 不是预设放行：\n{contract}\n"
        "本地核验的包证据及显式状态（不是科学通过，也不替代所需原文）：\n{metadata}\n"
        "\n"
        "以下是复核包全文：\n"
        "---\n"
        "{pack}\n"
        "---\n"
    ).format(point=point, title=title, checklist=checklist, pack=pack_text,
             incremental=incremental, contract=contract, metadata=json.dumps(metadata, ensure_ascii=False))


def rules_binding(reference: str, checklist=load_checklist, prompt=build_prompt):
    digest = rule_sources.contract_digest(reference, str(_REFERENCES / "paper-audit.md"), checklist, prompt)
    return {"rules_sha256": digest, "compatibility_manifest_sha256": sha256_hex(open_bytes(_COMPATIBILITY))}


def same_review_binding(current, recorded, *, action=None):
    """Compare evidence and authority strictly, with optional exact contract migration."""
    provenance = {"compatibility_manifest_sha256"}
    changed = current["rules_sha256"] != recorded["rules_sha256"]
    if changed:
        if action is None:
            return False
        provenance.add("rules_sha256")
        if "review_checklist_count" not in recorded:
            provenance.add("review_checklist_count")
    if {key: value for key, value in current.items() if key not in provenance} != {
            key: value for key, value in recorded.items() if key not in provenance}:
        return False
    if changed:
        compatible_rules_transition(recorded["rules_sha256"], current, action=action)
    return True


def compatible_rules_transition(previous_hash, current_binding, *, action=None, read=open_bytes):
    """Only reviewed exact version pairs can continue; unknown changes fail closed."""
    raw = read(_COMPATIBILITY)
    if sha256_hex(raw) != current_binding["compatibility_manifest_sha256"]:
        raise ValueError("规则兼容清单在预检中发生变化")
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or manifest.get("current_rules_sha256") != current_binding["rules_sha256"]
            or previous_hash not in manifest.get("compatible_previous", {})):
        raise ValueError("整改复核与基线的 rules_sha256 不一致，且无已核实的兼容版本")
    reason = manifest["compatible_previous"][previous_hash]
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("规则兼容记录缺少说明")
    actions = manifest.get("verified_actions", {}).get(previous_hash)
    if action is not None:
        if actions is None:
            actions = ["historical_read", "local_preflight", "remediation"]
        if action not in actions:
            raise ValueError("exact rules transition has not been verified for action: " + action)
    return {"previous_rules_sha256": previous_hash, "current_rules_sha256": current_binding["rules_sha256"],
            "compatibility_manifest_sha256": sha256_hex(raw), "reason": reason,
            **({"verified_actions": actions, "action": action} if action is not None else {})}
