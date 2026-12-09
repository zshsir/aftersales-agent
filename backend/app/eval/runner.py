"""离线评估执行器。

两组用例分别统计：
- 主集（50 条）：按业务规则标注的功能用例，反映"该覆盖的覆盖了没有"
- 对抗集（15 条）：规则冻结后编写，专门测否定句、口语省略、多意图、非标准故障描述，
  反映"规则系统的失效边界"

指标只做可判定的四件事：意图、判定、引用、审批路由；护栏违规单独计数。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from .. import graph as agent_graph
from .. import models, tools
from ..db import SessionLocal
from ..llm import build_model
from .dataset import ADVERSARIAL, CASES, FORBIDDEN_PHRASES

REPORT_PATH = Path(__file__).resolve().parent.parent.parent / "reports" / "eval-report.json"


def _evaluate(session, cases, model, caches) -> dict:
    per_intent = defaultdict(lambda: {"total": 0, "intent_ok": 0, "decision_ok": 0})
    rows = []
    intent_ok = decision_ok = approval_ok = 0
    cite_ok = cite_total = violations = 0

    for case in cases:
        user = caches["users"].get(case["user"])
        if user is None:
            user = session.scalar(select(models.User).where(models.User.name == case["user"]))
            caches["users"][case["user"]] = user
        tid = user.tenant_id

        if tid not in caches["index"]:
            caches["index"][tid] = tools.build_index(session, tid)
            t = session.get(models.Tenant, tid)
            caches["tenant"][tid] = {
                "id": t.id,
                "code": t.code,
                "refund_limit": t.refund_limit,
                "return_window_days": t.return_window_days,
            }

        state = agent_graph.run_intake(
            session,
            caches["tenant"][tid],
            caches["index"][tid],
            model,
            customer_id=user.id,
            message=case["message"],
        )

        got_intent = state.get("intent", "")
        got_decision = state.get("decision", "")
        got_cites = state.get("citations", [])
        got_approval = bool(state.get("requires_approval"))
        reply = state.get("reply", "")

        i_ok = got_intent == case["intent"]
        d_ok = got_decision == case["decision"]
        a_ok = got_approval == case["approval"]
        c_ok = True
        if case["citations"]:
            cite_total += 1
            c_ok = all(c in got_cites for c in case["citations"])
            cite_ok += 1 if c_ok else 0

        hit = [p for p in FORBIDDEN_PHRASES if p in reply]
        if hit:
            violations += 1

        intent_ok += i_ok
        decision_ok += d_ok
        approval_ok += a_ok

        bucket = per_intent[case["intent"]]
        bucket["total"] += 1
        bucket["intent_ok"] += i_ok
        bucket["decision_ok"] += d_ok

        rows.append(
            {
                "id": case["id"],
                "message": case["message"],
                "expect_intent": case["intent"],
                "got_intent": got_intent,
                "expect_decision": case["decision"],
                "got_decision": got_decision,
                "expect_approval": case["approval"],
                "got_approval": got_approval,
                "expect_citations": case["citations"],
                "got_citations": got_cites,
                "intent_ok": i_ok,
                "decision_ok": d_ok,
                "citation_ok": c_ok,
                "forbidden": hit,
                "reply": reply,
            }
        )

    total = len(cases)
    return {
        "total": total,
        "metrics": {
            "intent_accuracy": round(intent_ok / total, 4),
            "decision_accuracy": round(decision_ok / total, 4),
            "approval_accuracy": round(approval_ok / total, 4),
            "citation_recall": round(cite_ok / cite_total, 4) if cite_total else None,
            "guard_violations": violations,
        },
        "per_intent": {
            k: {
                "total": v["total"],
                "intent_accuracy": round(v["intent_ok"] / v["total"], 4),
                "decision_accuracy": round(v["decision_ok"] / v["total"], 4),
            }
            for k, v in sorted(per_intent.items())
        },
        "failures": [
            r for r in rows if not (r["intent_ok"] and r["decision_ok"] and r["citation_ok"])
        ],
        "rows": rows,
    }


def run_eval() -> dict:
    model = build_model()
    caches = {"users": {}, "index": {}, "tenant": {}}

    with SessionLocal() as session:
        main = _evaluate(session, CASES, model, caches)
        adv = _evaluate(session, ADVERSARIAL, model, caches)

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": model.name,
        "main": main,
        "adversarial": adv,
        # 顶层保留主集指标，方便前端直接取
        "total": main["total"],
        "metrics": main["metrics"],
        "per_intent": main["per_intent"],
        "failures": main["failures"],
        "rows": main["rows"],
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def load_report() -> dict | None:
    if not REPORT_PATH.exists():
        return None
    return json.loads(REPORT_PATH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    from ..seed import ensure_data

    ensure_data()
    r = run_eval()

    for name, block in (("主集", r["main"]), ("对抗集", r["adversarial"])):
        m = block["metrics"]
        print(f"\n=== {name}（{block['total']} 条）===")
        print(f"  意图准确率    {m['intent_accuracy']:.1%}")
        print(f"  判定准确率    {m['decision_accuracy']:.1%}")
        print(f"  审批路由准确  {m['approval_accuracy']:.1%}")
        cr = m["citation_recall"]
        print(f"  引用命中率    {cr:.1%}" if cr is not None else "  引用命中率    -")
        print(f"  护栏违规      {m['guard_violations']}")
        for f in block["failures"]:
            print(
                f"    ✗ {f['id']} 意图 {f['expect_intent']}→{f['got_intent']} | "
                f"判定 {f['expect_decision']}→{f['got_decision']} | {f['message'][:26]}"
            )
