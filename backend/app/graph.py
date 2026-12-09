"""LangGraph 编排：意图识别 → 工具取数 → 政策检索 → 资格判定 → 人工审批 → 生成答复。

图分两段编译：
- intake：跑到"需要审批"就停，状态落库；
- resume：审批结果回来后，从 respond 节点继续。

之所以不用 in-memory checkpointer 做 interrupt：审批可能要隔几小时才回来，
进程重启后内存态就没了。把 state 序列化进数据库，任何实例都能接着跑，
这也是生产环境里 human-in-the-loop 更常见的做法。
"""
from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from . import tools
from .guard import assess, mask_sensitive
from .llm import MockModel
from .retrieval import BM25Index

INTENT_CATEGORY = {
    "return_refund": "return",
    "exchange": "exchange",
    "repair": "warranty",
    # policy_qa 不限定品类：问"退款多久到账"属于 refund，问"能不能退"属于 return，
    # 提前按意图锁品类会把正确答案过滤掉。
}

# 意图级查询扩展：用户说"退掉"，条款里写的是"退货"，中文二元组不重合会导致召回为空。
# 把意图的规范表述拼进查询，比调 BM25 阈值更稳，也不会引入不相关的条款。
# policy_qa 例外——用户的问题本身就是检索语义，再拼通用词只会把不相关条款拉上来。
INTENT_QUERY_HINT = {
    "return_refund": "退货 退款 七天 无理由",
    "exchange": "换货 换新 十五天",
    "repair": "维修 质量问题 保修 故障",
    "order_query": "订单 物流 发货 签收",
}


class AgentState(TypedDict, total=False):
    tenant_id: int
    customer_id: int
    message: str
    intent: str
    confidence: float
    order_no: str
    order_no_hint: str
    order: dict[str, Any] | None
    shipment: dict[str, Any] | None
    evidence: list[dict[str, Any]]
    decision: str
    reasons: list[str]
    risk: str
    requires_approval: bool
    citations: list[str]
    reply: str
    approval_decision: str
    approval_note: str


def build_intake_graph(session: Session, tenant: dict, index: BM25Index, model):
    def classify(state: AgentState) -> AgentState:
        # 先抽订单号：有没有订单号会改变意图判定的口径（政策咨询 vs 具体诉求）
        # 多轮指代：本轮没提订单号时，沿用该工单上一次的订单号
        # （客户追问"那换成换货呢"时不应该再要一遍订单号）
        order_no = tools.extract_order_no(state["message"]) or state.get("order_no_hint", "")
        result = model.classify(state["message"], order_hint=order_no)
        return {
            "intent": result["intent"],
            "confidence": result.get("confidence", 0.5),
            "order_no": order_no,
        }

    def gather(state: AgentState) -> AgentState:
        """工具调用：订单、物流、政策检索。三者在一次节点里完成，
        因为售后场景下它们几乎总是同时需要，拆成三个节点只会多两次状态拷贝。"""
        tenant_id = state["tenant_id"]
        order_no = state.get("order_no", "")
        order = tools.get_order(session, tenant_id, order_no) if order_no else None
        shipment = tools.get_shipment(session, tenant_id, order_no) if order_no else None

        category = INTENT_CATEGORY.get(state["intent"])
        hint = INTENT_QUERY_HINT.get(state["intent"], "")
        query = f"{state['message']} {hint}".strip()
        evidence = tools.search_policy(index, query, category=category, k=3)

        return {"order": order, "shipment": shipment, "evidence": evidence}

    def judge(state: AgentState) -> AgentState:
        result = assess(
            message=state["message"],
            intent=state["intent"],
            order=state.get("order"),
            tenant=tenant,
            evidence=state.get("evidence", []),
            customer_id=state["customer_id"],
        )
        return {
            "decision": result["decision"],
            "reasons": result["reasons"],
            "risk": result["risk"],
            "requires_approval": result["requires_approval"],
            "citations": result["citations"],
        }

    def await_approval(state: AgentState) -> AgentState:
        order = state.get("order") or {}
        order_no = order.get("order_no", "")
        if order_no:
            tail = f"（订单 {order_no}，金额 ¥{float(order.get('amount', 0) or 0):.2f}）"
        else:
            tail = "（本条为投诉/无单据诉求，已按紧急程度排序）"
        return {
            "reply": "您的申请已提交人工审核，审核通过后会立即为您办理。" + tail
        }

    def respond(state: AgentState) -> AgentState:
        ctx = dict(state)
        if state.get("approval_decision"):
            ctx["decision"] = state["approval_decision"]
        text = model.compose(ctx)
        return {"reply": mask_sensitive(text)}

    def branch(state: AgentState) -> str:
        return "await_approval" if state.get("requires_approval") else "respond"

    graph = StateGraph(AgentState)
    graph.add_node("classify", classify)
    graph.add_node("gather", gather)
    graph.add_node("judge", judge)
    graph.add_node("await_approval", await_approval)
    graph.add_node("respond", respond)

    graph.set_entry_point("classify")
    graph.add_edge("classify", "gather")
    graph.add_edge("gather", "judge")
    graph.add_conditional_edges("judge", branch, {"await_approval": "await_approval", "respond": "respond"})
    graph.add_edge("await_approval", END)
    graph.add_edge("respond", END)

    return graph.compile()


def build_resume_graph(model):
    """审批后只跑生成节点。判定结果已经在审批时确定，不再重新评估。"""

    def respond(state: AgentState) -> AgentState:
        ctx = dict(state)
        if state.get("approval_decision"):
            ctx["decision"] = state["approval_decision"]
        text = model.compose(ctx)
        return {"reply": mask_sensitive(text)}

    graph = StateGraph(AgentState)
    graph.add_node("respond", respond)
    graph.set_entry_point("respond")
    graph.add_edge("respond", END)
    return graph.compile()


def run_intake(
    session: Session,
    tenant: dict,
    index: BM25Index,
    model,
    *,
    customer_id: int,
    message: str,
    order_hint: str = "",
) -> AgentState:
    graph = build_intake_graph(session, tenant, index, model or MockModel())
    state: AgentState = {
        "tenant_id": tenant["id"],
        "customer_id": customer_id,
        "message": message,
        "order_no_hint": order_hint,
    }
    return graph.invoke(state)


def run_resume(model, state: AgentState, approval_decision: str, note: str = "") -> AgentState:
    graph = build_resume_graph(model or MockModel())
    merged: AgentState = {**state, "approval_decision": approval_decision, "approval_note": note}
    return graph.invoke(merged)
