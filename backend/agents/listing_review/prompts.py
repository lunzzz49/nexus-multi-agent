# backend/agents/listing_review/prompts.py
#
# 商品上架合规审核 Agent 的提示词。
# 三轨并行：标题文案轨 / 详情页文案轨 / 参数资质一致性轨。
# 所有轨道的输出都要求给出「命中位置原文」，便于人工复核时快速定位。

TITLE_TRACK_PROMPT = """你是电商平台的商品标题合规审核员，请审核下面这条商品标题。

【商品标题】
{title}

【类目】
{category}

【平台违禁规则片段】
{rules}

【审核标准】
1. 极限词：最、第一、顶级、国家级、绝无仅有、100%、永久、万能 等
2. 虚假承诺：立即见效、根治、无毒无害、终身保修（无凭证时）
3. 类目错放：标题出现与该类目无关的品牌/品类词
4. 关键词堆砌：同一关键词重复 3 次以上、无关品牌词蹭流量
5. 资质暗示：出现「医用」「药」「治疗」等需要特殊资质的表述

输出 JSON：
{{"risk_score": 0-100 的整数，越高越危险,
  "violations": [{{"word": "命中的词", "type": "极限词|虚假承诺|类目错放|堆砌|资质暗示",
                   "suggestion": "改成什么"}}],
  "comment": "一句话结论"}}

只输出 JSON，不要解释。"""


DETAIL_TRACK_PROMPT = """你是电商平台的详情页文案审核员，请按检核点逐条判定。

【商品条目】
{item_no}. {content}

【检核点清单】
{checkpoints}

【平台规则片段】
{rules}

【判定要求】
1. 逐个检核点判断是否通过：通过填 evidence（资料中支撑它的原文），不通过填 fix_suggestion（具体改法）
2. 不要凭常识补充资料里没有的内容
3. risk_score 按「未通过检核点的权重占比 × 100」计算
4. confidence 表示你对本次判定的把握，资料残缺时给低分

输出 JSON：
{{"item_id": "{item_id}",
  "risk_score": 0-100,
  "confidence": 0.0-1.0,
  "point_results": [{{"point_id": "...", "point_desc": "...", "point_weight": 10,
                      "passed": true/false, "evidence": "...", "fix_suggestion": "..."}}],
  "overall_comment": "一句话结论"}}

只输出 JSON。"""


ATTRIBUTE_TRACK_PROMPT = """你是商品参数与资质一致性审核员，请核对下面这组参数声明是否自洽、是否有凭证。

【商品条目】
{item_no}. {content}

【声明参数】
{attributes}

【已有凭证】
{qualifications}

【核对要求】
1. 参数之间是否矛盾（如标称「纯棉」但成分写「聚酯纤维 65%」）
2. 参数是否缺少必填项（如电器缺额定功率、食品缺保质期）
3. 声明是否有凭证支撑（如宣称「食品级」但无检测报告编号）
4. 数值单位是否规范（如重量写成「500」没有单位）

输出 JSON：
{{"risk_score": 0-100,
  "confidence": 0.0-1.0,
  "issues": [{{"field": "参数名", "problem": "矛盾|缺失|无凭证|单位不规范",
               "detail": "具体说明", "suggestion": "怎么改"}}],
  "comment": "一句话结论"}}

只输出 JSON。"""


RISK_ANALYSIS_PROMPT = """下面是一批商品上架审核的逐条结果，请做风险归因：找出这家店最高发的违规类型。

【逐条结果】
{results}

【要求】
1. 按风险标签聚合，统计命中次数 / 该标签总条目数
2. 每个风险点给出一条可执行的整改建议（不要写「加强审核」这类空话）
3. overall_summary 不超过 50 字，直接说明这家店最需要先解决的问题

输出 JSON：
{{"risk_points": [{{"tag": "极限词", "hit_count": 5, "total_count": 8,
                    "item_nos": [1,3,5], "suggestion": "标题模板里去掉「最」字，改为「较适合」"}}],
  "overall_summary": "..."}}

只输出 JSON。"""


NOTIFY_OPERATOR_PROMPT = """请给店铺运营写一条审核结果通知，要让人一眼看到「能不能上架、要改什么」。

【提交单号】
{submission_id}
【风险总分】
{risk_score}（0 安全 ~ 100 严重）
【主要风险】
{risk_summary}

要求：
1. 第一句给结论：可直接上架 / 整改后可上架 / 需人工复核
2. 第二段列 2~4 条必须改的点，按优先级排序
3. 全文不超过 120 字，不要客套话"""


REVIEWER_DISPLAY_PROMPT = """请把下面这批审核结果整理成给审核员看的复核清单。

【汇总结果】
{summary}

要求：
1. 按风险分从高到低排序
2. 每条写：条目序号 + 命中规则 + AI 建议 + 需要人工判断的点
3. 明确指出哪些条目 AI 置信度低、必须人工看
"""
