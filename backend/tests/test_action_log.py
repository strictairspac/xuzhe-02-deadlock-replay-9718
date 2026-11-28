import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src import models
from src.repositories import action_log


@pytest.fixture()
def sqlite_engine(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    models.metadata.create_all(engine)
    # action_log.load_actions 内部从 src.database 导入 engine，这里替换为内存库。
    monkeypatch.setattr(action_log, "engine", engine)
    return engine


def test_append_is_idempotent_on_same_seq(sqlite_engine):
    run_id = "run-1"
    detail = {"transaction": "A", "resource": "R", "mode": "X"}
    with sqlite_engine.begin() as conn:
        first = action_log.append_action(conn, run_id, 0, "grant", detail)
    with sqlite_engine.begin() as conn:
        # 模拟并发执行者对同一 (run_id, seq) 的重复写入。
        second = action_log.append_action(conn, run_id, 0, "grant", detail)
    assert first is True
    assert second is False
    rows = action_log.load_actions(run_id)
    assert len(rows) == 1
    assert rows[0]["seq"] == 0 and rows[0]["kind"] == "grant"


def test_load_returns_actions_in_seq_order(sqlite_engine):
    run_id = "run-2"
    with sqlite_engine.begin() as conn:
        for seq, kind in enumerate(("grant", "rollback", "grant")):
            assert action_log.append_action(
                conn, run_id, seq, kind, {"n": seq}
            ) is True
    rows = action_log.load_actions(run_id)
    assert [row["seq"] for row in rows] == [0, 1, 2]
    assert [row["kind"] for row in rows] == ["grant", "rollback", "grant"]


def test_seq_scopes_per_run(sqlite_engine):
    with sqlite_engine.begin() as conn:
        assert action_log.append_action(conn, "run-a", 0, "grant", {}) is True
        assert action_log.append_action(conn, "run-b", 0, "grant", {}) is True
    assert len(action_log.load_actions("run-a")) == 1
    assert len(action_log.load_actions("run-b")) == 1


def test_resume_via_log_rebuilds_same_prefix(sqlite_engine):
    """端到端：把动作逐步写入日志，再读回作为 confirmed 续跑，前缀稳定。"""
    from src.domain.engine import replay
    from src.domain.fixtures import SAMPLE
    from src.domain.inputs import Payload

    data = Payload.model_validate(SAMPLE)
    full = replay(data)
    run_id = "run-3"
    cut = max(1, len(full["actions"]) // 2)
    with sqlite_engine.begin() as conn:
        for row in full["actions"][:cut]:
            action_log.append_action(conn, run_id, row["seq"], row["kind"], row["detail"])

    logged = action_log.load_actions(run_id)
    resumed = replay(data, logged)
    assert resumed["actions"] == full["actions"]
    assert resumed["actions"][:cut] == [
        {"seq": r["seq"], "kind": r["kind"], "detail": r["detail"]} for r in logged
    ]
