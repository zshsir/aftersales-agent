"""领域模型。

设计要点：
- 多租户：所有业务表都带 tenant_id，仓储层强制过滤，跨租户查询统一返回"不存在"。
- 政策库按"条款"存储（一条政策一行），而不是整篇文档。售后场景的答复必须能定位到
  具体条款号，整篇文档检索回来还得再切一次，不如入库时就切好、带上条款编号。
- Agent 运行态（graph state）落库而不是放内存 checkpointer：审批可能隔几小时才回来，
  进程重启后仍要能续跑。这也是 LangGraph interrupt 在生产里的常见做法。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64))
    # 各租户可独立配置的售后阈值，交付时按客户政策调整
    refund_limit: Mapped[float] = mapped_column(Float, default=500.0)
    return_window_days: Mapped[int] = mapped_column(Integer, default=7)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(16))          # customer / agent / approver
    phone: Mapped[str] = mapped_column(String(20))


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    order_no: Mapped[str] = mapped_column(String(32), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    sku_name: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(24))       # 3c / appliance / apparel / custom
    amount: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16))         # paid / shipped / delivered / closed
    paid_at: Mapped[datetime] = mapped_column(DateTime)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    activated: Mapped[bool] = mapped_column(Boolean, default=False)   # 是否已激活（数码品类）
    cross_border: Mapped[bool] = mapped_column(Boolean, default=False)


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    tracking_no: Mapped[str] = mapped_column(String(32))
    carrier: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24))
    # 轨迹用文本行存，避免为一个演示项目引入事件表
    events: Mapped[str] = mapped_column(Text, default="")


class Policy(Base):
    """政策条款：一条一行，带编号，答复时按编号引用。"""

    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    code: Mapped[str] = mapped_column(String(24), index=True)   # 如 R-01
    title: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(24))           # return / exchange / refund / shipping / warranty
    content: Mapped[str] = mapped_column(Text)
    applies_to: Mapped[str] = mapped_column(String(48), default="")   # 适用品类，逗号分隔


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    order_no: Mapped[str] = mapped_column(String(32), default="")
    intent: Mapped[str] = mapped_column(String(24), default="")
    status: Mapped[str] = mapped_column(String(24), default="open")
    # open / pending_approval / resolved / rejected
    decision: Mapped[str] = mapped_column(String(24), default="")   # approve / reject / need_info
    risk: Mapped[str] = mapped_column(String(8), default="low")     # low / mid / high
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id"), index=True)
    role: Mapped[str] = mapped_column(String(12))          # customer / agent / approver / system
    content: Mapped[str] = mapped_column(Text)
    citations: Mapped[str] = mapped_column(Text, default="[]")     # JSON: 政策条款号
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(12), default="pending")   # pending / approve / reject
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Run(Base):
    """Agent 图状态快照，用于审批后跨进程续跑。"""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id"), index=True)
    stage: Mapped[str] = mapped_column(String(16))         # intake / awaiting_approval / responded
    state_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)

    ticket: Mapped[Ticket] = relationship()
