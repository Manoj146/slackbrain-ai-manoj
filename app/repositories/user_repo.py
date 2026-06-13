from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models.user import User

class UserRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_slack_id(self, slack_user_id: str) -> Optional[User]:
        """Fetch a user by their Slack User ID."""
        result = await self.db.execute(
            select(User).where(User.slack_user_id == slack_user_id)
        )
        return result.scalar_one_or_none()

    async def create(self, slack_user_id: str, slack_team_id: str, name: Optional[str] = None) -> User:
        """Create a new user entry."""
        user = User(
            slack_user_id=slack_user_id,
            slack_team_id=slack_team_id,
            name=name
        )
        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def get_or_create(self, slack_user_id: str, slack_team_id: str, name: Optional[str] = None) -> User:
        """Get an existing user or create it if not found."""
        user = await self.get_by_slack_id(slack_user_id)
        if not user:
            user = await self.create(slack_user_id, slack_team_id, name)
        elif name and user.name != name:
            user.name = name
            self.db.add(user)
            await self.db.commit()
            await self.db.refresh(user)
        return user
