import uuid
from datetime import datetime, UTC
from typing import List, Optional
from sqlalchemy import String, ForeignKey, DateTime, JSON, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from app.models.base import Base

# Workaround to handle UUID columns nicely on both SQLite and PostgreSQL
UUID_TYPE = UUID(as_uuid=True)

class Document(Base):
    __tablename__ = "documents"

    # UUID Primary Key
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)  # pdf, docx, url, text, slack_thread
    source_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    
    # Scoped Knowledge Layers: 'personal', 'team', 'org'
    scope: Mapped[str] = mapped_column(String(20), default="personal", nullable=False)
    
    # Ownership
    owner_id: Mapped[str] = mapped_column(String(50), ForeignKey("users.slack_user_id"), nullable=False)
    team_id: Mapped[str] = mapped_column(String(50), nullable=False) # Slack team id
    
    # Content storage
    file_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    
    # Auto-tagging & Organisation (Stores a list of tags like ["HR", "Onboarding"])
    tags: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list, nullable=True)
    
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    # Relationships
    owner = relationship("User", back_populates="documents")

    def __repr__(self) -> str:
        return f"<Document id={self.id} title={self.title} scope={self.scope}>"
