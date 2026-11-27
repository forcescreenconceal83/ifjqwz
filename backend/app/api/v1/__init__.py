# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from fastapi import APIRouter

from app.api.v1 import analysis, auth, health, market_data, news, system, webhooks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(system.router)
api_router.include_router(market_data.router)
api_router.include_router(webhooks.router)
api_router.include_router(analysis.router)
api_router.include_router(news.router)
