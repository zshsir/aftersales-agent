"""HTTP 接口层。

鉴权说明：演示环境用 `user_id` 查询参数模拟登录态，生产应替换为真实会话。
但**租户隔离是真的**——所有查询都带 tenant_id，跨租户访问返回 404。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import graph as agent_graph
from . import models, tools
from .db import get_session
from .guard import mask_sensitive
from .llm import build_model

router = APIRouter(prefix="/api")
MODEL = build_model()


# ---------------------------------------------------------------- 基础信息
@router.get("/health")
def health() -> dict:
    return {"ok": True, "model": MODEL.name, "ts": datetime.now().isoformat(timespec="seconds")}


@router.get("/bootstrap")
def bootstrap(session: Session = Depends(get_session)) -> dict:
    tenants = session.scalars(select(models.Tenant)).all()
    users = session.scalars(select(models.User)).all()
    return {
        "model": MODEL.name,
        "tenants": [{"id": t.id, "code": t.code, "name": t.name} for t in tenants],
        "users": [
            {"id": u.id, "name": u.name, "role": u.role, "tenant_id": u.tenant_id}
            for u in users
        ],
    }


def _tenant(session: Session, tenant_id: int) -> dict:
    t = session.get(models.Tenant, tenant_id)
    if t is None:
        raise HTTPException(404, "tenant not found")
    return {
        "id": t.id,
        "code": t.code,
        "name": t.name,
        "refund_limit": t.refund_limit,
        "return_window_days": t.return_window_days,
    }


def _user(session: Session, user_id: int) -> models.User:
    u = session.get(models.User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    return u


# ---------------------------------------------------------------- 工单
def _ticket_dict(t: models.Ticket) -> dict:
    return {
        "id": t.id,
        "ticket_no": t.ticket_no,
        "order_no": t.order_no,
        "intent": t.intent,
        "status": t.status,
        "decision": t.decision,
        "risk": t.risk,
        "requires_approval": t.requires_approval,
        "created_at": t.created_at.isoformat(timespec="minutes"),
        "updated_at": t.updated_at.isoformat(timespec="minutes"),
    }


@router.get("/tickets")
def list_tickets(
    user_id: int = Query(...),
    status: str | None = Query(None),
    session: Session = Depends(get_session),
) -> dict:
    user = _user(session, user_id)
    stmt = select(models.Ticket).where(models.Ticket.tenant_id == user.tenant_id)
    if user.role == "customer":
        stmt = stmt.where(models.Ticket.customer_id == user.id)
    if status:
        stmt = stmt.where(models.Ticket.status == status)
    tickets = session.scalars(stmt.order_by(models.Ticket.updated_at.desc()).limit(50)).all()
    return {"items": [_ticket_dict(t) for t in tickets]}


@router.get("/tickets/{ticket_id}")
def get_ticket(
    ticket_id: int, user_id: int = Query(...), session: Session = Depends(get_session)
) -> dict:
    user = _user(session, user_id)
    ticket = session.get(models.Ticket, ticket_id)
    if ticket is None or ticket.tenant_id != user.tenant_id:
        raise HTTPException(404, "ticket not found")
    if user.role == "customer" and ticket.customer_id != user.id:
        raise HTTPException(404, "ticket not found")

    messages = session.scalars(
        select(models.Message)
        .where(models.Message.ticket_id == ticket.id)
        .order_by(models.Message.id)
    ).all()
    approval = session.scalar(
        select(models.Approval)
        .where(models.Approval.ticket_id == ticket.id)
        .order_by(models.Approval.id.desc())
    )
    run = session.scalar(
        select(models.Run).where(models.Run.ticket_id == ticket.id).order_by(models.Run.id.desc())
    )
    state = json.loads(run.state_json) if run else {}

    order = None
    if ticket.order_no:
        order = tools.get_order(session, user.tenant_id, ticket.order_no)
        if order:
            order.pop("customer_id", None)

    return {
        "ticket": _ticket_dict(ticket),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "citations": json.loads(m.citations or "[]"),
                "created_at": m.created_at.isoformat(timespec="minutes"),
            }
            for m in messages
        ],
        "order": order,
        "shipment": state.get("shipment"),
        "evidence": state.get("evidence", []),
        "reasons": state.get("reasons", []),
        "citations": state.get("citations", []),
        "approval": (
            {
                "id": approval.id,
                "reason": approval.reason,
                "decision": approval.decision,
                "note": approval.note,
                "created_at": approval.created_at.isoformat(timespec="minutes"),
            }
            if approval
            else None
        ),
    }


def _run_agent(session: Session, ticket: models.Ticket, customer: models.User, message: str):
    tenant = _tenant(session, ticket.tenant_id)
    index = tools.build_index(session, ticket.tenant_id)
    state = agent_graph.run_intake(
        session,
        tenant,
        index,
        MODEL,
        customer_id=customer.id,
        message=message,
        order_hint=ticket.order_no or "",
    )
    return state


def _persist(session: Session, ticket: models.Ticket, state: dict, customer_msg: str) -> None:
    now = datetime.now()
    session.add(
        models.Message(
            ticket_id=ticket.id, role="customer", content=customer_msg, citations="[]", created_at=now
        )
    )
    session.add(
        models.Message(
            ticket_id=ticket.id,
            role="agent",
            content=state.get("reply", ""),
            citations=json.dumps(state.get("citations", []), ensure_ascii=False),
            created_at=now,
        )
    )

    ticket.intent = state.get("intent", "")
    ticket.decision = state.get("decision", "")
    ticket.risk = state.get("risk", "low")
    ticket.requires_approval = bool(state.get("requires_approval"))
    ticket.order_no = state.get("order_no", "") or ticket.order_no
    ticket.updated_at = now
    if state.get("requires_approval"):
        ticket.status = "pending_approval"
        session.add(
            models.Approval(
                ticket_id=ticket.id,
                reason="；".join(state.get("reasons", [])),
                decision="pending",
                created_at=now,
            )
        )
    else:
        ticket.status = "resolved"

    session.add(
        models.Run(
            ticket_id=ticket.id,
            stage="awaiting_approval" if state.get("requires_approval") else "responded",
            state_json=json.dumps(state, ensure_ascii=False),
            created_at=now,
        )
    )
    session.commit()


def _chunks(text: str, size: int = 3):
    """把整段答复切成小片下发，模拟流式观感。接真实模型后由模型自己的 stream 取代。"""
    for i in range(0, len(text), size):
        yield text[i : i + size]


def _stream_reply(session: Session, ticket: models.Ticket, customer: models.User, message: str):
    """跑一遍 Agent、落库，再把答复按 SSE 分片下发。

    首条消息与后续追问共用这一条链路，前端不需要区分两种协议。
    演示用的规则模型不支持逐 token 生成，所以是"整段生成 + 分片下发"；
    接真实模型时把 _chunks(reply) 换成模型的 stream 迭代器即可，协议不变。
    """
    state = _run_agent(session, ticket, customer, message)
    _persist(session, ticket, state, message)
    reply = state.get("reply", "")

    async def event_stream():
        meta = {
            "meta": {
                "ticket_id": ticket.id,
                "intent": state.get("intent"),
                "decision": state.get("decision"),
                "requires_approval": state.get("requires_approval"),
                "citations": state.get("citations", []),
                "evidence": state.get("evidence", []),
                "reasons": state.get("reasons", []),
            }
        }
        yield f"data: {json.dumps(meta, ensure_ascii=False)}\n\n"
        for piece in _chunks(reply):
            yield f"data: {json.dumps({'delta': piece}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.018)
        yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/tickets")
def create_ticket(
    user_id: int = Query(...),
    body: dict = None,
    session: Session = Depends(get_session),
) -> dict:
    body = body or {}
    message = (body.get("message") or "").strip()
    if not message:
        raise HTTPException(400, "message required")

    customer = _user(session, user_id)
    if customer.role != "customer":
        raise HTTPException(403, "只有客户可以发起工单")

    now = datetime.now()
    seq = session.scalar(select(models.Ticket.id).order_by(models.Ticket.id.desc())) or 0
    ticket = models.Ticket(
        tenant_id=customer.tenant_id,
        ticket_no=f"TK{now:%y%m%d}{(seq + 1):04d}",
        customer_id=customer.id,
        created_at=now,
        updated_at=now,
    )
    session.add(ticket)
    session.commit()

    return _stream_reply(session, ticket, customer, message)


@router.post("/tickets/{ticket_id}/message")
async def send_message(
    ticket_id: int,
    user_id: int = Query(...),
    body: dict = None,
    session: Session = Depends(get_session),
):
    """客户追加消息，Agent 处理后以 SSE 流式返回答复。

    说明：演示用的规则模型不支持逐 token 生成，所以这里是"整段生成 + 分片下发"；
    接真实模型时把 `_chunks(reply)` 换成模型的 stream 迭代器即可，协议不变。
    """
    body = body or {}
    message = (body.get("message") or "").strip()
    if not message:
        raise HTTPException(400, "message required")

    customer = _user(session, user_id)
    ticket = session.get(models.Ticket, ticket_id)
    if ticket is None or ticket.tenant_id != customer.tenant_id:
        raise HTTPException(404, "ticket not found")

    return _stream_reply(session, ticket, customer, message)


@router.post("/tickets/{ticket_id}/decision")
def decide(
    ticket_id: int,
    user_id: int = Query(...),
    body: dict = None,
    session: Session = Depends(get_session),
) -> dict:
    body = body or {}
    decision = body.get("decision", "")
    note = (body.get("note") or "").strip()
    if decision not in {"approve", "reject"}:
        raise HTTPException(400, "decision must be approve or reject")

    approver = _user(session, user_id)
    if approver.role not in {"approver", "agent"}:
        raise HTTPException(403, "需要审批权限")

    ticket = session.get(models.Ticket, ticket_id)
    if ticket is None or ticket.tenant_id != approver.tenant_id:
        raise HTTPException(404, "ticket not found")
    if ticket.status != "pending_approval":
        raise HTTPException(409, "该工单不在待审批状态")

    run = session.scalar(
        select(models.Run).where(models.Run.ticket_id == ticket.id).order_by(models.Run.id.desc())
    )
    if run is None:
        raise HTTPException(409, "缺少运行态，无法续跑")
    state = json.loads(run.state_json)

    resumed = agent_graph.run_resume(MODEL, state, decision, note)
    reply = resumed.get("reply", "")

    approval = session.scalar(
        select(models.Approval)
        .where(models.Approval.ticket_id == ticket.id)
        .order_by(models.Approval.id.desc())
    )
    now = datetime.now()
    if approval:
        approval.decision = decision
        approval.approver_id = approver.id
        approval.note = note
        approval.decided_at = now

    session.add(
        models.Message(
            ticket_id=ticket.id,
            role="agent",
            content=reply,
            citations=json.dumps(state.get("citations", []), ensure_ascii=False),
            created_at=now,
        )
    )
    ticket.status = "resolved" if decision == "approve" else "rejected"
    ticket.decision = decision
    ticket.updated_at = now
    session.add(
        models.Run(
            ticket_id=ticket.id,
            stage="responded",
            state_json=json.dumps({**state, "decision": decision, "reply": reply}, ensure_ascii=False),
            created_at=now,
        )
    )
    session.commit()
    return {"ticket_id": ticket.id, "reply": mask_sensitive(reply)}


# ---------------------------------------------------------------- 评估
@router.get("/eval/report")
def eval_report() -> dict:
    from .eval.runner import load_report

    report = load_report()
    if report is None:
        raise HTTPException(404, "尚未生成评估报告，请先执行 POST /api/eval/run")
    return report


@router.post("/eval/run")
def eval_run() -> dict:
    from .eval.runner import run_eval

    return run_eval()


@router.get("/tickets/{ticket_id}/trace")
def ticket_trace(
    ticket_id: int, user_id: int = Query(...), session: Session = Depends(get_session)
) -> dict:
    """把一次 Agent 执行拆成可读的节点序列。

    LangGraph 的状态里已经存了每个节点的产出，这里只是按执行顺序重排并加上
    人话摘要。售后场景最常被问的问题是"它为什么这么判"，这个接口就是答案。
    """
    user = _user(session, user_id)
    ticket = session.get(models.Ticket, ticket_id)
    if ticket is None or ticket.tenant_id != user.tenant_id:
        raise HTTPException(404, "ticket not found")
    if user.role == "customer" and ticket.customer_id != user.id:
        raise HTTPException(404, "ticket not found")

    run = session.scalar(
        select(models.Run).where(models.Run.ticket_id == ticket.id).order_by(models.Run.id.desc())
    )
    if run is None:
        raise HTTPException(404, "该工单还没有执行记录")
    st = json.loads(run.state_json)

    intent = st.get("intent", "")
    order = st.get("order")
    evidence = st.get("evidence") or []
    steps = [
        {
            "node": "classify",
            "title": "意图识别",
            "summary": f"判定为「{intent}」，置信度 {st.get('confidence', 0):.0%}"
            + (f"，提取到订单号 {st['order_no']}" if st.get("order_no") else "，未提供订单号"),
            "output": {"intent": intent, "confidence": st.get("confidence"), "order_no": st.get("order_no")},
        },
        {
            "node": "gather",
            "title": "工具取数 + 政策检索",
            "summary": (
                f"订单{'命中' if order else '未命中'}"
                f"，物流{'命中' if st.get('shipment') else '无'}"
                f"，政策召回 {len(evidence)} 条"
            ),
            "output": {
                "order": (order or {}).get("order_no"),
                "sku": (order or {}).get("sku_name"),
                "amount": (order or {}).get("amount"),
                "evidence": [{"code": e["code"], "score": e["score"]} for e in evidence],
            },
        },
        {
            "node": "judge",
            "title": "资格判定",
            "summary": f"结论「{st.get('decision')}」，风险 {st.get('risk')}，"
            + ("转人工审批" if st.get("requires_approval") else "自动放行"),
            "output": {
                "decision": st.get("decision"),
                "reasons": st.get("reasons", []),
                "citations": st.get("citations", []),
                "requires_approval": st.get("requires_approval"),
            },
        },
        {
            "node": "respond",
            "title": "生成答复",
            "summary": f"输出 {len(st.get('reply', ''))} 字，引用条款 "
            + ("、".join(st.get("citations", [])) or "无"),
            "output": {"reply": st.get("reply", "")},
        },
    ]
    return {
        "ticket_id": ticket.id,
        "stage": run.stage,
        "model": MODEL.name,
        "steps": steps,
    }


@router.get("/stats/overview")
def stats_overview(
    user_id: int = Query(...), days: int = Query(7, le=30), session: Session = Depends(get_session)
) -> dict:
    """运营看板：客服主管关心的四个数——量、转人工率、处理时长、积压。

    全部按租户隔离；客户身份无权查看。
    """
    user = _user(session, user_id)
    if user.role == "customer":
        raise HTTPException(403, "客户无权查看运营数据")

    tickets = session.scalars(
        select(models.Ticket).where(models.Ticket.tenant_id == user.tenant_id)
    ).all()
    total = len(tickets)
    if total == 0:
        return {"total": 0, "empty": True}

    now = datetime.now()
    by_status: dict[str, int] = {}
    by_intent: dict[str, int] = {}
    by_risk: dict[str, int] = {}
    for t in tickets:
        by_status[t.status or "open"] = by_status.get(t.status or "open", 0) + 1
        by_intent[t.intent or "other"] = by_intent.get(t.intent or "other", 0) + 1
        by_risk[t.risk or "low"] = by_risk.get(t.risk or "low", 0) + 1

    escalated = sum(1 for t in tickets if t.requires_approval)
    durations = [
        (t.updated_at - t.created_at).total_seconds() / 60
        for t in tickets
        if t.status in {"resolved", "rejected"}
    ]
    pending = [t for t in tickets if t.status == "pending_approval"]
    oldest_pending_h = (
        round(max((now - t.created_at).total_seconds() / 3600 for t in pending), 1) if pending else 0
    )

    # 近 N 天按天聚合，用于趋势
    buckets: dict[str, int] = {}
    for i in range(days - 1, -1, -1):
        buckets[(now - timedelta(days=i)).strftime("%m-%d")] = 0
    for t in tickets:
        key = t.created_at.strftime("%m-%d")
        if key in buckets:
            buckets[key] += 1

    # 积压 Top5：主管打开看板第一件事是"哪几条压最久"，光给一个总数不够用
    backlog = []
    for t in sorted(pending, key=lambda x: x.created_at)[:5]:
        approval = session.scalar(
            select(models.Approval)
            .where(models.Approval.ticket_id == t.id)
            .order_by(models.Approval.id.desc())
        )
        backlog.append(
            {
                "id": t.id,
                "ticket_no": t.ticket_no,
                "intent": t.intent or "other",
                "risk": t.risk or "low",
                "hours": round((now - t.created_at).total_seconds() / 3600, 1),
                "reason": (approval.reason if approval else "") or "—",
            }
        )

    return {
        "total": total,
        "by_status": by_status,
        "by_intent": dict(sorted(by_intent.items(), key=lambda x: -x[1])),
        "by_risk": by_risk,
        "escalated": escalated,
        "escalation_rate": round(escalated / total, 4),
        "auto_rate": round(1 - escalated / total, 4),
        "avg_handle_minutes": round(sum(durations) / len(durations), 1) if durations else None,
        "pending_count": len(pending),
        "oldest_pending_hours": oldest_pending_h,
        "trend": [{"day": k, "count": v} for k, v in buckets.items()],
        "backlog": backlog,
    }
