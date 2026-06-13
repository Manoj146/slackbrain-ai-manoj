import uuid
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.models.conversation import ConversationSession, ConversationMessage

class ConversationRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_session_by_thread_ts(self, thread_ts: str) -> Optional[ConversationSession]:
        """Fetch a conversation session by its Slack thread timestamp, loading messages."""
        result = await self.db.execute(
            select(ConversationSession)
            .where(ConversationSession.slack_thread_ts == thread_ts)
            .options(selectinload(ConversationSession.messages))
        )
        return result.scalar_one_or_none()

    async def create_session(
        self,
        channel_id: str,
        thread_ts: str,
        user_id: str,
        scope: str = "personal"
    ) -> ConversationSession:
        """Create a new conversation session associated with a Slack thread."""
        session = ConversationSession(
            slack_channel_id=channel_id,
            slack_thread_ts=thread_ts,
            user_id=user_id,
            scope=scope
        )
        self.db.add(session)
        await self.db.commit()
        await self.db.refresh(session)
        return session

    async def get_or_create_session(
        self,
        channel_id: str,
        thread_ts: str,
        user_id: str,
        scope: str = "personal"
    ) -> ConversationSession:
        """Get an existing session for a thread, or create a new one."""
        session = await self.get_session_by_thread_ts(thread_ts)
        if not session:
            session = await self.create_session(channel_id, thread_ts, user_id, scope)
        return session

    async def add_message(self, session_id: uuid.UUID, role: str, content: str) -> ConversationMessage:
        """Append a new user or assistant message to a session."""
        msg = ConversationMessage(
            session_id=session_id,
            role=role,
            content=content
        )
        self.db.add(msg)
        await self.db.commit()
        await self.db.refresh(msg)
        return msg

    async def get_session_messages(self, session_id: uuid.UUID, limit: int = 10) -> List[ConversationMessage]:
        """Get the latest message history for a session."""
        result = await self.db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.session_id == session_id)
            .order_by(ConversationMessage.created_at.desc())
            .limit(limit)
        )
        messages = list(result.scalars().all())
        messages.reverse()  # Order chronologically
        return messages
