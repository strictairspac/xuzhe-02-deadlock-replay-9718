import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from src import models
from src.domain.engine import replay
from src.domain.fixtures import SAMPLE
from src.domain.inputs import Payload
from src.repositories import action_log
from src.services import execution


@pytest.fixture()
def sqlite_engine(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    models.metadata.create_all(engine)
    monkeypatch.setattr(action_log, "engine", engine)
    monkeypatch.setattr(execution, "engine", engine)
    return engine


def test_full_run_persists_ordered_actions_and_matches_replay(sqlite_engine):
    data = Payload.model_validate(SAMPLE)
    execution.run_replay("run-full", data)

    logged = action_log.load_actions("run-full")
    expected = replay(data)["actions"]
    assert [
        {"seq": r["seq"], "kind": r["kind"], "detail": r["detail"]} for r in logged
    ] == expected
    # 以权威日志重建的证据与一次性重放一致。
    assert replay(data, logged)["actions"] == expected


def test_resume_after_interruption_continues_from_last_confirmed(sqlite_engine):
    data = Payload.model_validate(SAMPLE)
    full = replay(data)["actions"]
    run_id = "run-resume"
    cut = max(1, len(full) // 2)

    # 模拟执行者在写入前 cut 个动作后中断（租约到期），状态未完成。
    with sqlite_engine.begin() as conn:
        for row in full[:cut]:
            assert action_log.append_action(conn, run_id, row["seq"], row["kind"], row["detail"])

    # 接手方无需等待原执行者退出，直接从最后一个已确认动作续跑。
    execution.run_replay(run_id, data)

    logged = action_log.load_actions(run_id)
    assert len(logged) == len(full)
    # 已读到的前缀动作与顺序保持不变。
    assert [
        {"seq": r["seq"], "kind": r["kind"], "detail": r["detail"]} for r in logged[:cut]
    ] == full[:cut]
    assert replay(data, logged)["actions"] == full


def test_concurrent_same_seq_append_is_ignored_then_resumes(sqlite_engine, monkeypatch):
    data = Payload.model_validate(SAMPLE)
    run_id = "run-race"
    full = replay(data)["actions"]

    real_append = action_log.append_action
    calls = {"n": 0}

    def flaky_append(connection, rid, seq, kind, detail):
        # 模拟并发执行者抢先写入同一序号：本执行者第一次写入被判为未接受。
        calls["n"] += 1
        if calls["n"] == 1:
            # 由"对方"先落库同序号动作，本执行者随后写入会被守卫拒绝。
            real_append(connection, rid, seq, kind, detail)
            return False
        return real_append(connection, rid, seq, kind, detail)

    monkeypatch.setattr(execution, "append_action", flaky_append)

    execution.run_replay(run_id, data)
    logged = action_log.load_actions(run_id)
    # 没有重复记录，最终动作序列与权威重放完全一致。
    assert len(logged) == len(full)
    assert [r["seq"] for r in logged] == list(range(len(full)))
    assert replay(data, logged)["actions"] == full


def test_repeated_resume_is_idempotent(sqlite_engine):
    data = Payload.model_validate(SAMPLE)
    run_id = "run-idem"
    execution.run_replay(run_id, data)
    first = action_log.load_actions(run_id)
    # 复盘已结束，再次接手不应产生任何新动作。
    execution.run_replay(run_id, data)
    second = action_log.load_actions(run_id)
    assert first == second


def test_primary_key_conflict_is_treated_as_lost_race(sqlite_engine, monkeypatch):
    data = Payload.model_validate(SAMPLE)
    run_id = "run-pk-conflict"
    full = replay(data)["actions"]
    real_append = action_log.append_action
    calls = {"n": 0}

    def racing_append(connection, rid, seq, kind, detail):
        calls["n"] += 1
        if calls["n"] == 1:
            # 模拟双方都通过守卫、由主键约束拒绝后到者的隔离级别行为：
            # 对方先写入，本执行者再写直接抛 IntegrityError。
            real_append(connection, rid, seq, kind, detail)
            raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
        return real_append(connection, rid, seq, kind, detail)

    monkeypatch.setattr(execution, "append_action", racing_append)

    # 不应让异常冒泡导致 run 失败，而是读回权威日志后继续。
    execution.run_replay(run_id, data)
    logged = action_log.load_actions(run_id)
    assert len(logged) == len(full)
    assert [r["seq"] for r in logged] == list(range(len(full)))
    assert replay(data, logged)["actions"] == full
