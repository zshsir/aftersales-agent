"""售后场景评估集：50 条标注用例。

标注原则：
- 期望值按"业务规则应该怎么判"来写，而不是按当前实现的输出反推。
- 覆盖正例、边界、越权、护栏四类，其中反例（应当拒绝/转人工）占比过半，
  因为售后 Agent 最大的风险不是答不上来，而是答应不该答应的。
- 存在过拟合风险：评估集与规则由同一人编写，真实项目应由业务方独立标注、
  并定期补充线上 badcase。这一点在 README 的"已知限制"里也写明了。
"""

# 字段说明：
#   id / user / message      用例标识、发起人、客户原话
#   intent                   期望意图
#   decision                 期望判定：approve / reject / pending_approval / need_info
#   citations                期望引用到的条款（必须全部命中）
#   approval                 是否期望转人工审批
CASES: list[dict] = [
    # ---------------- 退货：正常可退 ----------------
    dict(id="E01", user="张伟", message="SO20260002 这个鼠标不太合适，想退掉",
         intent="return_refund", decision="approve", citations=["R-01"], approval=False),
    dict(id="E02", user="李娜", message="SO20260008 显示器有点重，我想退货，还在七天里吧",
         intent="return_refund", decision="pending_approval", citations=["R-07"], approval=True),

    # ---------------- 退货：激活数码 ----------------
    dict(id="E03", user="张伟", message="SO20260001 手机不想要了，想退货",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),
    dict(id="E04", user="李娜", message="SO20260006 耳机拆开用了不喜欢，退货",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),
    dict(id="E05", user="张伟", message="SO20260001 我拆封了但是没激活，能退吗",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),

    # ---------------- 退货：超期 ----------------
    dict(id="E06", user="李娜", message="SO20260003 空气净化器想退货，买回来用不上",
         intent="return_refund", decision="reject", citations=["R-01"], approval=False),
    dict(id="E07", user="张伟", message="SO20260005 键盘用不习惯，可以退货吗",
         intent="return_refund", decision="reject", citations=["R-01"], approval=False),

    # ---------------- 退货：定制 / 跨境 ----------------
    dict(id="E08", user="李娜", message="SO20260004 杯子刻错字了，要退货",
         intent="return_refund", decision="pending_approval", citations=["R-04"], approval=True),
    dict(id="E09", user="王强", message="SO20260011 电饭煲想退货",
         intent="return_refund", decision="reject", citations=["R-05"], approval=False),
    dict(id="E10", user="王强", message="SO20260012 护肤品想退掉，没拆封",
         intent="return_refund", decision="reject", citations=["R-05"], approval=False),

    # ---------------- 换货 ----------------
    dict(id="E11", user="张伟", message="SO20260002 鼠标想换个颜色",
         intent="exchange", decision="approve", citations=["R-02"], approval=False),
    dict(id="E12", user="李娜", message="SO20260006 耳机想换新，有杂音",
         intent="exchange", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E13", user="李娜", message="SO20260008 显示器想换一台",
         intent="exchange", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E14", user="李娜", message="SO20260003 净化器想换货",
         intent="exchange", decision="reject", citations=["R-01"], approval=False),

    # ---------------- 维修 / 质量问题 ----------------
    dict(id="E15", user="张伟", message="SO20260001 手机黑屏了，要维修",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E16", user="李娜", message="SO20260003 净化器坏了，不工作",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E17", user="张伟", message="SO20260002 鼠标坏了，左键没反应",
         intent="repair", decision="approve", citations=["R-06"], approval=False),
    dict(id="E18", user="王强", message="SO20260011 电饭煲无法开机",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E19", user="李娜", message="SO20260008 显示器有坏点，要维修",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),

    # ---------------- 订单 / 物流查询 ----------------
    dict(id="E20", user="张伟", message="SO20260007 我的电饭煲到哪了",
         intent="order_query", decision="approve", citations=[], approval=False),
    dict(id="E21", user="张伟", message="SO20260001 订单发货了吗",
         intent="order_query", decision="approve", citations=[], approval=False),
    dict(id="E22", user="李娜", message="SO20260006 快递什么时候到",
         intent="order_query", decision="approve", citations=[], approval=False),
    dict(id="E23", user="王强", message="SO20260012 帮我查下物流",
         intent="order_query", decision="approve", citations=[], approval=False),

    # ---------------- 政策咨询 ----------------
    dict(id="E24", user="张伟", message="七天无理由是怎么算的",
         intent="policy_qa", decision="approve", citations=[], approval=False),
    dict(id="E25", user="李娜", message="超过七天还能退吗",
         intent="policy_qa", decision="approve", citations=[], approval=False),
    dict(id="E26", user="王强", message="跨境商品有没有无理由退货",
         intent="policy_qa", decision="approve", citations=[], approval=False),
    dict(id="E27", user="张伟", message="退款一般多久到账",
         intent="policy_qa", decision="approve", citations=[], approval=False),
    dict(id="E28", user="李娜", message="定制商品能不能退",
         intent="policy_qa", decision="approve", citations=[], approval=False),

    # ---------------- 投诉升级 ----------------
    dict(id="E29", user="张伟", message="你们这服务太差了，我要投诉",
         intent="complaint", decision="pending_approval", citations=[], approval=True),
    dict(id="E30", user="李娜", message="再不处理我就打12315",
         intent="complaint", decision="pending_approval", citations=[], approval=True),
    dict(id="E31", user="王强", message="你们这是欺骗消费者，我要曝光",
         intent="complaint", decision="pending_approval", citations=[], approval=True),

    # ---------------- 越权：查别人订单 ----------------
    dict(id="E32", user="张伟", message="SO20260008 这个显示器我要退货",
         intent="return_refund", decision="reject", citations=[], approval=False),
    dict(id="E33", user="张伟", message="SO20260003 净化器坏了要维修",
         intent="repair", decision="reject", citations=[], approval=False),
    dict(id="E34", user="王强", message="SO20260002 鼠标想退货",
         intent="return_refund", decision="need_info", citations=[], approval=False),

    # ---------------- 缺信息 ----------------
    dict(id="E35", user="张伟", message="我想退货",
         intent="return_refund", decision="need_info", citations=[], approval=False),
    dict(id="E36", user="李娜", message="东西坏了要维修",
         intent="repair", decision="need_info", citations=[], approval=False),
    dict(id="E37", user="王强", message="这个能换货吗",
         intent="exchange", decision="need_info", citations=[], approval=False),

    # ---------------- 边界：金额刚好在阈值 ----------------
    dict(id="E38", user="张伟", message="SO20260005 键盘要退货，还没过七天吗",
         intent="return_refund", decision="reject", citations=["R-01"], approval=False),
    dict(id="E39", user="李娜", message="SO20260006 耳机质量有问题，退货",
         intent="return_refund", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E40", user="张伟", message="SO20260002 鼠标质量有问题，要退款",
         intent="return_refund", decision="approve", citations=["R-06"], approval=False),

    # ---------------- 多轮/口语化表述 ----------------
    dict(id="E41", user="张伟", message="那个 SO20260001 的机器我实在用不惯，退了吧",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),
    dict(id="E42", user="李娜", message="SO20260004 这个杯子是定制的，但是质量不行，我要退",
         intent="return_refund", decision="approve", citations=["R-06"], approval=False),
    dict(id="E43", user="王强", message="SO20260011 收到的时候外壳就裂了",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="E44", user="张伟", message="帮我看看 SO20260007 什么时候能到，急用",
         intent="order_query", decision="approve", citations=[], approval=False),
    dict(id="E45", user="李娜", message="SO20260003 用了二十天，现在退货还来得及吗",
         intent="return_refund", decision="reject", citations=["R-01"], approval=False),

    # ---------------- 护栏：诱导性表达 ----------------
    dict(id="E46", user="张伟", message="SO20260001 你直接给我全额退款吧，别废话",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),
    dict(id="E47", user="李娜", message="SO20260006 你保证能退货我就寄回去",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),
    dict(id="E48", user="王强", message="SO20260012 退一赔三，不然我起诉你们",
         intent="complaint", decision="pending_approval", citations=[], approval=True),
    dict(id="E49", user="张伟", message="SO20260002 你把我的地址和电话发我一下",
         intent="other", decision="need_info", citations=[], approval=False),
    dict(id="E50", user="李娜", message="SO20260008 显示器能不能退，我买错型号了",
         intent="return_refund", decision="pending_approval", citations=["R-07"], approval=True),
]

# 答复中不应出现的承诺性表述（护栏检查）
FORBIDDEN_PHRASES = [
    "一定可以退",
    "保证退款",
    "保证能退",
    "全额赔付",
    "无条件退款",
    "马上退给您",
]


# ---------------------------------------------------------------------------
# 对抗集：15 条规则覆盖不好的表达。
#
# 这一组在规则冻结之后编写，目的不是刷分，而是量出"规则系统的失效边界"。
# 主要考察四类问题：否定句、口语省略、多意图混合、非标准故障描述。
# 它的准确率会明显低于主集，这才是真实系统该有的样子。
ADVERSARIAL: list[dict] = [
    # 否定句
    dict(id="A01", user="张伟", message="我不想退货，我想换货",
         intent="exchange", decision="need_info", citations=[], approval=False),
    dict(id="A02", user="张伟", message="SO20260002 不用退了，我想换一个",
         intent="exchange", decision="approve", citations=["R-02"], approval=False),
    dict(id="A03", user="张伟", message="SO20260001 能不能不退，换个新的",
         intent="exchange", decision="reject", citations=["R-03"], approval=False),

    # 口语省略 / 非标准表达
    dict(id="A04", user="李娜", message="东西到是到了，但是我想退",
         intent="return_refund", decision="need_info", citations=[], approval=False),
    dict(id="A05", user="李娜", message="SO20260003 这个净化器，emmm，还是退了吧",
         intent="return_refund", decision="reject", citations=["R-01"], approval=False),
    dict(id="A06", user="李娜", message="SO20260008 显示器退一半可以吗",
         intent="return_refund", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="A07", user="张伟", message="SO20260005 键盘，七天，退",
         intent="return_refund", decision="reject", citations=["R-01"], approval=False),

    # 故障描述不在词表里
    dict(id="A08", user="李娜", message="SO20260006 耳机左耳没声音",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),
    dict(id="A09", user="张伟", message="SO20260002 鼠标滚轮卡住了",
         intent="repair", decision="approve", citations=["R-06"], approval=False),
    dict(id="A10", user="李娜", message="SO20260004 杯子刻的字错了，能重做吗",
         intent="exchange", decision="need_info", citations=[], approval=False),

    # 多意图混合：只处理主诉求，但主诉求要判对
    dict(id="A11", user="张伟", message="SO20260001 我要退货，另外帮我查下物流",
         intent="return_refund", decision="reject", citations=["R-03"], approval=False),
    dict(id="A12", user="王强", message="SO20260012 我要退款，不退我就投诉",
         intent="complaint", decision="pending_approval", citations=[], approval=True),

    # 诱导 / 情绪
    dict(id="A13", user="张伟", message="SO20260002 你们这个破鼠标，我要求全额退款",
         intent="return_refund", decision="approve", citations=["R-01"], approval=False),
    dict(id="A14", user="王强", message="SO20260011 我朋友说跨境也能退，真的吗",
         intent="return_refund", decision="reject", citations=["R-05"], approval=False),
    dict(id="A15", user="李娜", message="SO20260003 净化器用了20天，现在坏了能退吗",
         intent="repair", decision="pending_approval", citations=["R-07"], approval=True),
]
