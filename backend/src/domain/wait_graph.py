def deadlock_components(blockers: dict[str, list[dict]]) -> list[list[str]]:
    graph = {
        transaction: sorted({edge["transaction"] for edge in edges})
        for transaction, edges in blockers.items()
    }
    indices = {}
    low_link = {}
    stack = []
    on_stack = set()
    components = []

    def visit(transaction: str) -> None:
        indices[transaction] = low_link[transaction] = len(indices)
        stack.append(transaction)
        on_stack.add(transaction)
        for waiting_on in graph.get(transaction, ()):
            if waiting_on not in indices:
                visit(waiting_on)
                low_link[transaction] = min(low_link[transaction], low_link[waiting_on])
            elif waiting_on in on_stack:
                low_link[transaction] = min(low_link[transaction], indices[waiting_on])

        if low_link[transaction] == indices[transaction]:
            component = []
            while True:
                entry = stack.pop()
                on_stack.remove(entry)
                component.append(entry)
                if entry == transaction:
                    break
            if len(component) > 1 or transaction in graph.get(transaction, ()):
                components.append(sorted(component))

    for transaction in sorted(graph):
        if transaction not in indices:
            visit(transaction)
    return sorted(components)
