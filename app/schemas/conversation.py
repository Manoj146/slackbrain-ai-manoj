from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime
import uuid

class MessageBase(BaseModel):
    role: str = Field(..., description="Role of the sender: user or assistant")
    content: str = Field(..., description="Content text of the message")

class MessageCreate(MessageBase):
    session_id: uuid.UUID

class MessageResponse(MessageBase):
    id: uuid.UUID
    created_at: datetime

    class Config:
        from_attributes = True

class SessionBase(BaseModel):
    slack_channel_id: str
    slack_thread_ts: str
    user_id: str
    scope: str = "personal"

class SessionCreate(SessionBase):
    pass

class SessionResponse(SessionBase):
    id: uuid.UUID
    created_at: datetime
    messages: List[MessageResponse] = Field(default_factory=list)

    class Config:
        from_attributes = True
