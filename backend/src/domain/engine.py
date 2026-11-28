from sqlalchemy import Engine

from .inputs import Payload
from .lock_state import LockState
from .victims import select_victim
from .wait_graph import deadlock_components


def compute(payload: Payload, db: Engine) -> dict:
    state = LockState(payload.holdings, payload.requests)
    renders = {render.transaction: render for render in payload.renders}
    initial_blockers = state.blockers()
    initial_cycles = deadlock_components(initial_blockers)
    victims = []
    grants = []
    while True:
        blockers = state.blockers()
        grantable = next((transaction for transaction, edges in blockers.items() if not edges), None)
        if grantable is not None:
            grants.append(state.grant(grantable))
            continue
        cycles = deadlock_components(blockers)
        if not cycles:
            break
        victim, component = select_victim(cycles, renders)
        released = state.rollback(victim.transaction)
        victims.append({
            **victim.model_dump(),
            "deadlock_component": component,
            "released_resources": released,
        })

    return {
        "initial_blockers": initial_blockers,
        "initial_deadlocks": initial_cycles,
        "rolled_back": victims,
        "granted": grants,
        "remaining_blockers": blockers,
        "remaining_deadlocks": cycles,
        "final_holdings": [
            {"resource": resource, "transaction": transaction, "mode": mode}
            for resource, holders in sorted(state.holders.items())
            for transaction, mode in sorted(holders.items())
        ],
    }
