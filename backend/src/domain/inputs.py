from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Code = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[A-Z0-9][A-Z0-9_-]*$")]
LockMode = Literal["S", "X"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Render(Record):
    transaction: Code
    started_ms: int = Field(ge=0, le=86_400_000)
    protected_priority: int = Field(ge=0, le=9)
    rendered_frames: int = Field(ge=0, le=1_000_000)


class Holding(Record):
    transaction: Code
    resource: Code
    mode: LockMode


class Request(Holding):
    waiting_since_ms: int = Field(ge=0, le=86_400_000)


class Payload(Record):
    renders: list[Render] = Field(min_length=1, max_length=64)
    holdings: list[Holding] = Field(max_length=256)
    requests: list[Request] = Field(max_length=64)

    @model_validator(mode="after")
    def verify_snapshot(self) -> "Payload":
        by_transaction = {row.transaction: row for row in self.renders}
        if len(by_transaction) != len(self.renders):
            raise ValueError("每个字幕事务只能定义一次")
        locked = defaultdict(dict)
        for holder in self.holdings:
            existing = locked[holder.resource]
            if holder.transaction not in by_transaction or holder.transaction in existing:
                raise ValueError("持锁事务未登记，或对同一个资源重复持锁")
            if existing and (holder.mode == "X" or "X" in existing.values()):
                raise ValueError("快照中同一个资源存在不兼容的已授予锁")
            existing[holder.transaction] = holder.mode
        waiting = set()
        for request in self.requests:
            tx = by_transaction.get(request.transaction)
            if tx is None or tx.started_ms > request.waiting_since_ms:
                raise ValueError("锁请求必须属于已启动的字幕事务")
            if request.transaction in waiting:
                raise ValueError("每个字幕事务最多有一条挂起请求")
            waiting.add(request.transaction)
            existing = locked[request.resource].get(request.transaction)
            if existing is not None and (existing, request.mode) != ("S", "X"):
                raise ValueError("已有资源仅允许从共享锁升级为独占锁")
        return self
