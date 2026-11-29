from collections import defaultdict, deque
from collections.abc import Collection, Mapping

from .models import GraphPatch, PlanGraph, PlanNode


def skip_dependents(
    graph: PlanGraph, roots: Collection[str], *, replaced: Collection[str] = (),
    previous_nodes: Mapping[str, PlanNode] | None = None,
) -> list[str]:
    children: dict[str, list[str]] = defaultdict(list)
    for node in (previous_nodes if previous_nodes is not None else graph.nodes).values():
        for parent in node.depends_on:
            children[parent].append(node.node_id)
    visited = set(roots)
    queue = deque(roots)
    skipped = []
    while queue:
        for child in children[queue.popleft()]:
            if child in visited:
                continue
            visited.add(child)
            node = graph.nodes.get(child)
            if node is None or child in replaced:
                queue.append(child)
                continue
            if node.status in {"PENDING", "READY"}:
                node.status = "SKIPPED"
                skipped.append(child)
            if node.status == "SKIPPED":
                queue.append(child)
    return skipped


def patch_candidate(
    graph: PlanGraph, patch: GraphPatch, preempted: Collection[str]
) -> tuple[PlanGraph, list[str]]:
    candidate = graph.model_copy(deep=True, update={"version": graph.version + 1})
    removed = set(patch.remove_node_ids)
    replaced = {node.node_id for node in patch.upsert_nodes}
    if len(replaced) != len(patch.upsert_nodes):
        raise ValueError("补丁包含重复的 upsert 节点")
    for node in patch.upsert_nodes:
        if node.status not in {"PENDING", "READY"}:
            raise ValueError(f"补丁节点 {node.node_id} 必须待执行")
        candidate.nodes[node.node_id] = node.model_copy(deep=True)
    actually_removed = removed - replaced - set(preempted)
    for node_id in actually_removed:
        candidate.nodes.pop(node_id, None)
    for node_id in set(preempted) - replaced:
        candidate.nodes[node_id].status = "PREEMPTED"
    # 只改回环边，无需中断当前指令。同一版本的候选图仍须通过校验。
    for node_id, target_id in patch.loop_target_updates.items():
        if node_id not in candidate.nodes:
            raise ValueError(f"回环更新节点 {node_id} 不存在")
        candidate.nodes[node_id].loop_target_node_id = target_id
    # 同 ID 替换保留了依赖名，原有后继仍须由补丁显式接管。
    skipped = skip_dependents(candidate, preempted, replaced=replaced, previous_nodes=graph.nodes)
    for node in candidate.nodes.values():
        if node.status in {"SKIPPED", "PREEMPTED"}:
            node.depends_on = [parent for parent in node.depends_on if parent not in actually_removed]
            if node.loop_target_node_id in actually_removed:
                node.loop_target_node_id = None

    for node in candidate.nodes.values():
        if node.status in {"PENDING", "READY"} and any(
            parent in candidate.nodes and candidate.nodes[parent].status in {"FAILED", "PREEMPTED", "SKIPPED"}
            for parent in node.depends_on
        ):
            raise ValueError(f"待执行节点 {node.node_id} 依赖不可推进的节点")
    return candidate, skipped


def loop_path(graph: PlanGraph, start_id: str, tail: PlanNode) -> list[PlanNode]:
    # 逆向限定在尾节点的祖先内，再从起点向前筛出确实位于回环路径上的节点。
    children: dict[str, set[str]] = defaultdict(set)
    visited = {tail.node_id}
    queue = deque([tail.node_id])
    while queue:
        child = queue.popleft()
        if child == start_id:
            continue
        for parent in graph.nodes[child].depends_on:
            children[parent].add(child)
            if parent not in visited:
                visited.add(parent)
                queue.append(parent)

    visited = {start_id}
    queue.append(start_id)
    path: list[PlanNode] = []
    while queue:
        node = graph.nodes[queue.popleft()]
        if node.node_type == "SKILL" and node.drone_id == tail.drone_id and node.repeat_in_loop:
            path.append(node)
        for child in sorted(children[node.node_id] - visited):
            visited.add(child)
            queue.append(child)
    return path
