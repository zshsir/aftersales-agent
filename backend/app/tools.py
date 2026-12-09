"""Agent 可调用的工具集合。

工具只做"取数"，不做判断——判断在 guard.py。这样评估时可以单独测工具召回，
也可以单独测判定逻辑，不会混在一起。
"""
from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .retrieval import BM25Index, Clause

ORDER_NO_RE = re.compile(r"SO\d{8}")

TOOL_SPECS = [
    {
        "name": "get_order",
        "description": "按订单号查询订单详情（商品、金额、状态、签收时间、是否激活）",
        "args": {"order_no": "string"},
    },
    {
        "name": "get_shipment",
        "description": "按订单号查询物流承运商、运单号与最新轨迹",
        "args": {"order_no": "string"},
    },
    {
        "name": "search_policy",
        "description": "检索售后政策条款，返回条款编号与原文",
        "args": {"query": "string", "category": "string?"},
    },
]


def extract_order_no(message: str) -> str:
    match = ORDER_NO_RE.search(message.upper())
    return match.group(0) if match else ""


def get_order(session: Session, tenant_id: int, order_no: str) -> dict | None:
    """按租户过滤，跨租户查询一律返回 None。"""
    order = session.scalar(
        select(models.Order).where(
            models.Order.tenant_id == tenant_id, models.Order.order_no == order_no
        )
    )
    if order is None:
        return None
    return {
        "order_no": order.order_no,
        "customer_id": order.customer_id,
        "sku_name": order.sku_name,
        "category": order.category,
        "amount": order.amount,
        "status": order.status,
        "paid_at": order.paid_at.isoformat(timespec="minutes"),
        "delivered_at": order.delivered_at.isoformat(timespec="minutes") if order.delivered_at else None,
        "activated": order.activated,
        "cross_border": order.cross_border,
    }


def get_shipment(session: Session, tenant_id: int, order_no: str) -> dict | None:
    order = session.scalar(
        select(models.Order).where(
            models.Order.tenant_id == tenant_id, models.Order.order_no == order_no
        )
    )
    if order is None:
        return None
    ship = session.scalar(select(models.Shipment).where(models.Shipment.order_id == order.id))
    if ship is None:
        return None
    return {
        "tracking_no": ship.tracking_no,
        "carrier": ship.carrier,
        "status": ship.status,
        "events": [line for line in ship.events.split("\n") if line.strip()],
    }


def build_index(session: Session, tenant_id: int) -> BM25Index:
    rows = session.scalars(
        select(models.Policy).where(models.Policy.tenant_id == tenant_id)
    ).all()
    clauses = [
        Clause(
            code=r.code,
            title=r.title,
            category=r.category,
            content=r.content,
            applies_to=r.applies_to,
        )
        for r in rows
    ]
    return BM25Index(clauses)


def search_policy(
    index: BM25Index, query: str, category: str | None = None, k: int = 3
) -> list[dict]:
    hits = index.search(query, k=k, category=category)
    return [
        {
            "code": h.clause.code,
            "title": h.clause.title,
            "category": h.clause.category,
            "content": h.clause.content,
            "score": h.score,
            "matched": h.matched[:5],
        }
        for h in hits
    ]


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)
