from pydantic import BaseModel


class SessionCreated(BaseModel):
    session_id: str
