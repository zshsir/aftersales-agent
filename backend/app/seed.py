"""确定性种子数据：租户、用户、订单、物流、政策条款。"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select

from . import models
from .db import SessionLocal, engine

TENANTS = [
    ("TA", "云栖数码旗舰店", 500.0, 7),
    ("TB", "环球优选跨境店", 300.0, 7),
]

# (租户, 姓名, 角色, 手机)
USERS = [
    ("TA", "张伟", "customer", "13812345678"),
    ("TA", "李娜", "customer", "13998887766"),
    ("TA", "客服小周", "agent", "13700001111"),
    ("TA", "主管老陈", "approver", "13700002222"),
    ("TB", "王强", "customer", "13655554444"),
    ("TB", "客服小林", "agent", "13600003333"),
    ("TB", "主管刘姐", "approver", "13600004444"),
]

# (租户, 订单号, 客户序号(在该租户客户中的顺序), 商品, 品类, 金额, 状态, 签收天数前, 已激活, 跨境)
ORDERS = [
    ("TA", "SO20260001", 0, "iPhone 15 Pro 256G", "3c", 8999.00, "delivered", 3, True, False),
    ("TA", "SO20260002", 0, "罗技 MX Master 3S 鼠标", "3c", 299.00, "delivered", 2, False, False),
    ("TA", "SO20260003", 1, "小米空气净化器 4 Pro", "appliance", 1299.00, "delivered", 20, False, False),
    ("TA", "SO20260004", 1, "定制刻字保温杯", "custom", 159.00, "delivered", 5, False, False),
    ("TA", "SO20260005", 0, "机械键盘 87 键", "3c", 459.00, "delivered", 10, False, False),
    ("TA", "SO20260006", 1, "AirPods Pro 2", "3c", 699.00, "delivered", 1, True, False),
    ("TA", "SO20260007", 0, "美的电饭煲 4L", "appliance", 399.00, "shipped", None, False, False),
    ("TA", "SO20260008", 1, "戴尔 27 寸显示器", "3c", 1899.00, "delivered", 4, False, False),
    ("TB", "SO20260011", 0, "日本象印电饭煲", "appliance", 2199.00, "delivered", 3, False, True),
    ("TB", "SO20260012", 0, "进口护肤套装", "apparel", 899.00, "delivered", 2, False, True),
]

# (租户, 条款号, 标题, 分类, 内容, 适用品类)
POLICIES = [
    ("TA", "R-01", "七天无理由退货", "return",
     "自签收之日起 7 天内，商品保持完好、不影响二次销售的，可申请无理由退货。"
     "退货运费由消费者承担；商品存在质量问题的，运费由商家承担。", ""),
    ("TA", "R-02", "十五天换货", "exchange",
     "自签收之日起 15 天内，商品出现非人为损坏的性能故障，可申请换货。"
     "换货需提供故障描述，必要时由售后检测确认。", ""),
    ("TA", "R-03", "激活数码产品退货限制", "return",
     "手机、耳机、平板等数码产品一经激活或拆封使用，不适用七天无理由退货；"
     "存在质量问题的不受此限，按质量问题流程处理。", "3c"),
    ("TA", "R-04", "定制类商品规则", "return",
     "定制、刻字、个性化加工类商品，因具有唯一性，不支持无理由退货；"
     "确有质量问题的，需人工评估后处理。", "custom"),
    ("TA", "R-05", "跨境订单售后规则", "return",
     "跨境订单受海关监管，不支持无理由退货；商品质量问题可在签收后 7 天内申请，"
     "需提供开箱视频与故障照片。", ""),
    ("TA", "R-06", "质量问题三十天受理", "warranty",
     "商品自签收之日起 30 天内出现质量问题的，可申请退货、换货或免费维修；"
     "超过 30 天的按保修条款处理，需人工评估。", ""),
    ("TA", "R-07", "退款审批阈值", "refund",
     "单笔退款金额不超过 500 元的，客服可直接办理；超过 500 元的，"
     "需提交客服主管人工审批后方可退款。", ""),
    ("TA", "R-08", "退款到账时效", "refund",
     "退款审核通过后，原路退回至支付账户，一般 1 至 3 个工作日到账，"
     "银行处理时间可能延长至 7 个工作日。", ""),
    ("TB", "R-01", "跨境无理由退货限制", "return",
     "跨境订单受海关监管，不支持七天无理由退货。", ""),
    ("TB", "R-02", "跨境质量问题受理", "warranty",
     "跨境商品自签收之日起 7 天内出现质量问题，可申请退货退款，"
     "需提供开箱视频与故障照片，运费由商家承担。", ""),
    ("TB", "R-03", "跨境换货规则", "exchange",
     "跨境订单支持同款换货，需在签收后 7 天内提出，往返运费由商家承担。", ""),
    ("TB", "R-04", "退款审批阈值", "refund",
     "单笔退款金额不超过 300 元的，客服可直接办理；超过 300 元的需主管审批。", ""),
    ("TB", "R-05", "退款到账时效", "refund",
     "退款审核通过后原路退回，跨境支付渠道一般 3 至 7 个工作日到账。", ""),
    ("TB", "R-06", "定制与个性化商品", "return",
     "定制、刻字类商品不支持无理由退货，质量问题需人工评估。", "custom"),
]


def _build(session) -> None:
    now = datetime.now().replace(microsecond=0)
    tenants: dict[str, models.Tenant] = {}
    for code, name, limit, window in TENANTS:
        t = models.Tenant(code=code, name=name, refund_limit=limit, return_window_days=window)
        session.add(t)
        session.flush()
        tenants[code] = t

    users: dict[tuple[str, int], models.User] = {}
    counters: dict[str, int] = {}
    for tcode, name, role, phone in USERS:
        u = models.User(tenant_id=tenants[tcode].id, name=name, role=role, phone=phone)
        session.add(u)
        session.flush()
        if role == "customer":
            idx = counters.get(tcode, 0)
            users[(tcode, idx)] = u
            counters[tcode] = idx + 1

    for tcode, order_no, cust_idx, sku, cat, amount, status, delivered_days, activated, cross in ORDERS:
        delivered = now - timedelta(days=delivered_days) if delivered_days is not None else None
        order = models.Order(
            tenant_id=tenants[tcode].id,
            order_no=order_no,
            customer_id=users[(tcode, cust_idx)].id,
            sku_name=sku,
            category=cat,
            amount=amount,
            status=status,
            paid_at=now - timedelta(days=(delivered_days or 1) + 2),
            delivered_at=delivered,
            activated=activated,
            cross_border=cross,
        )
        session.add(order)
        session.flush()

        if delivered is not None:
            session.add(
                models.Shipment(
                    order_id=order.id,
                    tracking_no=f"SF{order.id:010d}",
                    carrier="顺丰速运",
                    status="已签收",
                    events="\n".join(
                        [
                            f"{(delivered - timedelta(days=2)).strftime('%m-%d %H:%M')} 商家已发货",
                            f"{(delivered - timedelta(days=1)).strftime('%m-%d %H:%M')} 到达派送网点",
                            f"{delivered.strftime('%m-%d %H:%M')} 已签收，签收人：本人",
                        ]
                    ),
                )
            )
        else:
            session.add(
                models.Shipment(
                    order_id=order.id,
                    tracking_no=f"SF{order.id:010d}",
                    carrier="顺丰速运",
                    status="运输中",
                    events="\n".join(
                        [
                            f"{(now - timedelta(days=1)).strftime('%m-%d %H:%M')} 商家已发货",
                            f"{now.strftime('%m-%d %H:%M')} 到达中转场",
                        ]
                    ),
                )
            )

    for tcode, code, title, cat, content, applies in POLICIES:
        session.add(
            models.Policy(
                tenant_id=tenants[tcode].id,
                code=code,
                title=title,
                category=cat,
                content=content,
                applies_to=applies,
            )
        )

    session.commit()


def ensure_data() -> None:
    models.Base.metadata.create_all(engine)
    with SessionLocal() as session:
        count = session.scalar(select(func.count(models.Tenant.id)))
        if count:
            return
        _build(session)


def reset() -> None:
    """评估脚本用：清空业务表后重建，保证每次跑分起点一致。"""
    models.Base.metadata.create_all(engine)
    with SessionLocal() as session:
        for table in (
            models.Run,
            models.Approval,
            models.Message,
            models.Ticket,
            models.Policy,
            models.Shipment,
            models.Order,
            models.User,
            models.Tenant,
        ):
            session.execute(delete(table))
        session.commit()
        _build(session)
