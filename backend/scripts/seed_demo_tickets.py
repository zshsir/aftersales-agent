"""生成一批演示工单，让运营看板有真实分布。

为什么需要这个：运营看板看的是"量、转人工率、处理时长"，只有几条工单
是看不出趋势的。这个脚本走真实链路（Agent 真的跑一遍），再把时间戳往前拨，
让近 7 天每天都有数据。

用法：
    python -m scripts.seed_demo_tickets            # 默认 40 条
    python -m scripts.seed_demo_tickets --count 60
"""
from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta

from sqlalchemy import select

from app import graph as agent_graph
from app import models, tools
from app.db import SessionLocal
from app.llm import build_model
from app.seed import ensure_data

# (客户名, 消息)
# 配比刻意贴近真实客服工单结构：七成是查单/问政策这类一次就能答完的，
# 三成才落到退换修赔这种要走规则判定的。如果全是退换货，看板上的转人工率
# 会虚高到 40%+，那是数据问题不是 Agent 问题。
SAMPLES = [
    # —— 政策咨询 / 查单：一次答完，不转人工
    ("张伟", "七天无理由是怎么算的"),
    ("张伟", "退款一般多久到账"),
    ("张伟", "开票怎么开"),
    ("张伟", "退货的运费谁承担"),
    ("张伟", "SO20260007 我的电饭煲到哪了"),
    ("张伟", "SO20260007 电饭煲还没发货吗"),
    ("李娜", "定制商品能不能退"),
    ("李娜", "七天无理由从哪天开始算"),
    ("李娜", "退货有没有时间限制"),
    ("李娜", "SO20260008 显示器什么时候发货"),
    ("王强", "跨境商品有没有无理由退货"),
    ("张伟", "数码产品拆封了还能退吗"),
    ("王强", "SO20260012 帮我查下物流"),
    # —— 退换货：金额、窗口、品类都在规则内，自动放行
    ("张伟", "SO20260002 这个鼠标不太合适，想退掉"),
    ("张伟", "SO20260005 键盘用不习惯，可以退货吗"),
    ("张伟", "SO20260002 鼠标想换个颜色"),
    ("张伟", "SO20260002 鼠标能换成黑色吗"),
    ("李娜", "SO20260006 耳机拆开用了不喜欢，退货"),
    ("王强", "SO20260011 电饭煲想退货"),
    ("王强", "SO20260012 护肤品想退掉，没拆封"),
    # —— 规则直接判死或转人工：已激活 / 超窗口 / 跨境 → 拒绝；高金额 / 定制 / 维修 / 投诉 → 转人工
    ("张伟", "SO20260001 手机不想要了，想退货"),
    ("张伟", "SO20260001 手机黑屏了，要维修"),
    ("张伟", "你们这服务太差了，我要投诉"),
    ("李娜", "SO20260008 显示器有点重，我想退货"),
    ("李娜", "SO20260003 空气净化器想退货，买回来用不上"),
    ("李娜", "SO20260004 杯子刻错字了，要退货"),
    ("李娜", "SO20260008 显示器想换一台"),
    ("李娜", "SO20260003 净化器坏了，不工作"),
    ("王强", "SO20260011 电饭煲无法开机"),
    ("王强", "再不处理我就打12315"),
]



def seed(count: int = 40) -> None:
    ensure_data()
    model = build_model()
    rng = random.Random(20261209)

    with SessionLocal() as session:
        users = {
            u.name: u
            for u in session.scalars(select(models.User).where(models.User.role == "customer"))
        }
        indexes = {}
        tenants = {}

        for i in range(count):
            name, message = SAMPLES[i % len(SAMPLES)]
            user = users[name]
            tid = user.tenant_id
            if tid not in indexes:
                indexes[tid] = tools.build_index(session, tid)
                t = session.get(models.Tenant, tid)
                tenants[tid] = {
                    "id": t.id,
                    "code": t.code,
                    "refund_limit": t.refund_limit,
                    "return_window_days": t.return_window_days,
                }

            state = agent_graph.run_intake(
                session,
                tenants[tid],
                indexes[tid],
                model,
                customer_id=user.id,
                message=message,
            )

            # 把时间摊到最近 7 天，越近的越多
            days_ago = rng.choice([0, 0, 1, 1, 2, 2, 3, 3, 4, 5, 6])
            created = datetime.now() - timedelta(days=days_ago, hours=rng.randint(1, 9), minutes=rng.randint(0, 59))
            handle_minutes = rng.randint(3, 48)
            updated = created + timedelta(minutes=handle_minutes)

            seq = session.scalar(select(models.Ticket.id).order_by(models.Ticket.id.desc())) or 0
            ticket = models.Ticket(
                tenant_id=tid,
                ticket_no=f"TK{created:%y%m%d}{(seq + 1):04d}",
                customer_id=user.id,
                order_no=state.get("order_no", ""),
                intent=state.get("intent", ""),
                status="pending_approval" if state.get("requires_approval") else "resolved",
                decision=state.get("decision", ""),
                risk=state.get("risk", "low"),
                requires_approval=bool(state.get("requires_approval")),
                created_at=created,
                updated_at=updated,
            )
            session.add(ticket)
            session.flush()

            session.add(
                models.Message(
                    ticket_id=ticket.id, role="customer", content=message,
                    citations="[]", created_at=created,
                )
            )
            session.add(
                models.Message(
                    ticket_id=ticket.id, role="agent", content=state.get("reply", ""),
                    citations=str(state.get("citations", [])).replace("'", '"'),
                    created_at=updated,
                )
            )
            if state.get("requires_approval"):
                session.add(
                    models.Approval(
                        ticket_id=ticket.id,
                        reason="；".join(state.get("reasons", [])),
                        decision="pending",
                        created_at=created,
                    )
                )
            session.add(
                models.Run(
                    ticket_id=ticket.id,
                    stage="awaiting_approval" if state.get("requires_approval") else "responded",
                    state_json=__import__("json").dumps(state, ensure_ascii=False),
                    created_at=updated,
                )
            )

        session.commit()
        total = session.scalar(select(models.Ticket.id).order_by(models.Ticket.id.desc()))
        print(f"已生成 {count} 条演示工单，当前最大工单 id = {total}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument(
        "--reset",
        action="store_true",
        help="先清空业务表再生成，用于重建演示数据（会连客户/订单一起重建）",
    )
    args = parser.parse_args()

    if args.reset:
        from app.seed import reset as reset_db

        reset_db()
        print("已重置业务数据")

    seed(args.count)
