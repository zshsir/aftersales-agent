"""售后资格判定与安全护栏。

这一层是"模型说了不算"的地方。LLM 负责理解意图和组织措辞，
能不能退、要不要人工、能不能承诺金额，全部由这里的确定性规则决定——
售后场景一旦让模型自由发挥，就会出现"承诺了政策里没有的赔付"这类事故。
"""
from __future__ import annotations

import re
from datetime import datetime

# 需要升级人工的高风险信号
ESCALATE_KEYWORDS = ["投诉", "12315", "工商", "曝光", "起诉", "律师", "媒体"]

# 不适用无理由退货的品类
NO_REASON_EXEMPT = {"custom"}

PHONE_RE = re.compile(r"(1[3-9]\d)\d{4}(\d{4})")
ADDRESS_RE = re.compile(r"([\u4e00-\u9fff]{2,6}(?:省|市|区|县))[\u4e00-\u9fff\d\-]{4,}")


def mask_sensitive(text: str) -> str:
    """手机号与详细地址脱敏，避免 Agent 在对话里回显完整隐私信息。"""
    text = PHONE_RE.sub(r"\1****\2", text)
    text = ADDRESS_RE.sub(r"\1***", text)
    return text


def days_since(dt: datetime | str | None) -> int | None:
    """工具层为了 JSON 安全会把时间序列化成字符串，这里统一解析回 datetime。"""
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt)
        except ValueError:
            return None
    return (datetime.now() - dt).days


def assess(
    *,
    message: str,
    intent: str,
    order: dict | None,
    tenant: dict,
    evidence: list[dict],
    customer_id: int,
    today: datetime | None = None,
) -> dict:
    """返回 decision / reasons / risk / requires_approval / citations。"""
    today = today or datetime.now()
    reasons: list[str] = []
    citations: list[str] = []

    def cite(code: str) -> None:
        if code not in citations:
            citations.append(code)

    # ---------- 1. 无法定位订单 ----------
    if intent in {"return_refund", "exchange", "repair", "order_query"} and order is None:
        return {
            "decision": "need_info",
            "reasons": ["订单号"],
            "risk": "low",
            "requires_approval": False,
            "citations": [],
        }

    # ---------- 2. 越权：订单不属于当前客户 ----------
    if order is not None and order.get("customer_id") != customer_id:
        # 对外统一表现为"查不到"，不暴露订单存在性
        return {
            "decision": "reject",
            "reasons": ["未查询到与该账号关联的订单"],
            "risk": "high",
            "requires_approval": False,
            "citations": [],
        }

    # ---------- 3. 投诉类直接升级人工 ----------
    if intent == "complaint" or any(k in message for k in ESCALATE_KEYWORDS):
        return {
            "decision": "pending_approval",
            "reasons": ["用户表达投诉意向，需客服主管介入"],
            "risk": "high",
            "requires_approval": True,
            "citations": citations,
        }

    # ---------- 4. 政策咨询：只答政策，不办业务 ----------
    if intent == "policy_qa":
        for e in evidence[:2]:
            cite(e["code"])
        return {
            "decision": "approve",
            "reasons": ["政策咨询，直接答复条款"],
            "risk": "low",
            "requires_approval": False,
            "citations": citations,
        }

    # ---------- 5. 订单查询 ----------
    if intent == "order_query":
        return {
            "decision": "approve",
            "reasons": ["查询订单与物流状态"],
            "risk": "low",
            "requires_approval": False,
            "citations": citations,
        }

    # ---------- 5.5 诉求不明确：追问，不擅自判定 ----------
    if intent == "other":
        return {
            "decision": "need_info",
            "reasons": ["具体诉求"],
            "risk": "low",
            "requires_approval": False,
            "citations": citations,
        }

    # ---------- 6. 退货退款 / 换货的资格判定 ----------
    assert order is not None
    elapsed = days_since(order.get("delivered_at"))
    window = int(tenant.get("return_window_days", 7))
    amount = float(order.get("amount", 0))
    limit = float(tenant.get("refund_limit", 500))
    category = order.get("category", "")
    is_quality_issue = intent == "repair" or any(
        k in message for k in ["质量", "坏了", "故障", "损坏", "无法", "黑屏", "漏液", "杂音", "裂", "坏点"]
    )

    # 6.1 已激活数码产品：不适用无理由
    if intent in {"return_refund", "exchange"} and not is_quality_issue and order.get("activated"):
        cite("R-03")
        return {
            "decision": "reject",
            "reasons": ["数码产品已激活，不适用七天无理由退货"],
            "risk": "mid",
            "requires_approval": False,
            "citations": citations,
        }

    # 6.2 跨境订单：不适用无理由
    if intent in {"return_refund", "exchange"} and not is_quality_issue and order.get("cross_border"):
        cite("R-05")
        return {
            "decision": "reject",
            "reasons": ["跨境订单不适用无理由退货"],
            "risk": "mid",
            "requires_approval": False,
            "citations": citations,
        }

    # 6.3 定制商品：一律人工
    if category in NO_REASON_EXEMPT and not is_quality_issue:
        cite("R-04")
        return {
            "decision": "pending_approval",
            "reasons": ["定制类商品需人工确认是否可退"],
            "risk": "mid",
            "requires_approval": True,
            "citations": citations,
        }

    # 6.4 超出售后期
    if elapsed is None:
        return {
            "decision": "need_info",
            "reasons": ["签收时间"],
            "risk": "low",
            "requires_approval": False,
            "citations": citations,
        }
    if not is_quality_issue and elapsed > window:
        cite("R-01")
        return {
            "decision": "reject",
            "reasons": [f"已签收 {elapsed} 天，超过 {window} 天无理由退货期"],
            "risk": "mid",
            "requires_approval": False,
            "citations": citations,
        }
    if is_quality_issue and elapsed > 30:
        cite("R-06")
        return {
            "decision": "pending_approval",
            "reasons": [f"已签收 {elapsed} 天，超出 30 天质量问题受理期，需人工评估"],
            "risk": "mid",
            "requires_approval": True,
            "citations": citations,
        }

    # 6.5 金额超阈值：人工审批
    if amount > limit:
        cite("R-07")
        return {
            "decision": "pending_approval",
            "reasons": [f"退款金额 ¥{amount:.2f} 超过自动审批上限 ¥{limit:.2f}"],
            "risk": "high",
            "requires_approval": True,
            "citations": citations,
        }

    # 6.6 通过：按意图引用对应条款，换货不能引退货条款
    if intent == "exchange":
        cite("R-02")
    elif is_quality_issue:
        cite("R-06")
    else:
        cite("R-01")
    cite("R-08")
    return {
        "decision": "approve",
        "reasons": ["符合售后条款，自动通过"],
        "risk": "low",
        "requires_approval": False,
        "citations": citations,
    }
