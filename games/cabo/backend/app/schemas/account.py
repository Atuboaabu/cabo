import uuid
from datetime import datetime
from pydantic import BaseModel

class UserAccountResponse(BaseModel):
    id: uuid.UUID
    username: str
    created_at: datetime
