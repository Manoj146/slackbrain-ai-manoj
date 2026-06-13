import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.logging import setup_logging
from app.core.database import engine
from app.core.exceptions import register_exception_handlers
from app.api.router import api_router
from app.models.base import Base

# Set up logging
logger = setup_logging()

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle event handler for application startup and shutdown."""
    logger.info("Initializing Intelligent Slack Knowledge Base application lifespan...")
    
    # Check Database connection and auto-create tables if using SQLite
    db_url = settings.get_database_url
    if "sqlite" in db_url:
        logger.info("Local SQLite database detected. Auto-creating database tables...")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("SQLite database tables created successfully.")
    else:
        logger.info("Production PostgreSQL database configured. Ensure migrations have been run using Alembic.")
        # Perform a quick connection check
        from sqlalchemy import text
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            logger.info("Database connection validated successfully.")
        except Exception as e:
            logger.error(f"Database connection validation failed: {str(e)}")
            
    yield
    
    # Shutdown logic
    logger.info("Shutting down application engine...")
    await engine.dispose()
    logger.info("Application shutdown complete.")


# Instantiate FastAPI application
app = FastAPI(
    title="Intelligent Slack Knowledge Base",
    description="An AI-powered knowledge management system built inside Slack.",
    version="1.0.0",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register custom exception handlers
register_exception_handlers(app)

# Include main API router
app.include_router(api_router, prefix="/api/v1")

@app.get("/", tags=["System Status"])
async def root_index():
    """System status check route."""
    return {
        "status": "online",
        "service": "Intelligent Slack Knowledge Base",
        "docs_url": "/docs",
        "openrouter_model": settings.OPENROUTER_MODEL,
        "database_dialect": engine.dialect.name
    }
