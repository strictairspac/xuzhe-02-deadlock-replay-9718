from sqlalchemy import JSON, exists, literal, select

from src.database import engine
from src.encoding import now_ms
from src.models import actions


def load_actions(run_id: str) -> list[dict]:
    """读回某次复盘已确认的动作，按确定序号升序返回。

    复盘结束前即可读到这些动作；它们一旦写入就不会改变，续跑或完成后
    已读到的动作内容与相对顺序保持稳定。
    """
    query = select(actions.c.seq, actions.c.kind, actions.c.detail).where(
        actions.c.run_id == run_id
    ).order_by(actions.c.seq)
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(query).mappings()]


def append_action(connection, run_id: str, seq: int, kind: str, detail: dict) -> bool:
    """幂等追加一条已确认动作。

    序号 seq 由调用方按已确认动作数确定性给出，(run_id, seq) 为主键。
    两个执行者并发续跑同一 run 时，后到的同序号写入被 NOT EXISTS 守卫
    （以及主键约束）丢弃，rowcount 为 0 并返回 False，因此不会重复记录
    授锁或回滚。需在调用方的事务/连接内执行。
    """
    absent = ~exists().where(
        actions.c.run_id == run_id, actions.c.seq == seq
    )
    source = select(
        literal(run_id).label("run_id"),
        literal(seq).label("seq"),
        literal(kind).label("kind"),
        # 显式声明 JSON，确保 MySQL/PostgreSQL/SQLite 都按 JSON 绑定序列化。
        literal(detail, JSON).label("detail"),
        literal(now_ms()).label("created_at_ms"),
    ).where(absent)
    statement = actions.insert().from_select(
        ["run_id", "seq", "kind", "detail", "created_at_ms"], source
    )
    return connection.execute(statement).rowcount == 1
