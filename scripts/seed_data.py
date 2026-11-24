# scripts/seed_data.py
#
# 写入演示数据：店铺 / 账号 / 商品 / 订单 / 上架批次 / 陪练场景 / 售后工单 / 营销草稿
#
# 用法：
#     python scripts/seed_data.py            # 幂等写入（已存在则跳过）
#     python scripts/seed_data.py --reset    # 先清空业务表再写入
#
# 账号（密码统一见下方 PASSWORDS）：
#     operator  运营    Operator@123456
#     cs        客服    Cs@123456
#     reviewer  审核    Reviewer@123456
#     admin     管理员  Admin@123456

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from passlib.context import CryptContext
from sqlalchemy import text

from backend.dependencies import AsyncSessionLocal

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

TENANT = "tenant_default"

PASSWORDS = {
    "operator": "Operator@123456",
    "cs": "Cs@123456",
    "reviewer": "Reviewer@123456",
    "admin": "Admin@123456",
}

# ── 固定 UUID（保证幂等）─────────────────────────────────────────
SHOP_1 = "11111111-1111-4111-8111-111111111111"
SHOP_2 = "22222222-2222-4222-8222-222222222222"

USER_OPERATOR = "aaaaaaa1-0000-4000-8000-000000000001"
USER_CS = "aaaaaaa2-0000-4000-8000-000000000002"
USER_REVIEWER = "aaaaaaa3-0000-4000-8000-000000000003"
USER_ADMIN = "aaaaaaa4-0000-4000-8000-000000000004"

PRODUCTS = [
    {
        "id": "bbbbbbb1-0000-4000-8000-000000000001",
        "sku": "YQ-CUP-001",
        "title": "云栖 316不锈钢保温杯 500ml 长效保温",
        "category": "家居日用 > 水具 > 保温杯",
        "brand": "云栖",
        "price": 129.00,
        "cost": 58.00,
        "stock": 820,
        "attrs": {
            "容量": "500ml",
            "材质": "316不锈钢内胆",
            "保温时长": "12小时（95℃→65℃）",
            "重量": "320g",
            "适用": "办公室 / 通勤 / 户外",
            "颜色": "雾灰 / 奶白 / 墨绿",
        },
        "status": "online",
    },
    {
        "id": "bbbbbbb2-0000-4000-8000-000000000002",
        "sku": "YQ-PIL-002",
        "title": "云栖 深睡记忆棉枕 护颈慢回弹",
        "category": "家居日用 > 床品 > 枕头",
        "brand": "云栖",
        "price": 189.00,
        "cost": 82.00,
        "stock": 460,
        "attrs": {
            "尺寸": "60×35×10/12cm",
            "材质": "记忆棉 密度 50D",
            "枕套": "莫代尔可拆洗",
            "适用人群": "颈椎不适 / 侧睡",
            "回弹时间": "3~5 秒",
        },
        "status": "online",
    },
    {
        "id": "bbbbbbb3-0000-4000-8000-000000000003",
        "sku": "YQ-TOW-003",
        "title": "云栖 新疆长绒棉浴巾 70×140 加厚",
        "category": "家居日用 > 家纺 > 浴巾",
        "brand": "云栖",
        "price": 89.00,
        "cost": 36.00,
        "stock": 1200,
        "attrs": {
            "尺寸": "70×140cm",
            "克重": "450g",
            "材质": "100% 新疆长绒棉",
            "工艺": "无捻纱",
            "色牢度": "4 级",
        },
        "status": "online",
    },
    {
        "id": "bbbbbbb4-0000-4000-8000-000000000004",
        "sku": "YQ-LAM-004",
        "title": "云栖 护眼台灯 国AA级 无频闪",
        "category": "家居日用 > 灯具 > 台灯",
        "brand": "云栖",
        "price": 259.00,
        "cost": 132.00,
        "stock": 230,
        "attrs": {
            "照度": "国AA级",
            "色温": "3000K~5000K 可调",
            "显色指数": "Ra95",
            "功率": "12W",
            "认证": "CCC 认证编号 2023010101XXXX",
        },
        "status": "reviewing",
    },
    {
        "id": "bbbbbbb5-0000-4000-8000-000000000005",
        "sku": "YQ-BAG-005",
        "title": "云栖 折叠收纳箱 加厚牛津布",
        "category": "家居日用 > 收纳 > 收纳箱",
        "brand": "云栖",
        "price": 69.00,
        "cost": 27.00,
        "stock": 2000,
        "attrs": {"容量": "66L", "材质": "600D 牛津布", "承重": "20kg", "折叠厚度": "8cm"},
        "status": "online",
    },
    {
        "id": "bbbbbbb6-0000-4000-8000-000000000006",
        "sku": "YQ-KET-006",
        "title": "云栖 恒温电热水壶 1.7L 304内胆",
        "category": "家居日用 > 厨房电器 > 电水壶",
        "brand": "云栖",
        "price": 199.00,
        "cost": 96.00,
        "stock": 340,
        "attrs": {
            "容量": "1.7L",
            "内胆": "304 不锈钢",
            "功率": "1800W",
            "温控": "6 档",
            "认证": "CCC 认证编号 2022010102XXXX",
        },
        "status": "draft",
    },
]

ORDERS = [
    {"id": "ccccccc1-0000-4000-8000-000000000001", "no": "YQ20261101001", "buyer": "buyer_1001",
     "product": PRODUCTS[0]["id"], "sku": PRODUCTS[0]["sku"], "qty": 1, "amount": 129.00,
     "logistics_state": "delivered", "received": True},
    {"id": "ccccccc2-0000-4000-8000-000000000002", "no": "YQ20261102002", "buyer": "buyer_1002",
     "product": PRODUCTS[1]["id"], "sku": PRODUCTS[1]["sku"], "qty": 1, "amount": 189.00,
     "logistics_state": "shipped", "received": False},
    {"id": "ccccccc3-0000-4000-8000-000000000003", "no": "YQ20261103003", "buyer": "buyer_1003",
     "product": PRODUCTS[2]["id"], "sku": PRODUCTS[2]["sku"], "qty": 2, "amount": 178.00,
     "logistics_state": "delivered", "received": True},
    {"id": "ccccccc4-0000-4000-8000-000000000004", "no": "YQ20261104004", "buyer": "buyer_1001",
     "product": PRODUCTS[4]["id"], "sku": PRODUCTS[4]["sku"], "qty": 3, "amount": 207.00,
     "logistics_state": "delivered", "received": True},
    {"id": "ccccccc5-0000-4000-8000-000000000005", "no": "YQ20261105005", "buyer": "buyer_1004",
     "product": PRODUCTS[3]["id"], "sku": PRODUCTS[3]["sku"], "qty": 1, "amount": 259.00,
     "logistics_state": "collecting", "received": False},
    {"id": "ccccccc6-0000-4000-8000-000000000006", "no": "YQ20261106006", "buyer": "buyer_1005",
     "product": PRODUCTS[5]["id"], "sku": PRODUCTS[5]["sku"], "qty": 1, "amount": 199.00,
     "logistics_state": "delivered", "received": True},
]

BATCH_ID = "ddddddd1-0000-4000-8000-000000000001"

LISTING_ITEMS = [
    {"no": 1, "type": "title", "content": "云栖护眼台灯 国AA级 全网最低价 绝对无频闪 保护视力第一品牌",
     "weight": 20, "tag": "YQ-LAM-004"},
    {"no": 2, "type": "detail",
     "content": "本款台灯采用国AA级照度标准，Ra95 高显色，无可视频闪。适合学生写作业、办公阅读。"
                "产品通过 CCC 认证，认证编号 2023010101XXXX。灯珠寿命 30000 小时，"
                "支持 3000K~5000K 色温无级调节，触控调光。",
     "weight": 30, "tag": "YQ-LAM-004"},
    {"no": 3, "type": "attribute",
     "content": "参数：照度 国AA级；功率 12W；色温 3000K~5000K；显色指数 Ra95；认证 CCC 2023010101XXXX\n"
                "凭证：CCC 认证证书（有效期至 2028-06）",
     "weight": 30, "tag": "YQ-LAM-004"},
    {"no": 4, "type": "title", "content": "云栖 恒温电热水壶 1.7L 大容量 304不锈钢 6档控温",
     "weight": 20, "tag": "YQ-KET-006"},
    {"no": 5, "type": "detail",
     "content": "1.7L 大容量，一次烧水够全家喝。304 不锈钢内胆，1800W 大功率快速沸腾。"
                "6 档温度可选（45/55/65/75/85/100℃），冲奶泡茶都合适。双层防烫壶身，"
                "干烧自动断电。",
     "weight": 30, "tag": "YQ-KET-006"},
    {"no": 6, "type": "attribute",
     "content": "参数：容量 1.7L；内胆 304 不锈钢；功率 1800W；温控 6 档\n"
                "凭证：CCC 认证证书编号 2022010102XXXX（资料未提供有效期页）",
     "weight": 30, "tag": "YQ-KET-006"},
]

CHECKPOINTS = {
    2: [
        ("照度等级有明确标注且有检测依据", 10),
        ("无绝对化、无虚假承诺表述", 10),
        ("认证编号可在证书中核验", 10),
    ],
    3: [
        ("参数与凭证一一对应", 15),
        ("认证在有效期内", 15),
    ],
    5: [
        ("功能描述与参数一致", 10),
        ("无绝对化用语", 10),
        ("安全认证信息完整", 10),
    ],
    6: [
        ("参数与凭证一一对应", 15),
        ("凭证有效期可核验", 15),
    ],
}

TRAINING_SCENARIOS = [
    {"id": "eeeeeee1-0000-4000-8000-000000000001", "content": "客户说「别家同款便宜 30 块，你们凭什么贵」",
     "difficulty": "hard", "scene": "high_price", "tags": ["价格异议", "比价"]},
    {"id": "eeeeeee2-0000-4000-8000-000000000002", "content": "客户收到保温杯发现杯盖有划痕，要求退货并赔偿",
     "difficulty": "hard", "scene": "quality_complaint", "tags": ["质量", "赔付"]},
    {"id": "eeeeeee3-0000-4000-8000-000000000003", "content": "客户下单 3 天物流一直显示揽收，要求今天就到",
     "difficulty": "medium", "scene": "logistics", "tags": ["物流", "时效"]},
    {"id": "eeeeeee4-0000-4000-8000-000000000004", "content": "客户问记忆棉枕适合颈椎不好的人吗，怎么选高度",
     "difficulty": "easy", "scene": "general", "tags": ["商品知识", "适配"]},
]

TICKETS = [
    {"id": "fffffff1-0000-4000-8000-000000000001", "order_no": "YQ20261101001", "buyer": "buyer_1001",
     "text": "杯子收到了，杯盖有一道明显划痕，我要退货，运费你们出，另外给我补偿。",
     "type": "quality", "urgency": "high", "status": "open", "risk": 20},
    {"id": "fffffff2-0000-4000-8000-000000000002", "order_no": "YQ20261102002", "buyer": "buyer_1002",
     "text": "下单两天了还没发货，我着急用，今天能不能发出来？不发我就退款了。",
     "type": "logistics", "urgency": "normal", "status": "open", "risk": 5},
    {"id": "fffffff3-0000-4000-8000-000000000003", "order_no": "YQ20261104004", "buyer": "buyer_1001",
     "text": "第三次来退款了，这次是收纳箱颜色和图片不一样，必须退，不然我就去平台投诉。",
     "type": "return_refund", "urgency": "critical", "status": "open", "risk": 65},
]


async def seed(reset: bool = False) -> None:
    async with AsyncSessionLocal() as db:
        if reset:
            for table in [
                "ticket_actions", "tickets", "campaign_drafts", "listing_reviews",
                "listing_submissions", "review_checkpoints", "listing_items", "listing_batches",
                "training_sessions", "training_scenarios", "cs_pending_questions", "cs_sessions",
                "supplier_assessments", "orders", "products", "users", "shops",
            ]:
                await db.execute(text(f"DELETE FROM {table}"))
            await db.commit()
            print("🗑  已清空业务表")

        # ── 店铺 ──────────────────────────────────────────────
        await db.execute(
            text(
                "INSERT INTO shops (id, tenant_id, name, platform, category) "
                "VALUES (:id, :t, :n, :p, :c) ON CONFLICT (id) DO NOTHING"
            ),
            [
                {"id": SHOP_1, "t": TENANT, "n": "云栖优选旗舰店", "p": "tmall", "c": "家居日用"},
                {"id": SHOP_2, "t": TENANT, "n": "栖木生活专营店", "p": "jd", "c": "家纺"},
            ],
        )

        # ── 用户 ──────────────────────────────────────────────
        users = [
            (USER_OPERATOR, "operator", "operator@ecomagent.local", "operator", SHOP_1),
            (USER_CS, "cs", "cs@ecomagent.local", "cs", SHOP_1),
            (USER_REVIEWER, "reviewer", "reviewer@ecomagent.local", "reviewer", SHOP_1),
            (USER_ADMIN, "admin", "admin@ecomagent.local", "admin", SHOP_1),
        ]
        for uid, username, email, role, shop in users:
            await db.execute(
                text(
                    "INSERT INTO users (id, tenant_id, username, email, password_hash, role, shop_id) "
                    "VALUES (:id, :t, :u, :e, :p, :r, :s) ON CONFLICT (tenant_id, email) DO NOTHING"
                ),
                {
                    "id": uid, "t": TENANT, "u": username, "e": email,
                    "p": pwd_context.hash(PASSWORDS[role]), "r": role, "s": shop,
                },
            )

        # ── 商品 ──────────────────────────────────────────────
        for p in PRODUCTS:
            await db.execute(
                text(
                    "INSERT INTO products (id, tenant_id, shop_id, sku_code, title, category_path, "
                    "brand, price, cost, stock, attributes, status) VALUES "
                    "(:id, :t, :s, :sku, :title, :cat, :brand, :price, :cost, :stock, "
                    "CAST(:attrs AS JSONB), :st) ON CONFLICT (tenant_id, sku_code) DO NOTHING"
                ),
                {
                    "id": p["id"], "t": TENANT, "s": SHOP_1, "sku": p["sku"], "title": p["title"],
                    "cat": p["category"], "brand": p["brand"], "price": p["price"], "cost": p["cost"],
                    "stock": p["stock"], "attrs": json.dumps(p["attrs"], ensure_ascii=False),
                    "st": p["status"],
                },
            )

        # ── 订单 ──────────────────────────────────────────────
        for o in ORDERS:
            await db.execute(
                text(
                    "INSERT INTO orders (id, tenant_id, shop_id, order_no, buyer_id, product_id, "
                    "sku_code, quantity, amount, logistics_no, logistics_state, paid_at, received_at) "
                    "VALUES (:id, :t, :s, :no, :buyer, :pid, :sku, :qty, :amt, :lg, :lgs, "
                    "NOW() - INTERVAL '3 days', "
                    "CASE WHEN :recv THEN NOW() - INTERVAL '1 day' ELSE NULL END) "
                    "ON CONFLICT (tenant_id, order_no) DO NOTHING"
                ),
                {
                    "id": o["id"], "t": TENANT, "s": SHOP_1, "no": o["no"], "buyer": o["buyer"],
                    "pid": o["product"], "sku": o["sku"], "qty": o["qty"], "amt": o["amount"],
                    "lg": f"SF{abs(hash(o['no'])) % 10**12:012d}",
                    "lgs": o["logistics_state"],
                    "recv": o["received"],
                },
            )

        # ── 上架批次 + 条目 + 检核点 ──────────────────────────
        await db.execute(
            text(
                "INSERT INTO listing_batches (id, tenant_id, shop_id, title, category_path, created_by) "
                "VALUES (:id, :t, :s, :title, :cat, :by) ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": BATCH_ID, "t": TENANT, "s": SHOP_1,
                "title": "11 月新品上架批次（台灯 / 电水壶）",
                "cat": "家居日用 > 灯具 / 厨房电器", "by": USER_OPERATOR,
            },
        )

        for item in LISTING_ITEMS:
            item_id = f"ddddddd{item['no'] + 1}-0000-4000-8000-00000000000{item['no']}"
            await db.execute(
                text(
                    "INSERT INTO listing_items (id, tenant_id, batch_id, item_no, check_type, "
                    "content, weight, rule_tag) VALUES (:id, :t, :b, :no, :ct, :c, :w, :tag)"
                ),
                {
                    "id": item_id, "t": TENANT, "b": BATCH_ID, "no": item["no"],
                    "ct": item["type"], "c": item["content"], "w": item["weight"], "tag": item["tag"],
                },
            )
            for idx, (desc, weight) in enumerate(CHECKPOINTS.get(item["no"], []), start=1):
                await db.execute(
                    text(
                        "INSERT INTO review_checkpoints (item_id, point_desc, point_weight) "
                        "VALUES (:iid, :d, :w)"
                    ),
                    {"iid": item_id, "d": desc, "w": weight},
                )

        # ── 陪练场景 ──────────────────────────────────────────
        for s in TRAINING_SCENARIOS:
            await db.execute(
                text(
                    "INSERT INTO training_scenarios (id, tenant_id, content, difficulty, tags, scene_type) "
                    "VALUES (:id, :t, :c, :d, CAST(:tags AS JSONB), :st) ON CONFLICT (id) DO NOTHING"
                ),
                {
                    "id": s["id"], "t": TENANT, "c": s["content"], "d": s["difficulty"],
                    "tags": json.dumps(s["tags"], ensure_ascii=False), "st": s["scene"],
                },
            )

        # ── 售后工单 ──────────────────────────────────────────
        order_map = {o["no"]: o for o in ORDERS}
        for t in TICKETS:
            o = order_map.get(t["order_no"], {})
            await db.execute(
                text(
                    "INSERT INTO tickets (id, tenant_id, shop_id, order_id, order_no, buyer_id, "
                    "channel, raw_text, ticket_type, urgency, risk_score, status, assigned_to) "
                    "VALUES (:id, :t, :s, :oid, :no, :buyer, 'chat', :txt, :tt, :ur, :risk, :st, :op) "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {
                    "id": t["id"], "t": TENANT, "s": SHOP_1, "oid": o.get("id"),
                    "no": t["order_no"], "buyer": t["buyer"], "txt": t["text"],
                    "tt": t["type"], "ur": t["urgency"], "risk": t["risk"], "st": t["status"],
                    "op": USER_CS,
                },
            )

        await db.commit()

    print("✅ 演示数据写入完成")
    print(f"   店铺 2 个 / 用户 4 个 / 商品 {len(PRODUCTS)} 个 / 订单 {len(ORDERS)} 个")
    print(f"   上架批次 1 个（{len(LISTING_ITEMS)} 条待审条目）/ 陪练场景 {len(TRAINING_SCENARIOS)} 个")
    print(f"   售后工单 {len(TICKETS)} 个")
    print("\n登录账号：")
    for role, pwd in PASSWORDS.items():
        print(f"   {role:9s} 密码 {pwd}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="先清空业务表")
    args = parser.parse_args()
    asyncio.run(seed(reset=args.reset))
