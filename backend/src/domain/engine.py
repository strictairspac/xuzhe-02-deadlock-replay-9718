from .inputs import Payload, Render
from .lock_state import GRANT, ROLLBACK, LockState
from .victims import select_victim
from .wait_graph import deadlock_components


def next_action(state: LockState, renders: dict[str, Render]) -> dict | None:
    """根据当前锁状态决定下一步动作，但不修改状态（纯决策、确定性）。

    优先放行无阻塞的挂起请求（保持队列次序）；不存在可放行请求时再用
    Tarjan 强连通分量定位死锁并选择回滚代价最小的牺牲者。无环且无可放行
    请求时重放结束，返回 None。同一份状态永远得到同一个动作。
    """
    blockers = state.blockers()
    grantable = next((transaction for transaction, edges in blockers.items() if not edges), None)
    if grantable is not None:
        request = state.pending[grantable]
        return {"kind": GRANT, "detail": request.model_dump()}

    cycles = deadlock_components(blockers)
    if not cycles:
        return None

    victim, component = select_victim(cycles, renders)
    return {
        "kind": ROLLBACK,
        "detail": {
            **victim.model_dump(),
            "deadlock_component": component,
            "released_resources": state.released_by_rollback(victim.transaction),
        },
    }


def apply_action(state: LockState, action: dict) -> None:
    """把一个动作应用到锁状态。"""
    if action["kind"] == GRANT:
        state.apply_grant(action["detail"])
    elif action["kind"] == ROLLBACK:
        state.apply_rollback(action["detail"])
    else:
        raise ValueError(f"未知的复盘动作类型: {action['kind']}")


def replay(payload: Payload, confirmed: list[dict] | None = None) -> dict:
    """有界重放。

    confirmed 为此前已确认（已持久化）的动作序列，按 seq 升序传入；接手时
    先把这些动作重放到全新的锁状态上，使未完成事务仍持有的共享锁、待授锁
    请求的原队列次序都得到保留，再从下一个动作续跑。
    """
    state = LockState(payload.holdings, payload.requests)
    renders = {render.transaction: render for render in payload.renders}
    initial_blockers = state.blockers()
    initial_cycles = deadlock_components(initial_blockers)

    actions: list[dict] = []

    # 先重放已经确认的动作，恢复到中断点的锁状态。
    for recorded in confirmed or []:
        apply_action(state, recorded)
        actions.append({"seq": recorded["seq"], "kind": recorded["kind"], "detail": recorded["detail"]})

    # 从断点续跑，确定性地生成后续动作。
    while True:
        action = next_action(state, renders)
        if action is None:
            break
        apply_action(state, action)
        actions.append({"seq": len(actions), "kind": action["kind"], "detail": action["detail"]})

    final_blockers = state.blockers()
    return {
        "initial_blockers": initial_blockers,
        "initial_deadlocks": initial_cycles,
        "actions": actions,
        "granted": [row["detail"] for row in actions if row["kind"] == GRANT],
        "rolled_back": [row["detail"] for row in actions if row["kind"] == ROLLBACK],
        "remaining_blockers": final_blockers,
        "remaining_deadlocks": deadlock_components(final_blockers),
        "final_holdings": [
            {"resource": resource, "transaction": transaction, "mode": mode}
            for resource, holders in sorted(state.holders.items())
            for transaction, mode in sorted(holders.items())
        ],
    }


def compute(payload: Payload) -> dict:
    """无历史确认动作时的一次性重放，保留原入口签名。"""
    return replay(payload)
