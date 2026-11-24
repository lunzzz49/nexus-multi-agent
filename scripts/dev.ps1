# scripts/dev.ps1
#
# EcomAgent 本地开发一键脚本（Windows PowerShell）
#
# 用法：
#   .\scripts\dev.ps1 infra      # 启动 PostgreSQL / Milvus / MinIO
#   .\scripts\dev.ps1 init       # 首次初始化（建 Collection + 演示数据）
#   .\scripts\dev.ps1 kb         # 导入知识库（商品手册 + 售后政策）
#   .\scripts\dev.ps1 check      # 环境自检（表 / 模型 / 六个 Agent 图）
#   .\scripts\dev.ps1 backend    # 启动后端 :8000
#   .\scripts\dev.ps1 frontend   # 启动前端 :3000
#   .\scripts\dev.ps1 all        # 依次执行 infra → check → backend
#
# 说明：
#   - 环境名默认 ecom_agent，可用 -EnvName 覆盖
#   - 脚本只做编排，不修改任何文件；init / kb 可重复执行（幂等）

param(
    [Parameter(Position = 0)]
    [ValidateSet('infra', 'init', 'kb', 'check', 'backend', 'frontend', 'all')]
    [string]$Step = 'all',

    [string]$EnvName = 'ecom_agent'
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "    OK  $msg" -ForegroundColor Green }
function Write-Warn2($msg) { Write-Host "    !!  $msg" -ForegroundColor Yellow }

# ── 定位 Python（conda 环境）────────────────────────────────
function Get-EnvPython {
    $candidates = @(
        "D:\Tools\Anaconda3\envs\$EnvName\python.exe",
        (Join-Path $env:USERPROFILE "anaconda3\envs\$EnvName\python.exe"),
        (Join-Path $env:USERPROFILE "miniconda3\envs\$EnvName\python.exe"),
        "C:\ProgramData\anaconda3\envs\$EnvName\python.exe"
    )
    foreach ($p in $candidates) {
        if (Test-Path $p) { return $p }
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) {
        Write-Warn2 "未找到 conda 环境 '$EnvName'，回退到 PATH 中的 python"
        return $onPath.Source
    }
    throw "未找到 python：请先执行 conda create -n $EnvName python=3.11 -y"
}

# ── 等待 TCP 端口就绪 ───────────────────────────────────────
function Wait-Port([int]$Port, [string]$Name, [int]$TimeoutSec = 180) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-NetConnection -ComputerName 127.0.0.1 -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue) {
            Write-Ok "$Name :$Port 就绪"
            return $true
        }
        Start-Sleep -Seconds 3
    }
    Write-Warn2 "$Name :$Port 超时未就绪"
    return $false
}

# ── 基础设施 ────────────────────────────────────────────────
function Start-Infra {
    Write-Step "启动基础设施（PostgreSQL / Milvus / MinIO）"

    docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Warn2 "Docker 守护进程未运行，请先打开 Docker Desktop 后重试"
        throw "docker daemon unavailable"
    }

    docker compose --env-file .env.local up -d postgres etcd minio milvus
    if ($LASTEXITCODE -ne 0) { throw "docker compose up 失败" }

    Wait-Port 5433 "PostgreSQL" | Out-Null
    Wait-Port 9002 "MinIO" | Out-Null
    Wait-Port 19531 "Milvus" | Out-Null
}

# ── 首次初始化 ──────────────────────────────────────────────
function Invoke-Init {
    $py = Get-EnvPython
    Write-Step "初始化 Milvus Collection"
    & $py scripts\init_milvus.py

    Write-Step "写入演示数据（店铺 / 账号 / 商品 / 工单）"
    & $py scripts\seed_data.py
}

# ── 知识库 ──────────────────────────────────────────────────
function Invoke-Kb {
    $py = Get-EnvPython
    Write-Step "导入知识库"

    # 取第一个店铺 ID 作为落库归属
    $shopId = & $py -c @"
import asyncio, sys
sys.path.insert(0, '.')
from sqlalchemy import text
from backend.dependencies import AsyncSessionLocal
async def main():
    async with AsyncSessionLocal() as db:
        row = (await db.execute(text('SELECT id FROM shops ORDER BY created_at LIMIT 1'))).fetchone()
        print(row[0] if row else '')
asyncio.run(main())
"@
    $shopId = ($shopId | Select-Object -Last 1).Trim()
    if (-not $shopId) { Write-Warn2 "未找到店铺，请先执行 dev.ps1 init"; return }

    & $py scripts\build_knowledge_base.py --file samples\goods.md  --shop_id $shopId --doc_type goods
    & $py scripts\build_knowledge_base.py --file samples\policy.md --shop_id $shopId --doc_type policy
}

# ── 自检 ────────────────────────────────────────────────────
function Invoke-Check {
    $py = Get-EnvPython
    Write-Step "环境自检"
    & $py scripts\verify_env.py
}

# ── 后端 ────────────────────────────────────────────────────
function Start-Backend {
    $py = Get-EnvPython
    Write-Step "启动后端 http://localhost:8090  (Ctrl+C 停止)"
    Write-Host "    首次启动会加载 BGE-M3 / Reranker / MiniLM，约 30~90 秒" -ForegroundColor DarkGray
    & $py -m uvicorn backend.main:app --host 0.0.0.0 --port 8090
}

# ── 前端 ────────────────────────────────────────────────────
function Start-Frontend {
    Write-Step "启动前端 http://localhost:3000  (Ctrl+C 停止)"
    Push-Location frontend
    try {
        if (-not (Test-Path node_modules)) {
            Write-Warn2 "node_modules 缺失，先执行 npm install"
            npm install
        }
        npm run dev
    } finally {
        Pop-Location
    }
}

switch ($Step) {
    'infra'    { Start-Infra }
    'init'     { Invoke-Init }
    'kb'       { Invoke-Kb }
    'check'    { Invoke-Check }
    'backend'  { Start-Backend }
    'frontend' { Start-Frontend }
    'all' {
        Start-Infra
        Invoke-Check
        Start-Backend
    }
}
