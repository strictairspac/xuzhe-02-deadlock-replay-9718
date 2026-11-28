from .inputs import Render


def select_victim(components: list[list[str]], renders: dict[str, Render]) -> tuple[Render, list[str]]:
    def rollback_cost(render: Render) -> tuple:
        return (
            render.protected_priority,
            render.rendered_frames,
            -render.started_ms,
            render.transaction,
        )

    victim = min(
        (renders[transaction] for component in components for transaction in component),
        key=rollback_cost,
    )
    component = next(group for group in components if victim.transaction in group)
    return victim, component
