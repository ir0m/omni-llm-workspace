"""Personal events and tasks; conditional writes also make lost-response retries safe."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert

from ..models import AgendaItem

router = APIRouter(prefix="/api/agenda")


class AgendaWrite(BaseModel):
    revision: int = Field(ge=0, le=2**53 - 1)
    kind: Literal["event", "task"]
    title: str = Field(min_length=1, max_length=200)
    day: str = Field(max_length=10)
    time: str = Field(max_length=5)
    zone: str = Field(max_length=100)
    done: bool

    def values(self) -> dict:
        title = self.title.strip()
        if not title:
            raise HTTPException(422, "件名を入力してください")
        if self.kind == "event" and (not self.day or self.done):
            raise HTTPException(422, "予定には日付が必要です。完了にできるのはToDoのみです")
        if self.day:
            try:
                if date.fromisoformat(self.day).isoformat() != self.day:
                    raise ValueError
            except ValueError:
                raise HTTPException(422, "日付を確認してください") from None
        starts_at = None
        if self.time:
            if self.kind != "event" or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.time):
                raise HTTPException(422, "予定の開始時刻を確認してください")
            try:
                zone = ZoneInfo(self.zone)
                local = datetime.fromisoformat(f"{self.day}T{self.time}").replace(tzinfo=zone)
                stamp = local.timestamp()
                if datetime.fromtimestamp(stamp, zone) != local:
                    raise ValueError
                starts_at = round(stamp * 1000)
            except (ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
                raise HTTPException(422, "指定した地域で有効な日時を入力してください") from None
        elif self.zone:
            raise HTTPException(422, "タイムゾーンは時刻のある予定に指定してください")
        return {**self.model_dump(exclude={"revision"}), "title": title, "starts_at": starts_at}


def item_dict(item: AgendaItem) -> dict:
    return {column.name: getattr(item, column.name) for column in AgendaItem.__table__.columns}


@router.get("")
def agenda(request: Request):
    with request.app.state.sessions() as session:
        return [item_dict(item) for item in session.scalars(select(AgendaItem).order_by(AgendaItem.id))]


@router.put("/{item_id}")
def save(item_id: UUID, body: AgendaWrite, request: Request):
    key = str(item_id)
    values = body.values()
    with request.app.state.sessions.begin() as session:
        if body.revision == 0:
            session.execute(insert(AgendaItem).values(id=key, revision=1, **values)
                            .on_conflict_do_nothing(index_elements=["id"]))
        else:
            session.execute(update(AgendaItem).where(AgendaItem.id == key, AgendaItem.revision == body.revision,
                                                       AgendaItem.kind == body.kind)
                            .values(revision=body.revision + 1, **values))
        item = session.get(AgendaItem, key)
        # Includes both a successful write and a replay of precisely the same write.
        if item is None or item.revision != body.revision + 1 or any(getattr(item, k) != v for k, v in values.items()):
            raise HTTPException(409, "別の端末で更新されています。保存済みの内容を確認してください")
        return item_dict(item)


@router.delete("/{item_id}")
def remove(item_id: UUID, request: Request, revision: int = Query(ge=1, le=2**53 - 1)):
    """Deletes the version the user saw; a newer version from another device is kept. Already gone is fine
    (a retry after a lost response)."""
    key = str(item_id)
    with request.app.state.sessions.begin() as session:
        gone = session.execute(delete(AgendaItem).where(AgendaItem.id == key, AgendaItem.revision == revision)).rowcount
        if not gone and session.get(AgendaItem, key) is not None:
            raise HTTPException(409, "別の端末で更新されています。保存済みの内容を確認してください")
    return {"ok": True}
