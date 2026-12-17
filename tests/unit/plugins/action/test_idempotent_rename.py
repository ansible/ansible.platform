# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for idempotent rename reruns."""

from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.team import ActionModule


def _make_action(args, *, check_mode=False):
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(args=args, check_mode=check_mode)
    action._task.environment = []
    action._display = MagicMock(verbosity=0)
    return action


def _run(action, manager):
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        return action.run(task_vars={})


def test_rename_rerun_returns_the_existing_target_without_writing():
    action = _make_action({"name": "original", "new_name": "renamed", "organization": "Engineering"})
    manager = MagicMock()
    target = {"id": 42, "name": "renamed", "organization": "Engineering", "description": "Platform team"}
    requests = []

    def find_target(*, operation, ansible_data, **kwargs):
        requests.append((operation, dict(ansible_data)))
        if operation != "find":
            raise AssertionError(f"unexpected {operation} operation")
        if ansible_data["name"] == "original":
            raise ValueError("Resource with name=original not found")
        return target

    manager.execute.side_effect = find_target

    result = _run(action, manager)

    assert result["changed"] is False
    assert "id" not in result
    assert result["team"]["id"] == 42
    assert result["team"]["name"] == "renamed"
    assert [data["name"] for operation, data in requests if operation == "find"] == ["original", "renamed"]
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find", "find"]
    target_lookup = requests[1][1]
    assert "new_name" not in target_lookup
    assert target_lookup["organization"] == "Engineering"


def test_numeric_rename_target_is_searched_by_name_not_as_an_id():
    action = _make_action({"name": "original", "new_name": "42", "organization": "Engineering"})
    manager = MagicMock()
    literal_name_resource = {"id": 907, "name": "42", "organization": "Engineering", "description": ""}
    wrong_id_resource = {"id": 42, "name": "Different team", "organization": "Engineering", "description": ""}
    requests = []

    def find_target(*, operation, ansible_data, **kwargs):
        requests.append((operation, dict(ansible_data)))
        if operation != "find":
            raise AssertionError(f"unexpected {operation} operation")
        if ansible_data["name"] == "original":
            raise ValueError("Resource with name=original not found")
        if ansible_data.get("_platform_find_by_name") is True:
            return literal_name_resource
        return wrong_id_resource

    manager.execute.side_effect = find_target

    result = _run(action, manager)

    assert result["changed"] is False
    assert "id" not in result
    assert result["team"]["id"] == 907
    assert result["team"]["name"] == "42"
    target_lookup = requests[1][1]
    assert target_lookup["name"] == "42"
    assert target_lookup["_platform_find_by_name"] is True
    assert "new_name" not in target_lookup
    assert "id" not in target_lookup
    assert target_lookup["organization"] == "Engineering"


def test_changed_check_mode_rename_replay_returns_matched_name_and_id():
    action = _make_action(
        {"name": "original", "new_name": "renamed", "organization": "Engineering", "description": "Updated"},
        check_mode=True,
    )
    manager = MagicMock()
    target = {"id": 42, "name": "renamed", "organization": "Engineering", "description": "Current"}

    def find_target(*, operation, ansible_data, **kwargs):
        if operation != "find":
            raise AssertionError(f"unexpected {operation} operation")
        if ansible_data["name"] == "original":
            raise ValueError("Resource with name=original not found")
        return target

    manager.execute.side_effect = find_target

    result = _run(action, manager)

    assert result["changed"] is True
    assert result["id"] == 42
    assert result["team"]["id"] == 42
    assert result["team"]["name"] == "renamed"
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find", "find"]
