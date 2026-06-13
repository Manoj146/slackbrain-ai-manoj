import uuid
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, and_
from app.models.document import Document

class DocumentRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, document_id: uuid.UUID) -> Optional[Document]:
        """Fetch a document by its unique UUID ID."""
        result = await self.db.execute(
            select(Document).where(Document.id == document_id)
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        title: str,
        content_type: str,
        owner_id: str,
        team_id: str,
        source_url: Optional[str] = None,
        scope: str = "personal",
        file_path: Optional[str] = None,
        summary: Optional[str] = None,
        tags: Optional[List[str]] = None
    ) -> Document:
        """Create a new document database entry."""
        doc = Document(
            title=title,
            content_type=content_type,
            owner_id=owner_id,
            team_id=team_id,
            source_url=source_url,
            scope=scope,
            file_path=file_path,
            summary=summary,
            tags=tags or []
        )
        self.db.add(doc)
        await self.db.commit()
        await self.db.refresh(doc)
        return doc

    async def update_scope(self, document_id: uuid.UUID, scope: str) -> Optional[Document]:
        """Update a document's visibility scope."""
        doc = await self.get_by_id(document_id)
        if doc:
            doc.scope = scope
            self.db.add(doc)
            await self.db.commit()
            await self.db.refresh(doc)
        return doc

    async def update_summary(self, document_id: uuid.UUID, summary: str) -> Optional[Document]:
        """Update a document's summary cache."""
        doc = await self.get_by_id(document_id)
        if doc:
            doc.summary = summary
            self.db.add(doc)
            await self.db.commit()
            await self.db.refresh(doc)
        return doc

    async def get_visible_documents(self, owner_id: str, team_id: str) -> List[Document]:
        """
        Get all documents accessible by the specific user.
        Visibility rules:
        - Organization-wide ('org') documents are visible to all users.
        - Team-level ('team') documents are visible only to users on the same Slack team.
        - Personal ('personal') documents are visible only to the owning user.
        """
        stmt = select(Document).where(
            or_(
                Document.scope == "org",
                and_(Document.scope == "team", Document.team_id == team_id),
                and_(Document.scope == "personal", Document.owner_id == owner_id)
            )
        ).order_by(Document.created_at.desc())
        
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def delete(self, document_id: uuid.UUID) -> bool:
        """Delete a document by ID."""
        doc = await self.get_by_id(document_id)
        if doc:
            await self.db.delete(doc)
            await self.db.commit()
            return True
        return False
