"""Version 1 API router."""

from fastapi import APIRouter

from app.api.v1.health import router as health_router
from app.api.v1.knowledge import router as knowledge_router
from app.api.v1.mcp import router as mcp_router
from app.api.v1.service_desk import router as service_desk_router

router = APIRouter()
router.include_router(health_router)
router.include_router(service_desk_router)
router.include_router(knowledge_router)
router.include_router(mcp_router)
