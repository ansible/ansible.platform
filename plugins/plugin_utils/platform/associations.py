"""Association reconcile helpers shared by DirectHTTPClient and PlatformService."""

from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence, Tuple

# Association sub-endpoints whose API order is meaningful (priority / preference).
ORDERED_ASSOCIATIONS = frozenset({"instance_groups", "galaxy_credentials", "input_inventories"})

AssociationOperation = Tuple[str, int]


def _is_blank_association_entry(item: Any) -> bool:
    if item is None:
        return True
    if isinstance(item, str) and not item.strip():
        return True
    return False


def build_association_operations(
    desired_items: Sequence[Any],
    resolve_id: Callable[[Any], Optional[int]],
    current_results: Sequence[dict],
    *,
    ordered: bool,
    preserve_existing: bool = False,
) -> List[AssociationOperation]:
    """Plan associate/disassociate operations for an association sub-endpoint.

    Returns an empty list when already in sync. Raises ValueError when any
    desired entry is blank or cannot be resolved to an ID. Only an explicit
    empty ``desired_items`` list clears all associations.

    Ordered fields clear then re-associate in the requested sequence. Unordered
    fields associate additions before disassociating removals so a failed add
    leaves existing membership intact.
    """
    current_id_list = [item["id"] for item in current_results]

    if ordered:
        desired_id_list: List[int] = []
        seen = set()
        for item in desired_items:
            if _is_blank_association_entry(item):
                raise ValueError("Association entries must not be blank; use an empty list to clear associations")
            rid = resolve_id(item)
            if rid is None:
                raise ValueError("Could not resolve association entry %r" % (item,))
            rid = int(rid)
            if rid in seen:
                continue
            seen.add(rid)
            desired_id_list.append(rid)
        if preserve_existing:
            for cid in current_id_list:
                if cid not in seen:
                    desired_id_list.append(cid)
                    seen.add(cid)
        if desired_id_list == current_id_list:
            return []
        return [("disassociate", rid) for rid in current_id_list] + [("associate", rid) for rid in desired_id_list]

    desired_ids = set()
    for item in desired_items:
        if _is_blank_association_entry(item):
            raise ValueError("Association entries must not be blank; use an empty list to clear associations")
        rid = resolve_id(item)
        if rid is None:
            raise ValueError("Could not resolve association entry %r" % (item,))
        desired_ids.add(int(rid))
    current_ids = set(current_id_list)
    if preserve_existing:
        desired_ids.update(current_ids)
    if desired_ids == current_ids:
        return []
    return [("associate", rid) for rid in desired_ids - current_ids] + [("disassociate", rid) for rid in current_ids - desired_ids]


def associate_target_ids(write_ops: Sequence[AssociationOperation]) -> List[int]:
    """Return IDs that will be associated, preserving first-seen order."""
    seen = set()
    targets: List[int] = []
    for operation, rid in write_ops:
        if operation != "associate" or rid in seen:
            continue
        seen.add(rid)
        targets.append(rid)
    return targets


def restore_ordered_association_operations(
    current_ids: Sequence[int],
    original_ids: Sequence[int],
) -> List[AssociationOperation]:
    """Plan clear-then-reassociate ops to restore an ordered association list."""
    current_id_list = [int(rid) for rid in current_ids]
    original_id_list = [int(rid) for rid in original_ids]
    if current_id_list == original_id_list:
        return []
    return [("disassociate", rid) for rid in current_id_list] + [("associate", rid) for rid in original_id_list]
