import logging

from sqlalchemy.exc import IntegrityError

from src.database import engine
from src.domain.engine import apply_action, next_action, replay
from src.domain.inputs import Payload
from src.domain.lock_state import LockState
from src.encoding import canonical
from src.repositories.action_log import append_action, load_actions
from src.repositories.runs import claim_next, finish


logger = logging.getLogger(__name__)


def restore_state(payload: Payload, confirmed: list[dict]) -> LockState:
    """在全新锁状态上重放已确认动作，恢复到中断点。"""
    state = LockState(payload.holdings, payload.requests)
    for recorded in confirmed:
        apply_action(state, recorded)
    return state


def _persist_action(run_id: str, seq: int, action: dict) -> bool:
    """尝试持久化一个动作；若同序号已被并发执行者落库则返回 False。

    正常路径下 NOT EXISTS 守卫让后到写入返回 0 行；若数据库隔离级别使双方
    都通过守卫，主键约束会拒绝后到者，这里把该冲突统一折算成未接受，
    而不是让整个复盘失败。
    """
    try:
        with engine.begin() as connection:
            return append_action(connection, run_id, seq, action["kind"], action["detail"])
    except IntegrityError:
        logger.info("动作 %s#%s 已被并发执行者确认，改为读回权威日志", run_id, seq)
        return False


def run_replay(run_id: str, payload: Payload) -> None:
    """断点续跑：每个动作先持久化再应用，动作序号确定且幂等。

    接手方无需等待超时执行者退出；两个执行者即便并发续跑，同一 (run_id, seq)
    也只有一次写入生效。落库后的动作在复盘结束前即可被读取，且后续不会改变。
    """
    renders = {render.transaction: render for render in payload.renders}
    confirmed = load_actions(run_id)
    state = restore_state(payload, confirmed)

    while True:
        action = next_action(state, renders)
        if action is None:
            break
        seq = len(confirmed)
        accepted = _persist_action(run_id, seq, action)
        if not accepted:
            # 并发执行者已写入同序号动作：重新读回权威日志，按其状态续跑，
            # 丢弃本地刚算出但未被接受的这一步，避免重复记录。
            confirmed = load_actions(run_id)
            state = restore_state(payload, confirmed)
            continue
        # 写入成功后才在本地应用，保持内存状态与已确认日志一致。
        apply_action(state, action)
        confirmed.append({"seq": seq, "kind": action["kind"], "detail": action["detail"]})


def execute_next() -> bool:
    claimed = claim_next()
    if claimed is None:
        return False
    run_id, claim, actor, payload = claimed
    try:
        parsed = Payload.model_validate(payload)
        run_replay(run_id, parsed)
        # 以权威动作日志重建最终证据，保证续跑/并发下结果与已确认动作一致。
        evidence = replay(parsed, load_actions(run_id))
        canonical(evidence)
    except Exception:
        logger.exception("Domain calculation failed for run %s", run_id)
        finish(run_id, claim, actor, error="Business calculation failed. See worker logs.")
    else:
        if not finish(run_id, claim, actor, evidence=evidence):
            logger.warning("Ignoring result for expired claim on %s", run_id)
    return True
