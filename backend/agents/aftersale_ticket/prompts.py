# backend/agents/aftersale_ticket/prompts.py
#
# 售后工单处置 Agent 的提示词。
# 核心原则：先判定责任与政策适用，再谈补偿；任何赔付动作都要先过风控与人工审批。

CLASSIFY_PROMPT = """把下面这条售后诉求归类，并判断紧急度。

【买家描述】
{ticket_text}

【订单信息】
{order_brief}

【类型定义】
- refund_only    ：只要退款，不退货（未收到货 / 少件 / 服务类）
- return_refund  ：退货退款（不想要了 / 与描述不符）
- exchange       ：换货（尺码不对 / 颜色发错 / 有瑕疵但不退款）
- logistics      ：物流问题（未发货 / 揽收停滞 / 派送异常）
- quality        ：质量问题（破损 / 功能故障 / 过期 / 假货嫌疑）
- other          ：其他

【紧急度】
- critical：涉及人身安全、食品安全、假货、平台投诉/曝光威胁
- high    ：已超时未处理、买家情绪激烈、金额较大（>500）
- normal  ：常规售后
- low     ：咨询性质

输出 JSON：
{{"ticket_type": "...", "urgency": "...", "reason": "一句话依据"}}

只输出 JSON。"""


RISK_PROMPT = """评估这条售后申请的风险（是否存在恶意退款 / 异常行为）。

【买家描述】
{ticket_text}
【订单与历史】
{order_context}
【风控规则命中情况（系统预计算）】
{rule_hits}

【评估要求】
1. 高风险信号：近 90 天退款次数 ≥ {refund_threshold}、同一买家多单同款退款、
   申请时间接近签收后立即发起、地址异常（转运仓/虚拟号）、历史纠纷记录
2. 低风险信号：首单、金额小、描述与物流轨迹一致、主动提供凭证
3. risk_score：0~30 可自动处理；31~60 需人工审批；61~100 升级主管
4. reasons 必须写清「哪条规则命中、依据是什么数据」

输出 JSON：
{{"risk_score": 0-100, "reasons": ["..."], "action": "auto|approve_needed|escalate"}}

只输出 JSON。"""


RESOLUTION_PROMPT = """给出处置方案。

【工单类型】
{ticket_type}（紧急度 {urgency}）
【买家描述】
{ticket_text}
【订单信息】
{order_brief}
【适用政策条款】
{policy}
【风控结论】
risk_score={risk_score}，{risk_reasons}

【处置原则】
1. 优先按政策明文执行；政策没有覆盖的，按「店铺损失最小 + 买家体验可接受」权衡
2. 责任在商家（发错/破损/质量问题）→ 主动承担运费，可用补发/退款/补偿券
3. 责任在买家（不想要了/拍错）→ 按七天无理由，运费按政策
4. 责任不清 → 要求买家提供凭证，先给临时方案，不要一次性承诺
5. 任何方案都必须写明依据（引用条款原文或说明「政策未覆盖，按惯例」）

【可选 resolution】
refund_only / return_refund / exchange / reship / coupon / reject

输出 JSON：
{{"resolution": "...", "reason": "政策依据", "compensation": "如 10 元无门槛券，没有填 null",
  "note": "给买家看的一段话，不超过 80 字", "confidence": 0.0-1.0}}

只输出 JSON。"""


BUYER_REPLY_PROMPT = """把处置结果写成给买家看的回复。

【处置方案】
{resolution}
【依据说明】
{reason}
【补偿】
{compensation}
【买家诉求】
{ticket_text}

要求：
1. 第一句直接给结论（同意退款 / 需要您寄回 / 我们补发）
2. 第二句给操作指引（点哪里、寄回地址、多久到账）
3. 有补偿就明确说清金额与使用门槛
4. 不要出现「根据政策第 X 条」这种内部表述，要说人话
5. 不超过 120 字，语气平和，不卑不亢"""


ESCALATE_PROMPT = """这条工单需要升级给主管，请写一段升级说明。

【工单】
{ticket_text}
【风险】
{risk_reasons}
【AI 建议方案】
{resolution}

要求：
1. 说明为什么 AI 不能直接处理（金额/风险/政策空白）
2. 给出 2 个可选方案及各自代价
3. 不超过 100 字"""


# ── 政策检索 query 模板 ──────────────────────────────────────────
POLICY_QUERY_MAP = {
    "refund_only":   "仅退款 未发货 少件 政策 时效 条件",
    "return_refund": "七天无理由退货 运费承担 商品完好 标准",
    "exchange":      "换货 流程 运费 时效 尺码 发错货",
    "logistics":     "物流异常 揽收停滞 丢件 赔付标准 补发",
    "quality":       "质量问题 赔付 退一赔三 检测 举证责任",
    "other":         "售后 通用规则 争议处理 平台介入",
}
