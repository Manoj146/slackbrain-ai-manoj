from typing import AsyncGenerator
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from app.core.config import settings
from app.core.logging import logger

# Retrieve database URL from settings
DATABASE_URL = settings.get_database_url

logger.info(f"Database URL configured. Connection dialect uses async driver.")

# Configure connection parameters based on dialect
connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    # SQLite requires check_same_thread=False for async/multithreaded operations
    connect_args = {"check_same_thread": False}

# Create async engine
engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    connect_args=connect_args,
    pool_pre_ping=True
)

# Async session factory
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency injection yield generator for database sessions."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
