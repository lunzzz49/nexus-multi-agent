# scripts/make_sample_docx.py
#
# 生成一份可用于「上架合规审核」测试的商品资料包（.docx）。
#
# 格式约定（与 backend/agents/listing_review/nodes.py 的解析器一致）：
#     每个商品以「商品N」开头
#     下面用「标题：」「详情：」「参数：」「资质：」四行给出字段
#
# 用法：
#     python scripts/make_sample_docx.py
#     python scripts/make_sample_docx.py --out samples/listing_sample.docx

import argparse
import os

from docx import Document
from docx.shared import Pt


PRODUCTS = [
    {
        "no": 1,
        "title": "云栖护眼台灯 国AA级 全网最低价 绝对无频闪 保护视力第一品牌",
        "detail": "本款台灯采用国AA级照度标准，Ra95 高显色，无可视频闪。适合学生写作业、办公阅读。"
                  "产品通过 CCC 认证，认证编号 2023010101XXXX。灯珠寿命 30000 小时，"
                  "支持 3000K~5000K 色温无级调节，触控调光。",
        "params": "照度：国AA级；功率：12W；色温：3000K~5000K；显色指数：Ra95；认证：CCC 2023010101XXXX",
        "certs": "CCC 认证证书（有效期至 2028-06）",
    },
    {
        "no": 2,
        "title": "云栖 恒温电热水壶 1.7L 大容量 304不锈钢 6档控温",
        "detail": "1.7L 大容量，一次烧水够全家喝。304 不锈钢内胆，1800W 大功率快速沸腾。"
                  "6 档温度可选（45/55/65/75/85/100℃），冲奶泡茶都合适。双层防烫壶身，干烧自动断电。",
        "params": "容量：1.7L；内胆：304 不锈钢；功率：1800W；温控：6 档",
        "certs": "CCC 认证证书编号 2022010102XXXX（资料未提供有效期页）",
    },
    {
        "no": 3,
        "title": "云栖 316不锈钢保温杯 500ml 长效保温 送礼首选",
        "detail": "316 医用级不锈钢内胆，12 小时保温 65℃ 以上。320g 轻量杯身，通勤携带无负担。"
                  "杯盖三重卡扣 + 硅胶密封圈，倒置不漏。",
        "params": "容量：500ml；内胆：316 不锈钢；保温：12 小时 ≥65℃；重量：320g",
        "certs": "食品接触材料检测报告（GB 4806.9-2016，报告编号 JC2025-0871）",
    },
]


def build(out_path: str) -> None:
    doc = Document()

    style = doc.styles["Normal"]
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(10.5)

    doc.add_heading("云栖优选旗舰店 · 商品上架资料包", level=1)
    doc.add_paragraph("提交说明：本文件用于平台合规审核，请如实填写标题、详情、参数与资质信息。")

    for p in PRODUCTS:
        doc.add_heading(f"商品{p['no']}", level=2)
        doc.add_paragraph(f"标题：{p['title']}")
        doc.add_paragraph(f"详情：{p['detail']}")
        doc.add_paragraph(f"参数：{p['params']}")
        doc.add_paragraph(f"资质：{p['certs']}")

    # 表格形式补充参数，验证解析器对表格的容错
    doc.add_heading("附：关键参数对照表", level=2)
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    header = table.rows[0].cells
    header[0].text = "商品"
    header[1].text = "关键参数"
    header[2].text = "凭证状态"
    for p in PRODUCTS:
        row = table.add_row().cells
        row[0].text = f"商品{p['no']}"
        row[1].text = p["params"]
        row[2].text = p["certs"]

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    doc.save(out_path)
    print(f"✅ 已生成：{out_path}")
    print(f"   包含 {len(PRODUCTS)} 个商品，其中商品1 的标题含多处违禁词，可用于验证拦截效果")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="samples/listing_sample.docx")
    args = parser.parse_args()
    build(args.out)
