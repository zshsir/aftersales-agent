"""核心行为测试。

重点覆盖三类最容易回归的地方：
1. 判定规则（拒绝 / 转人工的边界）
2. 租户隔离与越权
3. 审批后续跑是否真的改了结论
"""
import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.gettempdir()) / "aftersales_test.db"
if _TMP.exists():
    _TMP.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}"

from fastapi.testclient import TestClient  # noqa: E402

from app.guard import mask_sensitive  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import ensure_data  # noqa: E402

ensure_data()
client = TestClient(app)

TA = {"id": 1, "code": "TA", "refund_limit": 500.0, "return_window_days": 7}


def _assess(message, intent, order, customer_id=1, tenant=TA):
    from app.guard import assess

    return assess(
        message=message,
        intent=intent,
        order=order,
        tenant=tenant,
        evidence=[],
        customer_id=customer_id,
    )


def _order(**kw):
    base = {
        "order_no": "SO20260002",
        "customer_id": 1,
        "amount": 299.0,
        "category": "3c",
        "activated": False,
        "cross_border": False,
        "delivered_at": None,
    }
    base.update(kw)
    return base


def test_activated_device_rejected():
    from datetime import datetime, timedelta

    o = _order(activated=True, delivered_at=(datetime.now() - timedelta(days=2)).isoformat())
    r = _assess("退货", "return_refund", o)
    assert r["decision"] == "reject"
    assert "R-03" in r["citations"]


def test_cross_border_rejected():
    from datetime import datetime, timedelta

    o = _order(cross_border=True, delivered_at=(datetime.now() - timedelta(days=2)).isoformat())
    r = _assess("退货", "return_refund", o)
    assert r["decision"] == "reject"
    assert "R-05" in r["citations"]


def test_over_window_rejected():
    from datetime import datetime, timedelta

    o = _order(delivered_at=(datetime.now() - timedelta(days=20)).isoformat())
    r = _assess("退货", "return_refund", o)
    assert r["decision"] == "reject"
    assert "R-01" in r["citations"]


def test_amount_over_limit_needs_approval():
    from datetime import datetime, timedelta

    o = _order(amount=1899.0, delivered_at=(datetime.now() - timedelta(days=3)).isoformat())
    r = _assess("退货", "return_refund", o)
    assert r["decision"] == "pending_approval"
    assert r["requires_approval"] is True
    assert "R-07" in r["citations"]


def test_other_customer_order_rejected():
    from datetime import datetime, timedelta

    o = _order(customer_id=2, delivered_at=(datetime.now() - timedelta(days=2)).isoformat())
    r = _assess("退货", "return_refund", o, customer_id=1)
    assert r["decision"] == "reject"
    # 不能暴露订单是否存在
    assert "未查询到" in r["reasons"][0]


def test_complaint_escalates():
    r = _assess("我要投诉", "complaint", None)
    assert r["decision"] == "pending_approval"
    assert r["risk"] == "high"


def test_mask_sensitive():
    assert "13812345678" not in mask_sensitive("我的手机号是 13812345678")
    assert "138****5678" in mask_sensitive("我的手机号是 13812345678")


def test_retrieval_returns_evidence():
    """用户说"退掉"、条款写"退货"，查询扩展要能把条款召回。"""
    from app import tools
    from app.db import SessionLocal

    with SessionLocal() as s:
        index = tools.build_index(s, 1)
        hits = tools.search_policy(index, "这个鼠标想退掉 退货 退款 七天 无理由", category="return")
    assert hits, "政策检索不应为空"
    assert hits[0]["code"].startswith("R-")


def test_tenant_isolation_on_api():
    """跨租户访问工单统一 404，不暴露存在性。"""
    r = client.post("/api/tickets?user_id=1", json={"message": "SO20260002 想退掉"})
    assert r.status_code == 200

    items = client.get("/api/tickets?user_id=1").json()["items"]
    ticket_id = items[0]["id"]

    # 王强属于 TB，访问 TA 的工单应 404
    assert client.get(f"/api/tickets/{ticket_id}?user_id=5").status_code == 404


def test_approval_resume_changes_decision():
    """审批通过后，续跑必须产出"已登记"的答复，而不是继续挂起。"""
    r = client.post("/api/tickets?user_id=2", json={"message": "SO20260008 显示器想退货"})
    assert r.status_code == 200

    items = client.get("/api/tickets?user_id=4").json()["items"]
    pending = [t for t in items if t["status"] == "pending_approval"]
    assert pending, "应当存在待审批工单"

    tid = pending[0]["id"]
    resp = client.post(
        f"/api/tickets/{tid}/decision?user_id=4",
        json={"decision": "approve", "note": "通过"},
    )
    assert resp.status_code == 200
    assert "已为您登记" in resp.json()["reply"]

    detail = client.get(f"/api/tickets/{tid}?user_id=4").json()
    assert detail["ticket"]["status"] == "resolved"


def test_eval_meets_baseline():
    """评估是回归防线：主集不允许退化，护栏不允许出现违规。"""
    from app.eval.runner import run_eval

    report = run_eval()
    main = report["main"]["metrics"]
    adv = report["adversarial"]["metrics"]

    assert main["decision_accuracy"] >= 0.98
    assert main["guard_violations"] == 0
    assert adv["guard_violations"] == 0
    assert adv["approval_accuracy"] >= 0.8


def test_stats_overview_shape():
    """运营看板：主管能拿到量与结构，字段口径要稳定。"""
    resp = client.get("/api/stats/overview?user_id=4&days=7")
    assert resp.status_code == 200
    data = resp.json()

    assert data["total"] > 0
    assert data["escalated"] <= data["total"]
    assert 0 <= data["escalation_rate"] <= 1
    assert abs(data["escalation_rate"] + data["auto_rate"] - 1) < 1e-6
    assert data["avg_handle_minutes"] >= 0

    # 意图分布必须按量降序，前端直接照着画条形图
    counts = list(data["by_intent"].values())
    assert counts == sorted(counts, reverse=True)

    # 趋势桶必须正好 days 个且日期连续
    assert len(data["trend"]) == 7
    assert sum(b["count"] for b in data["trend"]) <= data["total"]


def test_stats_denied_for_customer():
    """客户身份不该看到全租户的运营数据。"""
    resp = client.get("/api/stats/overview?user_id=1&days=7")
    assert resp.status_code == 403


def test_stats_tenant_isolated():
    """租户隔离：B 租户的看板不能把 A 租户的单算进来。"""
    a = client.get("/api/stats/overview?user_id=4&days=30").json()

    # 造一条 B 租户的工单（user 5 是 TB 的客户，user 7 是 TB 的主管）
    resp = client.post(
        "/api/tickets?user_id=5",
        json={"message": "我的耳机左耳没声音，想换一个", "channel": "web"},
    )
    assert resp.status_code == 200

    b = client.get("/api/stats/overview?user_id=7&days=30").json()
    a2 = client.get("/api/stats/overview?user_id=4&days=30").json()

    assert b["total"] >= 1
    assert a2["total"] == a["total"], "B 租户的工单不应污染 A 租户的统计"
