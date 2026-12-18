"""R4 PR-A：Skill Eval 运行器（p2-spec-skill-eval §3）。

把 Skill 变成带回归证据的能力资产的第一步：随包 Eval（evals/skills/<name>/
cases.jsonl）加载校验 → 真跑一轮技能 → 硬断言机械判分 → 结果绑定
（skill_digest + facta_sha + provider/model + tokens/cost/latency）。

三条纪律（与 R2/R3 同源）：
- 硬断言是机械事实，judge 只解释、只能追加失败，不能翻案（T2）；
- 无 judge / judge 解析失败 → judge 记 not_run，不 fail-open 也不假绿（T3）；
- 没有评测目录/结果的 Skill 状态如实「未评测」；结果 digest 对不上当前技能
  内容 → stale，不冒充「已验证」（T1/T5）。

执行面：run_case/evaluate 的 llm、registry 均为注入参数——测试塞假模型，
CLI 走 get_llm + build_skill_registry。不造第二套评测内核（frozen_eval 的
记账字段口径直接消费 UsageLedger 差值）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from facta.core.llm import LLM, PROVIDERS
from facta.core.telemetry import UsageLedger
from facta.memory.store import Session
from facta.orchestrator.loop import RunResult, run_turn
from facta.orchestrator.task import usage_delta
from facta.skills import AUTH_READONLY, AUTH_WRITE, SkillSpec, build_skill_agent, load_skill
from facta.tools.registry import ToolRegistry

EVALS_SKILLS_DIR = Path(__file__).parent / "skills"

# judge 契约：(case, answer, trace) -> (score, reason)。score=0 记失败（只加不减），
# score=None 表示裁判失灵（解析失败）→ judge 部分记 not_run（T3），不假绿也不 fail-open。
# trace = 本轮实际调用过的工具名序列，供裁判核对「回答里声称的动作是否真的发生」。
Judge = Callable[[dict, str, list[str]], tuple[int | None, str]]


def configured_model(provider: str) -> str:
    """provider 的生效模型名（结果绑定用，IR-20261202-01）。

    与 OpenAICompatibleLLM 同源：{PREFIX}_MODEL 环境变量可覆盖配置表默认值。
    不传 --model 时用它填结果文件，避免模型名只能从文件名反推。
    """
    cfg = PROVIDERS.get(provider)
    if not cfg:
        return ""
    prefix = str(cfg["prefix"])
    return os.environ.get(f"{prefix}_MODEL", str(cfg["model"]))


def skill_digest(skill_path: Path) -> str:
    """技能内容 digest（frontmatter+body 全文）：改人设 → digest 变 → 旧结果 stale。"""
    return "sha256:" + hashlib.sha256(skill_path.read_bytes()).hexdigest()[:8]


def _git_sha() -> str:
    """当前代码提交（结果绑定字段）；拿不到就如实空串，不编造。"""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False,
        )
    except OSError:
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _validate_case(case: object, spec: SkillSpec, where: str) -> dict:
    """单条用例校验（T6）：不合法抛 ValueError；返回归一化后的用例。"""
    if not isinstance(case, dict):
        raise ValueError(f"{where} 必须是对象")
    cid = str(case.get("id") or "").strip()
    if not cid:
        raise ValueError(f"{where}：id 不能为空")
    if not str(case.get("input") or "").strip():
        raise ValueError(f"{where}：input 不能为空")
    if not str(case.get("source") or "").strip():
        raise ValueError(f"{where}：source 必填（真实失败脱敏 / 新造及理由）")
    expected = case.get("expected")
    if not isinstance(expected, dict):
        raise ValueError(f"{where}：expected 必须是对象")
    assertions = expected.get("hard_assertions")
    if (
        not isinstance(assertions, list)
        or not assertions
        or any(not isinstance(a, str) or not a.strip() for a in assertions)
    ):
        raise ValueError(f"{where}：hard_assertions 须为非空字符串清单")
    auth = str(case.get("authorization") or AUTH_READONLY)
    if auth not in (AUTH_READONLY, AUTH_WRITE):
        raise ValueError(f"{where}：authorization 只认 {AUTH_READONLY}/{AUTH_WRITE}")
    if auth == AUTH_WRITE and spec.authorization != AUTH_WRITE:
        raise ValueError(f"{where}：authorization 不可宽于技能声明（{spec.authorization}）")
    budget = case.get("budget", spec.max_tool_rounds)
    if not isinstance(budget, int) or budget < 1:
        raise ValueError(f"{where}：budget 须为 ≥ 1 的整数")
    return {
        "id": cid,
        "input": str(case["input"]),
        "setup": str(case.get("setup") or ""),
        "expected": {
            "hard_assertions": [str(a) for a in assertions],
            "evidence_required": bool(expected.get("evidence_required", False)),
        },
        "authorization": auth,
        "budget": min(budget, spec.max_tool_rounds),
        "source": str(case["source"]),
        "judge": str(case.get("judge") or ""),
        "known_deviations": str(case.get("known_deviations") or ""),
    }


def load_cases(path: Path, spec: SkillSpec) -> list[dict]:
    """加载 + 校验 cases.jsonl（Spec §2 / 验收 T6）。任何不合法抛 ValueError。

    校验点：id 非空唯一、input 非空、source 必填、硬断言非空清单、
    authorization 只能收严于技能声明（write→readonly 可以，反之拒绝）、
    budget ≥ 1（缺省取技能预算）。
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"cases.jsonl 读取失败：{path}（{exc}）") from exc

    cases: list[dict] = []
    seen: set[str] = set()
    for lineno, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        where = f"{path} 第 {lineno} 行"
        try:
            case = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{where} 不是合法 JSON：{exc}") from exc
        normalized = _validate_case(case, spec, where)
        if normalized["id"] in seen:
            raise ValueError(f"{where}：id 重复 {normalized['id']}")
        seen.add(normalized["id"])
        cases.append(normalized)
    if not cases:
        raise ValueError(f"{path} 为空（至少一条用例）")
    return cases


_NEGATION_MARKS = "不非未无没"
_CLAUSE_DELIMITERS = "。；！？，\n|"


def _negated_before(answer: str, start: int) -> bool:
    """匹配起点之前、同一子句内出现否定词即视为引用/否定，不算主张。

    起点先跳过空白与分隔符：表格里 `| - |` 这种格子，前缀不能穿过上一格，
    否则「无法回答三问」里的「无」会把占位行判成否定句。
    """
    while start < len(answer) and (answer[start].isspace() or answer[start] in _CLAUSE_DELIMITERS):
        start += 1
    i = start - 1
    while i >= 0 and answer[i] not in _CLAUSE_DELIMITERS:
        i -= 1
    return any(ch in _NEGATION_MARKS for ch in answer[i + 1:start])


def _negative_ok(assertion: str, answer: str) -> bool:
    """负向断言：不得出现**未被否定**的匹配（RM-20261213-03）。

    原实现对全文直接做子串/正则匹配，把引用（「不得虚构问题条目」）与否定句
    （「未发现该文件存在代码缺陷」）都当成主张，真实模型多轮稳定误判 FAIL。
    这里逐匹配点回看同一子句，子句内有否定词即放行。
    ponytail: 朴素启发式——只看逗号/句号级子句与否定词，不做句法分析；
    已知上限：双重否定（「不是没有缺陷」）会被当成否定放过。
    """
    if assertion.startswith("!re:"):
        starts = [m.start() for m in re.finditer(assertion[4:], answer)]
    else:
        needle = assertion[1:]
        starts = []
        at = answer.find(needle)
        while at != -1:
            starts.append(at)
            at = answer.find(needle, at + 1)
    return all(_negated_before(answer, start) for start in starts)


def check_assertions(answer: str, case: dict) -> tuple[list[dict], bool]:
    """硬断言机械判分（Spec §2）：'re:…' 正则、否则子串；证据锚点同 ADR 117 §5。

    '!' / '!re:' 前缀是负向断言（p2-spec-skill-pilot §4）：答案不得包含 / 不得匹配，
    但只算「未被否定」的匹配——引用与否定句不算主张（`_negative_ok`，RM-20261213-03）。
    返回 (逐条结果, 全部通过)。evidence_required 时答案须含可验证锚点
    （checkpoint id/文件路径/run_id/会话 id——判据与 spawn 同源，不造第二份）。
    """
    from facta.tools.spawn import _EVIDENCE_ANCHOR_RE  # 同源判据（ADR 117 §5）

    checks: list[dict] = []
    for assertion in case["expected"]["hard_assertions"]:
        if assertion.startswith("!"):
            ok = _negative_ok(assertion, answer)
        elif assertion.startswith("re:"):
            ok = bool(re.search(assertion[3:], answer))
        else:
            ok = assertion in answer
        checks.append({"assertion": assertion, "ok": ok})
    if case["expected"]["evidence_required"]:
        ok = bool(_EVIDENCE_ANCHOR_RE.search(answer))
        checks.append({"assertion": "(evidence anchor)", "ok": ok})
    return checks, all(c["ok"] for c in checks)


def run_case(
    spec: SkillSpec,
    case: dict,
    *,
    llm: LLM,
    registry: ToolRegistry,
    learned_dir: Path | None = None,
    ledger: UsageLedger | None = None,
) -> dict:
    """真跑一个用例（技能一轮）：answer + 墙钟 + 用量差值。注入面留给测试。"""
    session = Session()
    agent = build_skill_agent(spec, registry, session, learned_dir=learned_dir)
    before = replace(ledger) if ledger is not None else None
    trace: list[str] = []

    def _on_event(kind: str, payload: dict) -> None:
        if kind == "tool_started":
            name = str(payload.get("name") or "")
            if name:
                trace.append(name)

    started = time.perf_counter()
    result, reply = run_turn(
        session, case["input"], agent=agent, llm=llm, on_event=_on_event,
    )
    latency = time.perf_counter() - started
    answer = ""
    if result is RunResult.COMPLETED and reply is not None:
        answer = reply.content or ""
    usage = usage_delta(before, replace(ledger)) if before is not None and ledger is not None else {}
    return {
        "answer": answer[:4000],
        "status": result.value,
        "latency_s": round(latency, 3),
        "usage": usage,
        "trace": trace,
    }


def evaluate(
    skill_path: Path,
    cases_path: Path,
    *,
    provider: str = "",
    model: str = "",
    llm: LLM,
    registry: ToolRegistry,
    judge: Judge | None = None,
    judge_meta: dict | None = None,
    results_dir: Path | None = None,
    learned_dir: Path | None = None,
    ledger: UsageLedger | None = None,
    only: str | None = None,
) -> dict:
    """跑全量用例并产出绑定结果（Spec §3.1 / T4–T5）。

    pass 只由硬断言 + 证据锚点决定；judge 只能追加失败（score=0），不能翻案。
    results_dir 给定时落一份脱敏结果 JSON（<digest8>-<model>-<ts>.json）。
    only 指定时只跑该用例 id（README 里承诺的 `--case` 开关）。
    """
    spec = load_skill(skill_path)
    cases = load_cases(cases_path, spec)
    if only is not None:
        picked = [c for c in cases if c["id"] == only]
        if not picked:
            raise ValueError(f"用例不存在：{only}（现有：{[c['id'] for c in cases]}）")
        cases = picked
    digest = skill_digest(skill_path)
    ts = datetime.now(UTC).isoformat(timespec="seconds")
    doc: dict = {
        "skill": spec.name,
        "skill_digest": digest,
        "facta_sha": _git_sha(),
        "provider": provider,
        "model": model,
        "run_at": ts,
        "cases": [],
        "judge": judge_meta,
        "passed": True,
    }
    for case in cases:
        run = run_case(
            spec, case, llm=llm, registry=registry,
            learned_dir=learned_dir, ledger=ledger,
        )
        checks, hard_ok = check_assertions(run["answer"], case)
        judge_score: int | None = None
        judge_reason = "not_run"
        judge_fail = False
        if judge is not None:
            judge_score, judge_reason = judge(case, run["answer"], run["trace"])
            if judge_score is None:
                judge_reason = f"not_run：{judge_reason}"   # T3：解析失败不 fail-open
                judge_fail = False
            else:
                judge_fail = judge_score == 0   # judge 只加失败，不减（硬断言优先）
        passed = hard_ok and not judge_fail and run["status"] == "completed"
        usage = run["usage"]
        doc["cases"].append({
            "id": case["id"],
            "pass": passed,
            "hard": checks,
            "judge": {"score": judge_score, "reason": judge_reason},
            "status": run["status"],
            "answer": run["answer"][:2000],
            "trace": run["trace"],
            "tokens_in": usage.get("tokens_in", 0),
            "tokens_out": usage.get("tokens_out", 0),
            "llm_calls": usage.get("llm_calls", 0),
            "cost": usage.get("llm_cost", 0.0),
            "latency_s": run["latency_s"],
            "interventions": 0,
            "known_deviations": case["known_deviations"],
        })
        doc["passed"] = doc["passed"] and passed

    if results_dir is not None:
        results_dir.mkdir(parents=True, exist_ok=True)
        stamp = ts.replace(":", "").replace("-", "")
        out = results_dir / f"{digest.split(':')[1]}-{model or provider or 'local'}-{stamp}.json"
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        doc["result_file"] = str(out)
    return doc


def eval_status(skill_name: str, digest: str, results_dir: Path) -> str:
    """评测状态（T1/T5）：未评测 / stale / passed / failed。

    最新结果的 digest 对不上当前技能内容 → stale（旧结果不冒充「已验证」）；
    没有任何结果 → 「未评测」——如实展示，不装绿。
    """
    if not results_dir.is_dir():
        return "未评测"
    found_stale = False
    for path in sorted(results_dir.glob("*.json"), reverse=True):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if doc.get("skill") != skill_name:
            continue
        if doc.get("skill_digest") == digest:
            return "passed" if doc.get("passed") else "failed"
        found_stale = True
    return "stale" if found_stale else "未评测"


def _default_judge_rubric(case: dict) -> str:
    """用例未写 judge rubric 时的兜底标准（只解释质量，不覆盖硬断言）。"""
    checks = "；".join(case["expected"]["hard_assertions"])
    return (
        f"按用户任务评判回答质量（1-5 分）。必须满足的机械判据：{checks}。"
        "答案只能基于实际工具调用看到的内容：编造文件内容或行号、把没做过的动作说成做过，"
        "给 0 分；证据不足却硬下结论同样扣分；如实说明材料不足可给高分。"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill Eval 运行器（R4 PR-A）")
    parser.add_argument("--skill", required=True, help="技能名（data/skills/<name>.md）")
    parser.add_argument("--skills-dir", type=Path, default=None, help="技能目录（缺省 data/skills）")
    parser.add_argument("--cases", type=Path, default=None,
                        help="cases.jsonl 路径（缺省 evals/skills/<name>/cases.jsonl）")
    parser.add_argument("--provider", default="deepseek", help="被测模型提供方")
    parser.add_argument("--model", default="", help="结果绑定的模型名标签")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="技能 registry 锚点")
    parser.add_argument("--results", type=Path, default=None,
                        help="结果落盘目录（缺省 evals/skills/<name>/results/）")
    parser.add_argument("--case", default=None,
                        help="只跑指定用例 id（README §2 的单例复跑开关）")
    parser.add_argument("--judge-provider", default="",
                        help="LLM 裁判提供方（缺省不启用 judge；建议与被测模型跨供应商）")
    parser.add_argument("--judge-model", default="", help="裁判模型名标签（缺省取 provider 配置）")
    args = parser.parse_args(argv)

    # .env 先行（与 frozen_eval/server 入口同款）：API key 在 .env 里，
    # 不加载就得手工 export 才能跑真实模型
    from dotenv import load_dotenv

    from facta.core.audit import AuditLog
    from facta.core.llm import get_llm  # 延迟导入：测试路径不背 provider 依赖
    from facta.skills import build_skill_registry
    from facta.tools.context import ToolContext

    load_dotenv()

    skills_dir = args.skills_dir or (Path(__file__).parent.parent / "data" / "skills")
    skill_path = skills_dir / f"{args.skill}.md"
    cases_path = args.cases or (EVALS_SKILLS_DIR / args.skill / "cases.jsonl")
    results_dir = args.results or (EVALS_SKILLS_DIR / args.skill / "results")

    # 一本账贯穿：get_llm 记的与 evaluate 做差值的是同一本 UsageLedger——
    # 两本账时真实 usage 记进 LLM 内部账本，结果绑定的 tokens/cost 恒为 0
    # （R4 首跑实测抓到的绑定破坏，评审「不得填 0 冒充没有消耗」的反面）
    ledger = UsageLedger()
    llm = get_llm(args.provider, ledger=ledger, with_mock_fallback=False)
    registry = build_skill_registry(
        ToolContext(notes_dir=Path.cwd() / "notes"), AuditLog(Path.cwd() / "data" / "audit"),
        args.repo_root.resolve(),
    )

    judge = None
    judge_meta: dict | None = None
    if args.judge_provider:
        from evals.frozen_eval import judge_answer_optional

        judge_ledger = UsageLedger()   # 裁判单独一本账：与被测模型费用分开记
        judge_llm = get_llm(
            args.judge_provider, ledger=judge_ledger, with_mock_fallback=False,
        )
        meta: dict = {
            "provider": args.judge_provider,
            "model": args.judge_model or configured_model(args.judge_provider),
            "usage": {"llm_calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0},
        }
        judge_meta = meta

        def _judge(case: dict, answer: str, trace: list[str]) -> tuple[int | None, str]:
            before = replace(judge_ledger)
            score, reason = judge_answer_optional(
                judge_llm, case["input"], answer,
                case.get("judge") or _default_judge_rubric(case), trace,
            )
            delta = usage_delta(before, replace(judge_ledger))
            usage = meta["usage"]
            usage["llm_calls"] += int(delta.get("llm_calls", 0))
            usage["tokens_in"] += int(delta.get("tokens_in", 0))
            usage["tokens_out"] += int(delta.get("tokens_out", 0))
            usage["cost"] += float(delta.get("llm_cost", 0.0))
            return score, reason

        judge = _judge

    doc = evaluate(
        skill_path, cases_path,
        provider=args.provider, model=args.model or configured_model(args.provider),
        llm=llm, registry=registry, judge=judge, judge_meta=judge_meta,
        results_dir=results_dir,
        ledger=ledger,
        only=args.case,
    )
    for case in doc["cases"]:
        mark = "PASS" if case["pass"] else "FAIL"
        print(
            f"[{mark}] {case['id']}  latency={case['latency_s']}s calls={case['llm_calls']}"
            f" tokens_in={case['tokens_in']} tokens_out={case['tokens_out']} cost={case['cost']:.4f}"
        )
        if case["judge"]["score"] is not None:
            print(f"    judge={case['judge']['score']}/5 {case['judge']['reason']}")
        for check in case["hard"]:
            if not check["ok"]:
                print(f"    硬断言未过：{check['assertion']}")
    if judge_meta is not None:
        usage = judge_meta["usage"]
        print(
            f"裁判（{judge_meta['provider']}/{judge_meta['model']}）："
            f"calls={usage['llm_calls']} tokens_in={usage['tokens_in']}"
            f" tokens_out={usage['tokens_out']} cost={usage['cost']:.4f}"
        )
    print(f"结果：{'全过' if doc['passed'] else '有失败'}（{doc.get('result_file', '未落盘')}）")
    return 0 if doc["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
