# EcomAgent — 电商多智能体运营中台

> 面向品牌自营 / 电商代运营团队的 AI 原生运营系统。  
> 基于 **LangChain 1.2.10 + LangGraph 1.0.9 + FastAPI** 构建，核心大模型为 **DeepSeek**。

---

## 项目背景

电商团队每天在重复四类高耗时、低创造性的工作上，另外还有两类长期缺位的能力：

| 场景 | 真实痛点 |
|------|---------|
| 商品上架合规 | 标题极限词、资质过期、参数与详情不符，人工逐条查，被平台下架才发现 |
| 供应商准入 | 营业执照、质检报告、报价单靠人肉看，标准不统一，出问题才追溯 |
| 售前咨询 | 同类问题反复问，客服人力占 GMV 的 3–5%，新人话术不统一 |
| 售后处置 | 退款口径因人而异，恶意退款难识别，赔付无审批留痕 |
| 营销文案（新增） | 标题/详情页/脚本产能不足，关键词覆盖差，写完还要再审一遍违禁词 |
| 客服能力（新增） | 新坐席上岗周期长，缺少可随时陪练并给具体改进的「教练」 |

EcomAgent 把这六件事封装成六个独立 Agent，并把它们串成一条业务闭环：

```
供应商准入 → 商品上架合规 → 营销文案 → 售前咨询 → 售后处置
                    ↑                              ↓
                    └──── 客服话术陪练（能力持续提升）────┘
```

---

## 六大核心 Agent

| Agent | 业务能力 | 节点数 | 核心技术范式 |
|-------|---------|-------|------------|
| **智能客服问答** `cs_qa` | 商品参数 / 物流 / 政策 / 活动咨询 | 10 | 三级分类漏斗 + HyDE + 多路改写 + Hybrid 检索 + Reranker + SSE |
| **商品上架合规审核** `listing_review` | 标题 / 详情 / 参数资质三轨审核 | 9 | 三轨并行 + 风险归因 + HitL 人工复核 |
| **供应商准入评估** `supplier_audit` | 资质材料六维打分与准入结论 | 8 | PDF 解析 + 六维并行评分 + 结论分级 |
| **客服话术陪练** `cs_training` | 四阶段对话演练与能力报告 | 7 | 状态机对话 + 双轨实时评估 |
| **售后工单处置** `aftersale_ticket` | 退款/换货/物流/质量工单闭环 | 9 | 规则+LLM 双路风控 + 政策引用 + HitL 审批执行 |
| **营销文案生成** `campaign_copy` | 标题/详情/脚本/直播话术 | 8 | 卖点挖掘 + 合规前置 + A/B 多版本 |

> 节点数分布 7–10，极差 3，与原参考项目一致；新增的两个 Agent 落在 8–9，没有拉大差距。

六个 Agent 之上由 **Orchestrator 编排层**做意图路由与多 Agent 串联，内置三条 Pipeline：

| Pipeline | 串联链路 | 业务中断条件 |
|----------|---------|-------------|
| `product_launch` | 供应商准入 → 上架合规 → 营销文案 | 供应商结论为 reject 或加权分 < 60 |
| `after_sale_loop` | 客服问答 → 售后工单 | 客服已直接解决（未产生待补充问题） |
| `content_refresh` | 上架合规 → 营销文案 | 上架审核已通过（无需返工） |

---

## 技术栈

| 层面 | 选型 |
|------|------|
| 开发语言 | Python 3.11（严格锁定） |
| Web 框架 | FastAPI + SSE-Starlette |
| Agent 框架 | LangChain 1.2.10 + LangGraph 1.0.9 |
| 主力大模型 | DeepSeek（chat / 结构化输出） |
| 向量数据库 | Milvus（dense + sparse 混合检索） |
| 关系数据库 | PostgreSQL + SQLAlchemy（全异步） |
| 对象存储 | MinIO（生产架构预留，本地模式跳过） |
| 嵌入模型 | BGE-M3（进程内，dense + sparse 双输出） |
| 精排模型 | BGE-Reranker-large（进程内） |
| 意图分类 | MiniLM-L6-v2（进程内微调二分类） |
| 前端 | Vue3 + TypeScript + Element Plus + Pinia |

> BGE-M3、BGE-Reranker、MiniLM **三个本地模型均为进程内调用**，无需单独起服务，启动时随后端进程并行预热。

---

## 系统架构

请求自上而下单向流动：**用户 → 前端 → API → 编排 → 六个 Agent → 公共能力层 → 数据层**。所有 Agent 共用一套模型工厂、检索链与三层容错，不各自持有连接。

📊 **[打开交互式架构图](docs/architecture.html)**（分层、数据流、HitL 中断点、关键设计约束；支持明暗主题、聚焦与导出）

| 层 | 职责 | 关键约束 |
|----|------|---------|
| 前端 | Vue3 + Element Plus，9 个页面 | 只通过 `/api/v1` 访问后端 |
| API | 鉴权、参数校验、上传、后台任务派发 | 不写业务逻辑 |
| 编排 | 意图路由、三条 Pipeline、HitL 恢复 | Agent 之间不直接调用 |
| Agent | 六个独立 LangGraph StateGraph | 单 Agent 可独立运行 |
| 公共能力 | LLM 工厂、检索链、记忆、容错 | 进程内模型，无外部推理服务 |
| 数据 | PostgreSQL / Milvus / MinIO | 上传与解析产物统一落对象存储 |

---

## 环境要求

- Python **3.11**（严格锁定）
- Conda（推荐用于环境隔离）
- Docker & Docker Compose
- DeepSeek API Key

---

## 快速开始

> 本机环境已就绪：conda 环境 `ecom_agent`（Python 3.11）、依赖已装、数据库/向量库容器已起、
> 演示数据与知识库已导入。日常只需 **启动后端 + 前端** 两步，见下方「日常启动」。

### 日常启动（已初始化过）

```powershell
# 后端（:8090，首次会预热三个本地模型，约 30~90 秒）
.\scripts\dev.ps1 backend

# 前端（另开一个窗口，:3000）
.\scripts\dev.ps1 frontend
```

浏览器打开 http://localhost:3000 ，用 `operator / Operator@123456` 登录。

Docker 未启动时先执行 `.\scripts\dev.ps1 infra`，或手动打开 Docker Desktop。

### 从零初始化（换机器时）

```powershell
conda create -n ecom_agent python=3.11 -y
conda activate ecom_agent
pip install -r requirements.txt          # torch 约 203MB，建议配国内镜像源

cp .env.example .env.local               # 填 DB_USER / DB_PASSWORD / DEEPSEEK_API_KEY / JWT_SECRET_KEY
.\scripts\dev.ps1 infra                  # 启动 PostgreSQL / Milvus / MinIO
.\scripts\dev.ps1 init                   # 建 Collection + 演示数据
.\scripts\dev.ps1 kb                     # 导入商品手册与售后政策
.\scripts\dev.ps1 check                  # 自检
```

> **端口说明**：8000 常落在 Windows 保留端口段（7965–8064），绑定会报 WinError 10013，
> 因此后端统一使用 **8090**。若你的机器上 8090 也被占用，改 `.env.local` 的 `APP_PORT`、
> `frontend/.env.local` 的 `VITE_API_BASE_URL`、`frontend/vite.config.ts` 的 proxy target 三处即可。
>
> **依赖锁定的坑**：`datasets` 必须锁 `2.21.0`、`pyarrow` 锁 `16.1.0`。
> 新版 datasets 会拉 pyarrow 并要求 numpy≥2，与锁定的 numpy 1.26.4 冲突，
> 表现为 `import sentence_transformers` 报 "pyarrow requires NumPy 2.0 or newer"。

### 手动启动（不用脚本）

```bash
# 基础设施
docker compose --env-file .env.local up -d postgres etcd minio milvus

# 初始化（仅首次）
python scripts/init_milvus.py
python scripts/seed_data.py

# 知识库
python scripts/build_knowledge_base.py --file samples/goods.md  --shop_id 11111111-1111-4111-8111-111111111111 --doc_type goods
python scripts/build_knowledge_base.py --file samples/policy.md --shop_id 11111111-1111-4111-8111-111111111111 --doc_type policy

# 后端 / 前端
uvicorn backend.main:app --host 0.0.0.0 --port 8090
cd frontend && npm run dev
```

### 7. 启动后端

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8090
```

### 8. 启动前端

```bash
cd frontend
npm install
npm run dev
```

---

## 服务端口

| 服务 | 端口 | 说明 |
|------|------|------|
| FastAPI 后端 | **8090** | REST + SSE，`/docs` 查看 Swagger（8000 常被 Windows 保留段占用） |
| Vue3 前端 | **3000** | 运营 / 客服 / 审核 / 管理员界面 |
| PostgreSQL | **5433** | 宿主机 5432 已占用，隔离到 5433 |
| MinIO API | **9002** | 宿主机 9000 已占用 |
| MinIO 控制台 | **9003** | 对象存储管理 |
| Milvus | **19531** | 宿主机 19530 已占用 |

> 所有连接配置统一从 `.env.local` 读取，**禁止硬编码端口号**。

---

## 测试账号

| 角色 | 用户名 | 密码 | 权限 |
|------|--------|------|------|
| 运营 | `operator` | `Operator@123456` | 提交商品、发起文案、查看工单 |
| 客服 | `cs` | `Cs@123456` | 客服问答、工单处置、话术陪练 |
| 审核 | `reviewer` | `Reviewer@123456` | 上架复核、售后审批、文案确认 |
| 管理员 | `admin` | `Admin@123456` | 全部权限 |

---

## 代码结构

📊 **[打开交互式结构图](docs/structure.html)**（代码组织、分层边界与每个 Agent 的固定四件套）

```
EcomAgent_Pro/
├── backend/
│   ├── api/v1/        路由：auth / chat / cs-qa / listing / supplier / training / aftersale / campaign
│   ├── agents/        六个 StateGraph：cs_qa · listing_review · supplier_audit
│   │                                                  · cs_training · aftersale_ticket · campaign_copy
│   ├── core/          编排 · LLM 工厂 · 检索链 · 记忆 · 三层容错
│   ├── db/            幂等迁移
│   └── mcp/           知识库检索 + Web 搜索两个 MCP Server
├── frontend/src/      views（9 页）· api（7 客户端）· components · stores · router
├── scripts/           建表 · 初始化 · 数据填充 · 知识库导入 · 自检 · 样例生成
├── samples/           知识库语料（商品手册 / 售后政策）
├── docs/              architecture.html · structure.html
├── requirements.txt
├── docker-compose.yml
└── .env.example
```

三条硬约束：

1. 每个 Agent 目录固定四件套 `graph / nodes / state / prompts`，缺一不可
2. `api/v1` 只做鉴权、校验与任务派发，业务逻辑一律落在 Agent 节点里
3. `agents` 之间不互相 import，跨 Agent 协作统一走 Orchestrator 的 Pipeline

---

## Agent 节点拓扑（与原参考项目逐节点对应）

### 智能客服问答（10 节点）

```
START → classify_inquiry
           ├─(CHITCHAT)     → answer_chitchat ─────────────┐
           ├─(CHITCHAT_WEB) → search_external ─────────────┤
           ├─(PRECISE)      → retrieve ────────────────────┤
           ├─(VAGUE)        → hyde_generate → retrieve ────┤
           └─(BROAD)        → query_expand  → retrieve ────┤
retrieve ├─(high)       → answer_with_kb ─────────────────→ save_memory → END
         ├─(low_web)    → search_external → answer_direct → create_pending_question → save_memory
         └─(low_direct) → answer_direct → create_pending_question → save_memory
```

### 商品上架合规审核（9 节点，线性 + HitL）

```
START → parse_listing_doc → load_category_rules → run_three_tracks
      → aggregate_findings → analyze_risk_root → notify_operator
      → reviewer_review（interrupt）→ apply_review_decision
      → publish_listing_status → END
```

### 供应商准入评估（8 节点，线性）

```
START → upload_docs → download_docs → extract_text → extract_structured
      → run_six_dimensions → diagnose_issues → generate_summary → save_assessment → END
```

### 客服话术陪练（7 节点，条件分支）

```
START → load_context → check_stage
                          ├─(finished)→ generate_report → save_report → save_memory → END
                          └─(else)    → evaluate_reply → generate_customer_reply → save_memory → END
```

### 售后工单处置（9 节点，线性 + HitL）

```
START → load_ticket → classify_ticket → load_order_context → retrieve_policy
      → assess_risk → propose_resolution → execute_action（interrupt）
      → notify_buyer → close_ticket → END
```

### 营销文案生成（8 节点，线性 + HitL）

```
START → load_product_profile → analyze_audience → mine_selling_points
      → generate_copy → seo_and_compliance_check → generate_variants
      → human_review（interrupt）→ save_draft → END
```

> 三个 HitL 中断点统一通过 `graph.ainvoke(Command(resume=decision))` 恢复，
> 对应接口：`POST /listing/{id}/review`、`POST /aftersale/{id}/approve`、`POST /campaign/{id}/review`。

---

## 关键接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/v1/auth/login` | 登录，返回 JWT |
| POST | `/api/v1/chat/chat` | 统一入口（自动识别意图） |
| POST | `/api/v1/chat/pipeline` | 跑串联 Pipeline |
| GET | `/api/v1/chat/health` | 六个 Agent 图自检（返回节点数） |
| POST | `/api/v1/cs-qa/ask` | 客服问答 |
| POST | `/api/v1/cs-qa/ask/stream` | 客服问答（SSE） |
| GET | `/api/v1/cs-qa/pending` | 待补充问题队列 |
| POST | `/api/v1/listing/upload` | 上传商品资料包，后台审核 |
| POST | `/api/v1/listing/{id}/review` | 审核员复核（HitL 恢复） |
| POST | `/api/v1/supplier/upload` | 上传供应商材料 |
| POST | `/api/v1/training/start` | 开始陪练 |
| POST | `/api/v1/training/{id}/reply` | 坐席回复一轮 |
| POST | `/api/v1/aftersale/submit` | 提交售后工单 |
| POST | `/api/v1/aftersale/{id}/approve` | 运营审批（HitL 恢复） |
| POST | `/api/v1/campaign/generate` | 生成文案 |
| POST | `/api/v1/campaign/{id}/review` | 运营确认（HitL 恢复） |

---

## 容错机制

系统内置三层兜底，任何情况下用户都能拿到响应：

| 层级 | 触发条件 | 处理方式 |
|------|---------|---------|
| 第一层：自动重试 | 网络抖动 / LLM 超时 | 间隔 1s / 3s 重试，最多 2 次 |
| 第二层：Agent 降级 | 重试后仍失败 | 问答转人工话术 / 审核转人工全检 / 工单转人工跟进 / 评估提示检查材料 / 文案保留现场 |
| 第三层：系统兜底 | 所有降级均失败 | 按 Agent 给出友好提示 + 标记 `system_fallback` |

Agent 内部还有各自的局部降级，例如：

- 六维评分：单维失败给 0 分并标记转人工，不影响其它维度
- 三轨审核：任一轨异常不阻断另外两轨
- 文案生成：违禁词扫描走确定性规则，不依赖模型
- 工单风控：规则分与 LLM 分取最大值，规则保证下限

---

## 常见问题

**Q: 后端启动报 `extra inputs are not permitted`**

`.env.local` 中保留旧字段没问题，`config.py` 已设置 `extra = "ignore"`。

**Q: 数据库连不上 / 表不存在**

确认容器 healthy：`docker compose ps`。若是从旧项目迁移，旧数据卷里没有 `ecomagent` 库，需 `docker compose down -v` 后重启。

**Q: Milvus 连接超时**

确认 etcd 与 milvus-standalone 均已 healthy，且已运行 `python scripts/init_milvus.py`。

**Q: 客服问答总是「保守直答」**

说明知识库没内容或置信度低于 0.75。先运行 `build_knowledge_base.py` 导入商品与政策文档。

**Q: 审核/文案/工单提交后一直「处理中」**

这三类流程会停在 HitL 中断点，需在对应页面点「采纳/通过/审批」才会继续。若超过 15 分钟无响应，检查后端日志中的 interrupt 事件。

**Q: 前端 `npm run build` 报类型错误**

先 `npm install` 确保 `node_modules` 完整；`vue-tsc` 对未使用变量敏感，删除未引用 import 即可。

---

## License

本项目仅供学习与技术演示使用。
