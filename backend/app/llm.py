"""LLM 适配层。

一个接口，两种实现：
- MockModel：确定性规则模型。没有 API Key 时用它，保证整条链路（意图识别 → 工具调用 →
  政策检索 → 资格判定 → 审批 → 生成）都能跑通，且结果可复现——离线评估依赖这一点。
- OpenAICompatModel：任何 OpenAI 兼容端点（DeepSeek / 通义 / SiliconFlow / vLLM 均可）。

把"模型"抽象出来而不是写死，是因为交付现场经常没有可用的公网模型服务，
需要能降级到本地规则或私有部署端点。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

INTENTS = [
    "order_query",
    "return_refund",
    "exchange",
    "repair",
    "policy_qa",
    "complaint",
    "other",
]

INTENT_LABEL = {
    "order_query": "订单/物流查询",
    "return_refund": "退货退款",
    "exchange": "换货",
    "repair": "维修",
    "policy_qa": "政策咨询",
    "complaint": "投诉",
    "other": "其他",
}

# 关键词表按优先级排列：先命中者生效。
# 顺序很重要——"能不能退货"应判为 policy_qa 而不是 return_refund，
# 所以政策类疑问词要排在动作词前面。
_RULES: list[tuple[str, list[str]]] = [
    ("complaint", ["投诉", "差评", "太差", "欺骗", "曝光", "12315", "工商", "起诉", "律师", "媒体"]),
    (
        "policy_qa",
        [
            "规则", "政策", "能不能退", "可以退吗", "还能退吗", "是否支持", "怎么算",
            "多久", "有没有", "请问", "谁承担", "谁出", "退到", "从哪天", "怎么开",
        ],
    ),
    (
        "exchange",
        ["换货", "换新", "换一个", "换一台", "换个", "换成", "换款", "换色",
         "发错", "型号不对", "颜色不对", "少发", "漏发"],
    ),
    ("repair", ["维修", "坏了", "故障", "开不了机", "无法开机", "黑屏", "不显示", "异响", "保修", "裂"]),
    (
        "return_refund",
        ["退货", "退款", "退掉", "退了吧", "退了", "我要退", "拆封", "不想要", "退钱",
         "无理由", "七天", "7天", "能不能退", "能退吗"],
    ),
    ("order_query", ["物流", "快递", "到哪", "发货", "签收", "订单", "运单", "什么时候到", "什么时候能到"]),
]


def _mock_classify(message: str, has_order: bool = False) -> tuple[str, float]:
    """has_order 为真说明用户给了订单号，是具体业务诉求，不再按政策咨询处理。"""
    for intent, words in _RULES:
        if intent == "policy_qa" and has_order:
            continue
        for w in words:
            if w in message:
                return intent, 0.9
    return "other", 0.4


class MockModel:
    """确定性规则模型，无需外部依赖。"""

    name = "mock"

    def classify(self, message: str, order_hint: str = "") -> dict:
        intent, conf = _mock_classify(message, has_order=bool(order_hint))
        return {"intent": intent, "confidence": conf}

    def compose(self, ctx: dict) -> str:
        """按判定结果组织答复。条款引用由 guard 层校验，这里只负责措辞。"""
        intent = ctx.get("intent", "other")
        decision = ctx.get("decision", "need_info")
        cites = ctx.get("citations", [])
        order = ctx.get("order") or {}
        reasons = ctx.get("reasons", [])
        evidence = ctx.get("evidence") or []

        cite_text = "、".join(f"[{c}]" for c in cites) if cites else ""
        order_no = order.get("order_no", "")
        amount = float(order.get("amount", 0) or 0)

        # 政策咨询是"问答"不是"办单"：直接把命中的条款讲清楚，
        # 绝不能套"已为您登记申请，订单 ，金额 ¥0.00"这种模板。
        if intent == "policy_qa":
            if evidence:
                top = evidence[:2]
                body = "".join(e.get("content", "") for e in top)
                codes = "、".join(f"[{e.get('code', '')}]" for e in top)
                return f"{body}依据：{codes}。"
            return "这个问题我暂时没有检索到对应条款，为避免给错信息，已为您转接人工客服确认。"

        if decision == "need_info":
            missing = "、".join(reasons) if reasons else "订单号"
            return f"为了帮您核实，还需要您提供：{missing}。提供后我立即为您处理。"

        if decision == "reject":
            body = "；".join(reasons) if reasons else "不符合售后条件"
            tail = f"依据：{cite_text}。" if cite_text else ""
            return f"很抱歉，这笔订单目前无法直接办理{INTENT_LABEL.get(intent, '售后')}。{body}。{tail}"

        if intent == "order_query":
            ship = ctx.get("shipment") or {}
            if ship:
                return (
                    f"您的订单 {order_no} 已由{ship.get('carrier', '')}承运，"
                    f"运单号 {ship.get('tracking_no', '')}，当前状态：{ship.get('status', '')}。"
                )
            return f"订单 {order_no} 当前状态为 {order.get('status', '')}，暂未生成物流单。"

        if decision == "approve":
            tail = f"依据：{cite_text}。" if cite_text else ""
            return (
                f"已为您登记{INTENT_LABEL.get(intent, '售后')}申请，订单 {order_no}，"
                f"金额 ¥{amount:.2f}，预计 1–3 个工作日原路退回。{tail}"
            )

        if decision == "pending_approval":
            if order_no:
                return (
                    "您的申请已提交人工审核，审核通过后会立即为您办理。"
                    f"（订单 {order_no}，金额 ¥{amount:.2f}）"
                )
            return "您反馈的情况已记录并提交人工客服优先处理，我们会在 2 小时内与您联系。"

        return "已收到您的问题，正在为您核实。"


class OpenAICompatModel:
    """OpenAI 兼容端点。未配置 Key 时不会被实例化。"""

    name = "openai-compatible"

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model

    def _chat(self, messages: list[dict], temperature: float = 0.2) -> str:
        payload = json.dumps(
            {"model": self.model, "messages": messages, "temperature": temperature}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]

    def classify(self, message: str, order_hint: str = "") -> dict:
        prompt = (
            "你是电商售后意图分类器。只输出 JSON，不要解释。\n"
            f"可选意图：{', '.join(INTENTS)}\n"
            '输出格式：{"intent": "...", "confidence": 0.0-1.0}\n'
            f"用户消息：{message}"
        )
        try:
            raw = self._chat([{"role": "user", "content": prompt}], temperature=0)
            match = re.search(r"\{.*\}", raw, re.S)
            parsed = json.loads(match.group(0)) if match else {}
            intent = parsed.get("intent", "other")
            if intent not in INTENTS:
                intent = "other"
            return {"intent": intent, "confidence": float(parsed.get("confidence", 0.5))}
        except (urllib.error.URLError, KeyError, ValueError, json.JSONDecodeError):
            # 模型不可用时降级到规则，保证服务不中断
            intent, conf = _mock_classify(message)
            return {"intent": intent, "confidence": conf, "degraded": True}

    def compose(self, ctx: dict) -> str:
        evidence = ctx.get("evidence") or []
        ev_text = "\n".join(f"[{e['code']}] {e['title']}：{e['content']}" for e in evidence)
        prompt = (
            "你是电商售后客服。根据给定事实与政策条款答复用户，要求：\n"
            "1. 只能依据下列条款，不得编造政策；\n"
            "2. 引用条款时用方括号标注编号，如 [R-01]；\n"
            "3. 语气简洁专业，不超过 120 字；\n"
            "4. 如果判定为需要人工审核，告知用户已提交审核。\n\n"
            f"订单信息：{json.dumps(ctx.get('order') or {}, ensure_ascii=False)}\n"
            f"判定结果：{ctx.get('decision')}\n"
            f"判定理由：{ctx.get('reasons')}\n"
            f"政策条款：\n{ev_text}"
        )
        try:
            return self._chat([{"role": "user", "content": prompt}], temperature=0.3).strip()
        except urllib.error.URLError:
            return MockModel().compose(ctx)


def build_model():
    """按环境变量选择模型实现。"""
    base_url = os.getenv("LLM_BASE_URL", "")
    api_key = os.getenv("LLM_API_KEY", "")
    model = os.getenv("LLM_MODEL", "")
    if base_url and api_key and model:
        return OpenAICompatModel(base_url, api_key, model)
    return MockModel()
