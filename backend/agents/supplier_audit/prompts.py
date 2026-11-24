# backend/agents/supplier_audit/prompts.py
#
# 供应商准入资质评估 Agent 的提示词。
# 六维：主体资质 / 生产许可 / 质检合规 / 供货能力 / 价格竞争力 / 售后承诺。

EXTRACT_PROMPT = """从下面的供应商资料中抽取结构化信息。资料可能是营业执照、生产许可证、质检报告、报价单、产能说明的混合体。

【资料原文】
{text}

【抽取要求】
1. 只抽取原文中明确写出的信息，没有写的字段填 null，不要推测
2. 证照类字段注意有效期，过期要如实反映
3. 检测报告要记录：报告编号、检测机构、检测项目、结论

输出 JSON：
{{"supplier_name": "...",
  "business_license": {{"credit_code": "...", "legal_person": "...", "registered_capital": "...",
                        "established_at": "...", "scope": "...", "valid_until": "..."}},
  "production_license": {{"number": "...", "category": "...", "valid_until": "..."}},
  "quality_reports": [{{"report_no": "...", "lab": "...", "items": ["..."], "conclusion": "...",
                        "issued_at": "..."}}],
  "capacity": {{"monthly_output": "...", "lead_time_days": "...", "stock": "..."}},
  "pricing": [{{"sku": "...", "price": "...", "moq": "..."}}],
  "after_sales": {{"return_policy": "...", "compensation": "...", "response_hours": "..."}},
  "missing_documents": ["资料中完全没提到的必备文件"]}}

只输出 JSON。"""


DIMENSION_PROMPT = """请评估供应商在「{dim_name}」这一维度的表现。

【维度说明】
{dim_desc}

【供应商结构化资料】
{structured}

【评分标准】
90~100：材料齐全、指标优秀、可直接合作
75~89 ：材料齐全、指标达标，有轻微不足
60~74 ：关键材料存在缺口，需要补充后才能合作
40~59 ：材料明显不足或指标不达标
0~39  ：存在阻断性问题（证照过期/无证生产/质检不合格）

【要求】
1. score 必须是整数，且与 reason 一致
2. evidence 必须引用资料原文；资料缺失时写「资料未提供」
3. 不要因为「资料未提供」就给中间分，缺失就是低分

输出 JSON：
{{"score": 0-100, "reason": "给分依据，2 句以内", "evidence": "原文片段"}}

只输出 JSON。"""


ISSUE_PROMPT = """根据六维评估结果，列出这家供应商必须解决的问题。

【六维得分】
{scores}

【结构化资料】
{structured}

【要求】
1. 按严重程度分级：blocker（不解决就不能合作）/ major（影响合作条款）/ minor（可后续完善）
2. 每条问题必须给出可执行的整改动作，不要写「完善资料」这类空话
3. 最多 8 条，优先列 blocker

输出 JSON：
{{"issues": [{{"level": "blocker|major|minor", "dimension": "维度名",
               "issue": "问题描述", "fix": "整改动作"}}]}}

只输出 JSON。"""


SUMMARY_PROMPT = """请给出这家供应商的准入结论。

【供应商】
{supplier_name}
【加权总分】
{weighted_score}
【六维得分】
{scores}
【问题清单】
{issues}

【结论规则】
- pass（通过）：加权总分 ≥ {pass_line}，且无 blocker
- conditional（条件通过）：加权总分 ≥ {reject_line}，有 blocker 但可在 30 天内补齐
- reject（拒绝）：加权总分 < {reject_line}，或存在无法补救的资质缺失

【要求】
1. headline 一句话说清「能不能合作、为什么」，不超过 40 字
2. conditions 只在 conditional 时填写，写清补齐时限与验收标准
3. next_action 给出具体的下一步（如「要求补充 2024 年后的质检报告」）

输出 JSON：
{{"verdict": "pass|conditional|reject", "weighted_score": 0-100,
  "headline": "...", "conditions": ["..."], "next_action": "..."}}

只输出 JSON。"""


# ── 六维定义（顺序即权重顺序）────────────────────────────────────
DIMENSIONS: list[dict] = [
    {
        "key": "subject", "name": "主体资质", "weight": 20,
        "desc": "营业执照是否有效、经营范围是否覆盖所供品类、注册资本与成立年限是否匹配供货规模",
    },
    {
        "key": "production", "name": "生产许可", "weight": 20,
        "desc": "是否具备生产许可证或品牌授权链完整；代工模式需提供委托加工协议",
    },
    {
        "key": "quality", "name": "质检合规", "weight": 20,
        "desc": "质检报告是否在有效期内、检测机构是否具备资质、检测项是否覆盖国标强制项",
    },
    {
        "key": "capacity", "name": "供货能力", "weight": 15,
        "desc": "月产能、备货深度、交期稳定性是否满足店铺销售预测与大促峰值",
    },
    {
        "key": "price", "name": "价格竞争力", "weight": 15,
        "desc": "报价与同类供应商对比是否有优势，起订量与小批量试单政策是否友好",
    },
    {
        "key": "after_sales", "name": "售后承诺", "weight": 10,
        "desc": "退换货责任划分、质量问题赔付标准、响应时效是否明确可执行",
    },
]
