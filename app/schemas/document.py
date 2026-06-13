from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime
import uuid

class DocumentBase(BaseModel):
    title: str = Field(..., max_length=255)
    content_type: str = Field(..., max_length=50)
    source_url: Optional[str] = None
    scope: str = Field("personal", max_length=20)
    tags: List[str] = Field(default_factory=list)

class DocumentCreate(DocumentBase):
    owner_id: str
    team_id: str
    file_path: Optional[str] = None
    summary: Optional[str] = None

class DocumentResponse(DocumentBase):
    id: uuid.UUID
    owner_id: str
    team_id: str
    summary: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True
        
class DocumentSearchQuery(BaseModel):
    query: str
    limit: Optional[int] = 5
