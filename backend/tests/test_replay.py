from src.domain.engine import GRANT, ROLLBACK, apply_action, compute, next_action, replay
from src.domain.fixtures import SAMPLE
from src.domain.inputs import Payload
from src.domain.lock_state import LockState
from src.domain.victims import select_victim
from src.domain.wait_graph import deadlock_components


def payload() -> Payload:
    return Payload.model_validate(SAMPLE)


def test_full_replay_resolves_sample_deadlock():
    result = compute(payload())
    # 样本中 ZH-MASTER 与 EN-TRAILER 互等形成死锁，至少回滚一个牺牲者。
    assert result["initial_deadlocks"]
    assert result["rolled_back"]
    # 重放结束后不再有死锁，且没有无环却残留的可放行阻塞误判。
    assert result["remaining_deadlocks"] == []
    # 动作序号连续、从 0 开始。
    assert [row["seq"] for row in result["actions"]] == list(range(len(result["actions"])))
    assert result["granted"] == [row["detail"] for row in result["actions"] if row["kind"] == GRANT]
    assert result["rolled_back"] == [
        row["detail"] for row in result["actions"] if row["kind"] == ROLLBACK
    ]


def test_victim_choice_prefers_low_protection_then_frames():
    # EN-TRAILER 保护级 1、帧数 35，是代价最小的牺牲者。
    result = compute(payload())
    assert result["rolled_back"][0]["transaction"] == "EN-TRAILER"


def test_resume_reproduces_identical_result_and_prefix():
    """在任意动作数处中断，再用已确认动作续跑，结果与一次性重放完全一致，
    且已确认动作的内容和顺序不变。"""
    data = payload()
    full = replay(data)
    total = len(full["actions"])
    assert total >= 2

    for cut in range(1, total + 1):
        prefix = full["actions"][:cut]
        resumed = replay(data, [
            {"seq": row["seq"], "kind": row["kind"], "detail": row["detail"]} for row in prefix
        ])
        assert resumed["actions"] == full["actions"]
        # 已读到的前缀在续跑后保持稳定。
        assert resumed["actions"][:cut] == prefix
        assert resumed["final_holdings"] == full["final_holdings"]


def test_resume_keeps_pending_queue_order_and_held_shared_locks():
    """升级未完成的事务仍持有共享锁；待授锁请求保留原队列次序。"""
    data = payload()
    full = replay(data)
    # 在第一个动作之后中断并重建状态。
    state = LockState(data.holdings, data.requests)
    apply_action(state, full["actions"][0])

    # 待授锁请求仍按 (waiting_since_ms, transaction) 的原次序排列。
    pending_order = list(state.pending)
    assert pending_order == sorted(
        pending_order,
        key=lambda tx: (state.pending[tx].waiting_since_ms, tx),
    )
    # ZH-MASTER 的 FONT-CJK 升级请求若仍挂起，其 S 锁必须还在。
    zh = state.pending.get("ZH-MASTER")
    if zh is not None and zh.resource == "FONT-CJK":
        assert state.holders["FONT-CJK"]["ZH-MASTER"] == "S"


def test_shared_to_exclusive_upgrade_blocks_on_other_holders():
    custom = {
        "renders": [
            {"transaction": "A", "started_ms": 0, "protected_priority": 5, "rendered_frames": 10},
            {"transaction": "B", "started_ms": 1, "protected_priority": 5, "rendered_frames": 10},
        ],
        "holdings": [
            {"transaction": "A", "resource": "R", "mode": "S"},
            {"transaction": "B", "resource": "R", "mode": "S"},
        ],
        "requests": [
            {"transaction": "A", "resource": "R", "mode": "X", "waiting_since_ms": 10},
        ],
    }
    data = Payload.model_validate(custom)
    state = LockState(data.holdings, data.requests)
    edges = state.blockers()
    # A 被 B 的共享锁阻挡（自己的 S 不阻挡自己升级），无环，无需回滚。
    assert edges["A"] == [{"transaction": "B", "reason": "holding"}]
    assert deadlock_components(edges) == []
    renders = {r.transaction: r for r in data.renders}
    assert next_action(state, renders) is None


def test_grant_completes_upgrade_to_exclusive():
    custom = {
        "renders": [
            {"transaction": "A", "started_ms": 0, "protected_priority": 5, "rendered_frames": 10},
        ],
        "holdings": [
            {"transaction": "A", "resource": "R", "mode": "S"},
        ],
        "requests": [
            {"transaction": "A", "resource": "R", "mode": "X", "waiting_since_ms": 10},
        ],
    }
    data = Payload.model_validate(custom)
    result = replay(data)
    assert len(result["actions"]) == 1
    assert result["actions"][0]["kind"] == GRANT
    assert result["final_holdings"] == [
        {"resource": "R", "transaction": "A", "mode": "X"}
    ]


def test_rollback_releases_resources_and_unblocks_queue():
    custom = {
        "renders": [
            {"transaction": "A", "started_ms": 0, "protected_priority": 1, "rendered_frames": 1},
            {"transaction": "B", "started_ms": 1, "protected_priority": 9, "rendered_frames": 99},
        ],
        "holdings": [
            {"transaction": "A", "resource": "R1", "mode": "X"},
            {"transaction": "B", "resource": "R2", "mode": "X"},
        ],
        "requests": [
            {"transaction": "A", "resource": "R2", "mode": "X", "waiting_since_ms": 10},
            {"transaction": "B", "resource": "R1", "mode": "X", "waiting_since_ms": 11},
        ],
    }
    data = Payload.model_validate(custom)
    result = replay(data)
    # A、B 互等；A 保护级低，先回滚 A，释放 R1 后 B 可获授 R1。
    kinds = [(row["kind"], row["detail"].get("transaction")) for row in result["actions"]]
    assert kinds[0] == (ROLLBACK, "A")
    assert (GRANT, "B") in kinds
    assert result["remaining_deadlocks"] == []


def test_decisions_are_deterministic():
    data = payload()
    first = replay(data)["actions"]
    second = replay(data)["actions"]
    assert first == second


def test_select_victim_tie_breaks_by_start_time():
    from src.domain.inputs import Render

    renders = {
        "A": Render(transaction="A", started_ms=100, protected_priority=2, rendered_frames=5),
        "B": Render(transaction="B", started_ms=50, protected_priority=2, rendered_frames=5),
    }
    # 保护级与帧数相同，启动更晚（started_ms 更大）的 A 回滚代价更低。
    victim, component = select_victim([["A", "B"]], renders)
    assert victim.transaction == "A"
    assert component == ["A", "B"]
