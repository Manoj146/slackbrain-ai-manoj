from fastapi import APIRouter
from app.api.slack_router import router as slack_router
from app.api.admin_router import router as admin_router

api_router = APIRouter()

# Slack routes under /slack
api_router.include_router(slack_router, prefix="/slack", tags=["Slack Integration"])

# Admin routes under /admin
api_router.include_router(admin_router, prefix="/admin", tags=["Admin Management"])
