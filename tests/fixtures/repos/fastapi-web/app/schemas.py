from pydantic import BaseModel


class GroupCreate(BaseModel):
    title: str
    description: str | None = None


class GroupOut(BaseModel):
    id: int
    title: str
