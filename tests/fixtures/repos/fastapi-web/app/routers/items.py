from fastapi import APIRouter, Depends
from ..schemas import GroupCreate, GroupOut

router = APIRouter(prefix="/groups")


@router.get("/", response_model=list[GroupOut])
def list_groups(q: str | None = None, limit: int = 20):
    return []


@router.post("/", response_model=GroupOut, status_code=201)
def create_group(payload: GroupCreate):
    return {"id": 1, "title": payload.title}


@router.get("/{group_id}", response_model=GroupOut)
def get_group(group_id: int):
    return {"id": group_id, "title": "x"}


@router.delete("/{group_id}", status_code=204)
def delete_group(group_id: int):
    return None
