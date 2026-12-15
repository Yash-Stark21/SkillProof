"""Top-level v1 router."""

from fastapi import APIRouter

from app.api.v1.routes import auth, context_sources, health, jobs, reports, scans

api_router = APIRouter()
api_router.include_router(health.router, prefix="/health", tags=["health"])
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(scans.router, prefix="/scans", tags=["scans"])
api_router.include_router(
    jobs.router,
    prefix="/job-descriptions",
    tags=["job-descriptions"],
)
api_router.include_router(context_sources.router, tags=["context-imports"])
api_router.include_router(reports.router, prefix="/reports", tags=["reports"])
