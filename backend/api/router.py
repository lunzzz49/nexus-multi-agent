# backend/api/router.py
# API 路由总入口

from fastapi import APIRouter

from backend.api.v1 import auth, cs_qa, listing, supplier, training, aftersale, campaign, unified_chat

api_router = APIRouter()                              # 总路由

# 把每个子 router 带前缀 + 标签聚合进来
api_router.include_router(auth.router,         prefix="/auth",       tags=["认证"])
api_router.include_router(unified_chat.router, prefix="/chat",       tags=["统一助手"])
api_router.include_router(cs_qa.router,        prefix="/cs-qa",      tags=["智能客服问答"])
api_router.include_router(listing.router,      prefix="/listing",    tags=["上架合规审核"])
api_router.include_router(supplier.router,     prefix="/supplier",   tags=["供应商准入"])
api_router.include_router(training.router,     prefix="/training",   tags=["客服质检与陪练"])
api_router.include_router(aftersale.router,    prefix="/aftersale",  tags=["售后工单处置"])
api_router.include_router(campaign.router,     prefix="/campaign",   tags=["营销文案生成"])
