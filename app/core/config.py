import os
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

class Settings(BaseSettings):
    # Required secrets
    SLACK_BOT_TOKEN: str = Field(..., description="Slack Bot User OAuth Token")
    SLACK_SIGNING_SECRET: str = Field(..., description="Slack App Signing Secret")
    OPENROUTER_API_KEY: str = Field(..., description="OpenRouter API key for LLM calls")
    
    # Optional configs with fallbacks
    OPENROUTER_MODEL: str = Field("google/gemini-2.5-flash", description="Model name for OpenRouter API")
    DATABASE_URL: Optional[str] = Field(None, description="PostgreSQL database URL")
    QDRANT_URL: Optional[str] = Field(None, description="Qdrant cluster or server URL")
    QDRANT_API_KEY: Optional[str] = Field(None, description="Qdrant API key")
    
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    LOG_LEVEL: str = "INFO"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @property
    def get_database_url(self) -> str:
        """Returns the async-compatible database URL."""
        if not self.DATABASE_URL:
            # Fallback to local SQLite DB with async driver
            return "sqlite+aiosqlite:///./slack_knowledge_base.db"
        
        url = self.DATABASE_URL
        # Map standard postgresql:// to asyncpg driver
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        return url

# Instantiate settings
settings = Settings()
