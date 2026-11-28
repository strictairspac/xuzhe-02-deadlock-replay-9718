from collections import defaultdict

from .inputs import Holding, LockMode, Request


GRANT = "grant"
ROLLBACK = "rollback"


def conflict(left: LockMode, right: LockMode) -> bool:
    return left == "X" or right == "X"


class LockState:
    def __init__(self, holdings: list[Holding], requests: list[Request]):
        self.holders: dict[str, dict[str, LockMode]] = defaultdict(dict)
        for holding in holdings:
            self.holders[holding.resource][holding.transaction] = holding.mode
        # 按等待时间、事务名稳定排序后构造，dict 保留插入顺序，
        # 因此 pending 的迭代次序就是原队列次序，续跑后保持不变。
        ordered = sorted(requests, key=lambda item: (item.waiting_since_ms, item.transaction))
        self.pending = {item.transaction: item for item in ordered}

    def blockers(self) -> dict[str, list[dict]]:
        queue_ahead = defaultdict(list)
        edges = {}
        for tx, request in self.pending.items():
            resource = request.resource
            blockers = [
                {"transaction": holder, "reason": "holding"}
                for holder, mode in self.holders[resource].items()
                # 自己持有的共享锁不阻挡自己 S->X 升级；升级未完成期间
                # 该事务仍持有原共享锁。
                if holder != tx and conflict(mode, request.mode)
            ]
            blockers.extend(
                {"transaction": earlier.transaction, "reason": "queue"}
                for earlier in queue_ahead[resource]
                if conflict(earlier.mode, request.mode)
            )
            queue_ahead[resource].append(request)
            edges[tx] = sorted(blockers, key=lambda row: (row["transaction"], row["reason"]))
        return edges

    def apply_grant(self, detail: dict) -> None:
        """应用一条授锁动作（也用于重放已确认动作）。

        共享锁升级为独占锁时，holders 中该事务对同一资源的 S 被覆盖为 X；
        升级尚未完成（请求仍挂起）时，事务继续持有原共享锁。
        """
        transaction = detail["transaction"]
        self.pending.pop(transaction)
        self.holders[detail["resource"]][transaction] = detail["mode"]

    def released_by_rollback(self, transaction: str) -> list[str]:
        """纯计算：回滚该事务将释放哪些资源，不改变当前状态。"""
        return sorted(
            resource
            for resource, holders in self.holders.items()
            if transaction in holders
        )

    def apply_rollback(self, detail: dict) -> None:
        """应用一条回滚动作（也用于重放已确认动作）。

        移除牺牲者的挂起请求与全部持锁；其待授锁请求随之从队列删除，
        其余请求的相对队列次序保持不变。
        """
        transaction = detail["transaction"]
        self.pending.pop(transaction, None)
        for holders in self.holders.values():
            holders.pop(transaction, None)
