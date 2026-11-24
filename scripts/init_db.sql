-- ============================================================
-- EcomAgent PostgreSQL 数据库初始化脚本
-- Docker 启动时自动执行（挂载到 /docker-entrypoint-initdb.d/）
--
-- 业务分区：
--   ① 组织与权限（users / shops）
--   ② 商品主数据（products / orders）
--   ③ 上架合规审核（listing_batches / listing_items / review_checkpoints
--                    / listing_submissions / listing_reviews）
--   ④ 供应商准入（supplier_assessments）
--   ⑤ 客服能力（cs_sessions / cs_pending_questions
--                / training_scenarios / training_sessions）
--   ⑥ 售后处置（tickets / ticket_actions）
--   ⑦ 营销内容（campaign_drafts）
-- ============================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ============================================================
-- ① 组织与权限
-- ============================================================
CREATE TABLE IF NOT EXISTS shops (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    name            VARCHAR(128) NOT NULL,
    platform        VARCHAR(32) NOT NULL DEFAULT 'tmall'
                    CHECK (platform IN ('tmall', 'jd', 'pdd', 'douyin', 'shopify', 'other')),
    category        VARCHAR(64),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_shops_tenant_id ON shops (tenant_id);

CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    username        VARCHAR(64) NOT NULL,
    email           VARCHAR(128) NOT NULL,
    password_hash   VARCHAR(256) NOT NULL,
    -- operator=运营  cs=客服  reviewer=审核/主管  admin=管理员
    role            VARCHAR(16) NOT NULL CHECK (role IN ('operator', 'cs', 'reviewer', 'admin')),
    shop_id         UUID REFERENCES shops(id),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, email)
);
CREATE INDEX idx_users_tenant_id ON users (tenant_id);
CREATE INDEX idx_users_role ON users (role);
CREATE INDEX idx_users_shop_id ON users (shop_id);

-- ============================================================
-- ② 商品主数据
-- ============================================================
CREATE TABLE IF NOT EXISTS products (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    sku_code        VARCHAR(64) NOT NULL,
    title           VARCHAR(512) NOT NULL,
    category_path   VARCHAR(256),
    brand           VARCHAR(128),
    price           NUMERIC(12, 2),
    cost            NUMERIC(12, 2),
    stock           INT NOT NULL DEFAULT 0,
    attributes      JSONB NOT NULL DEFAULT '{}',
    images          JSONB NOT NULL DEFAULT '[]',
    status          VARCHAR(16) NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'reviewing', 'online', 'offline', 'rejected')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, sku_code)
);
CREATE INDEX idx_products_tenant_id ON products (tenant_id);
CREATE INDEX idx_products_shop_id ON products (shop_id);
CREATE INDEX idx_products_status ON products (status);

CREATE TABLE IF NOT EXISTS orders (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    order_no        VARCHAR(64) NOT NULL,
    buyer_id        VARCHAR(64) NOT NULL,
    product_id      UUID REFERENCES products(id),
    sku_code        VARCHAR(64),
    quantity        INT NOT NULL DEFAULT 1,
    amount          NUMERIC(12, 2) NOT NULL DEFAULT 0,
    logistics_no    VARCHAR(64),
    logistics_state VARCHAR(32) DEFAULT 'shipped',
    paid_at         TIMESTAMPTZ,
    received_at     TIMESTAMPTZ,
    snapshot        JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, order_no)
);
CREATE INDEX idx_orders_buyer_id ON orders (buyer_id);
CREATE INDEX idx_orders_shop_id ON orders (shop_id);
CREATE INDEX idx_orders_created_at ON orders (created_at DESC);

-- ============================================================
-- ③ 上架合规审核（对应原「试卷批改」）
-- ============================================================
CREATE TABLE IF NOT EXISTS listing_batches (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    title           VARCHAR(256) NOT NULL,
    category_path   VARCHAR(256),
    description     TEXT,
    due_date        TIMESTAMPTZ,
    created_by      UUID REFERENCES users(id),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_listing_batches_tenant_id ON listing_batches (tenant_id);
CREATE INDEX idx_listing_batches_shop_id ON listing_batches (shop_id);

CREATE TABLE IF NOT EXISTS listing_items (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    batch_id        UUID REFERENCES listing_batches(id) ON DELETE CASCADE,
    item_no         INT NOT NULL,
    check_type      VARCHAR(24) NOT NULL
                    CHECK (check_type IN ('title', 'image', 'attribute', 'qualification', 'detail')),
    content         TEXT NOT NULL,
    expected        TEXT,
    weight          INT NOT NULL DEFAULT 10,
    rule_tag        VARCHAR(128),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_listing_items_batch_id ON listing_items (batch_id);
CREATE INDEX idx_listing_items_rule_tag ON listing_items (rule_tag);

-- 审核检核点（对应原 scoring_points：采分点 → 合规检核点）
CREATE TABLE IF NOT EXISTS review_checkpoints (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    item_id         UUID REFERENCES listing_items(id) ON DELETE CASCADE,
    point_desc      TEXT NOT NULL,
    point_weight    INT NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    confirmed_by    UUID REFERENCES users(id),
    confirmed_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_review_checkpoints_item_id ON review_checkpoints (item_id);

-- 商家提交的审核单（对应原 exam_submissions）
CREATE TABLE IF NOT EXISTS listing_submissions (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    batch_id        UUID REFERENCES listing_batches(id),
    operator_id     UUID REFERENCES users(id),
    source          VARCHAR(16) NOT NULL DEFAULT 'word'
                    CHECK (source IN ('word', 'excel', 'openapi', 'manual')),
    doc_minio_path  VARCHAR(512),
    status          VARCHAR(16) NOT NULL DEFAULT 'submitted'
                    CHECK (status IN ('submitted', 'ai_processing', 'pending_review', 'reviewed', 'published')),
    submitted_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    published_at    TIMESTAMPTZ,
    risk_points         JSONB,
    risk_points_summary TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (batch_id, shop_id)
);
CREATE INDEX idx_listing_submissions_tenant_id ON listing_submissions (tenant_id);
CREATE INDEX idx_listing_submissions_batch_id ON listing_submissions (batch_id);
CREATE INDEX idx_listing_submissions_operator_id ON listing_submissions (operator_id);
CREATE INDEX idx_listing_submissions_status ON listing_submissions (status);

-- 逐条审核结果（对应原 exam_reviews）
CREATE TABLE IF NOT EXISTS listing_reviews (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    submission_id   UUID REFERENCES listing_submissions(id) ON DELETE CASCADE,
    item_id         UUID REFERENCES listing_items(id),
    check_type      VARCHAR(24) NOT NULL,
    rule_tag        VARCHAR(128),
    item_snapshot   TEXT,
    ai_risk_score   INT,
    ai_feedback     TEXT,
    ai_raw_result   JSONB,
    reviewer_score  INT,
    reviewer_comment TEXT,
    final_score     INT,
    needs_review    BOOLEAN NOT NULL DEFAULT FALSE,
    reviewed_by     UUID REFERENCES users(id),
    reviewed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_listing_reviews_submission_id ON listing_reviews (submission_id);
CREATE INDEX idx_listing_reviews_needs_review ON listing_reviews (needs_review);
CREATE INDEX idx_listing_reviews_rule_tag ON listing_reviews (rule_tag);

-- ============================================================
-- ④ 供应商准入（对应原「简历审查」）
-- ============================================================
CREATE TABLE IF NOT EXISTS supplier_assessments (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    operator_id     UUID REFERENCES users(id),
    supplier_name   VARCHAR(256),
    doc_minio_path  VARCHAR(512) NOT NULL,
    structured_data JSONB,
    scores          JSONB,
    issues          JSONB,
    summary         JSONB,
    verdict         VARCHAR(16)
                    CHECK (verdict IN ('pass', 'conditional', 'reject')),
    status          VARCHAR(16) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    error_msg       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_supplier_assessments_tenant_id ON supplier_assessments (tenant_id);
CREATE INDEX idx_supplier_assessments_operator_id ON supplier_assessments (operator_id);
CREATE INDEX idx_supplier_assessments_status ON supplier_assessments (status);

-- ============================================================
-- ⑤ 客服能力（问答 / 陪练）
-- ============================================================
CREATE TABLE IF NOT EXISTS cs_sessions (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    operator_id     UUID REFERENCES users(id),
    thread_id       VARCHAR(128) NOT NULL UNIQUE,
    summary         TEXT,
    summary_version INT NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_cs_sessions_tenant_id ON cs_sessions (tenant_id);
CREATE INDEX idx_cs_sessions_operator_id ON cs_sessions (operator_id);
CREATE INDEX idx_cs_sessions_thread_id ON cs_sessions (thread_id);

-- 待补充问题队列（对应原 knowledge_pending_queue）
CREATE TABLE IF NOT EXISTS cs_pending_questions (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    question        TEXT NOT NULL,
    operator_id     UUID REFERENCES users(id),
    confidence      FLOAT NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'resolved', 'dismissed')),
    resolved_by     UUID REFERENCES users(id),
    resolved_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_cs_pending_questions_tenant_id ON cs_pending_questions (tenant_id);
CREATE INDEX idx_cs_pending_questions_status ON cs_pending_questions (status);

-- 陪练场景题库（对应原 interview_questions）
CREATE TABLE IF NOT EXISTS training_scenarios (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    content         TEXT NOT NULL,
    difficulty      VARCHAR(8) NOT NULL DEFAULT 'medium'
                    CHECK (difficulty IN ('easy', 'medium', 'hard')),
    tags            JSONB NOT NULL DEFAULT '[]',
    scene_type      VARCHAR(128) NOT NULL DEFAULT 'general',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_by      UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_training_scenarios_tenant_id  ON training_scenarios (tenant_id);
CREATE INDEX idx_training_scenarios_scene_type ON training_scenarios (scene_type);
CREATE INDEX idx_training_scenarios_difficulty ON training_scenarios (difficulty);
CREATE INDEX idx_training_scenarios_is_active  ON training_scenarios (is_active);

-- 陪练会话（对应原 interview_sessions）
CREATE TABLE IF NOT EXISTS training_sessions (
    id               UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id        VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    operator_id      UUID REFERENCES users(id),
    session_id       VARCHAR(128) NOT NULL,
    thread_id        VARCHAR(128) NOT NULL UNIQUE,
    scene_type       VARCHAR(128) NOT NULL DEFAULT '',
    product_id       UUID REFERENCES products(id),
    summary          TEXT,
    report           JSONB,
    overall_score    INT,
    status           VARCHAR(16) NOT NULL DEFAULT 'in_progress'
                     CHECK (status IN ('in_progress', 'finished')),
    finished_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_training_sessions_tenant_id  ON training_sessions (tenant_id);
CREATE INDEX idx_training_sessions_operator_id ON training_sessions (operator_id);
CREATE INDEX idx_training_sessions_session_id ON training_sessions (session_id);
CREATE INDEX idx_training_sessions_status     ON training_sessions (status);

-- ============================================================
-- ⑥ 售后处置
-- ============================================================
CREATE TABLE IF NOT EXISTS tickets (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    order_id        UUID REFERENCES orders(id),
    order_no        VARCHAR(64) NOT NULL,
    buyer_id        VARCHAR(64) NOT NULL,
    channel         VARCHAR(16) NOT NULL DEFAULT 'chat'
                    CHECK (channel IN ('chat', 'phone', 'platform', 'email')),
    raw_text        TEXT NOT NULL,
    ticket_type     VARCHAR(24)
                    CHECK (ticket_type IN ('refund_only', 'return_refund', 'exchange',
                                           'logistics', 'quality', 'other')),
    urgency         VARCHAR(8) NOT NULL DEFAULT 'normal'
                    CHECK (urgency IN ('low', 'normal', 'high', 'critical')),
    risk_score      INT,
    risk_reasons    JSONB DEFAULT '[]',
    resolution      VARCHAR(32),
    resolution_note TEXT,
    status          VARCHAR(16) NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'analyzing', 'pending_approval',
                                      'executing', 'resolved', 'escalated', 'closed')),
    assigned_to     UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_tickets_tenant_id ON tickets (tenant_id);
CREATE INDEX idx_tickets_order_no ON tickets (order_no);
CREATE INDEX idx_tickets_buyer_id ON tickets (buyer_id);
CREATE INDEX idx_tickets_status ON tickets (status);
CREATE INDEX idx_tickets_created_at ON tickets (created_at DESC);

-- 处置动作流水（谁在什么时间执行了什么动作）
CREATE TABLE IF NOT EXISTS ticket_actions (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    ticket_id       UUID REFERENCES tickets(id) ON DELETE CASCADE,
    action_type     VARCHAR(32) NOT NULL,
    payload         JSONB NOT NULL DEFAULT '{}',
    executed_by     VARCHAR(32) NOT NULL DEFAULT 'ai'
                    CHECK (executed_by IN ('ai', 'human')),
    approved_by     UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_ticket_actions_ticket_id ON ticket_actions (ticket_id);

-- ============================================================
-- ⑦ 营销内容
-- ============================================================
CREATE TABLE IF NOT EXISTS campaign_drafts (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL DEFAULT 'tenant_default',
    shop_id         UUID REFERENCES shops(id),
    product_id      UUID REFERENCES products(id),
    channel         VARCHAR(24) NOT NULL DEFAULT 'detail_page'
                    CHECK (channel IN ('title', 'detail_page', 'short_video',
                                       'live_script', 'sms', 'feed')),
    audience        VARCHAR(256),
    variants        JSONB NOT NULL DEFAULT '[]',
    selected_variant INT,
    seo_keywords    JSONB NOT NULL DEFAULT '[]',
    compliance_hits JSONB NOT NULL DEFAULT '[]',
    status          VARCHAR(16) NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'pending_review', 'approved', 'published', 'rejected')),
    reviewed_by     UUID REFERENCES users(id),
    reviewed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_campaign_drafts_tenant_id ON campaign_drafts (tenant_id);
CREATE INDEX idx_campaign_drafts_product_id ON campaign_drafts (product_id);
CREATE INDEX idx_campaign_drafts_status ON campaign_drafts (status);

-- ============================================================
-- 自动更新 updated_at 触发器
-- ============================================================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'shops', 'users', 'products', 'orders',
        'listing_batches', 'listing_submissions', 'listing_reviews',
        'supplier_assessments', 'cs_sessions',
        'training_scenarios', 'training_sessions',
        'tickets', 'campaign_drafts'
    ]
    LOOP
        EXECUTE format('
            CREATE TRIGGER trg_%s_updated_at
            BEFORE UPDATE ON %s
            FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
        ', t, t);
    END LOOP;
END;
$$;
