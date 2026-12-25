# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""AAP-105959: service_type rename collision must not overwrite either name."""

from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.service_type import ActionModule


def _run(args):
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(args=args, check_mode=False)
    action._task.environment = []
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()

    def find_or_update(*, operation, ansible_data, **kwargs):
        if operation == "find":
            if ansible_data.get("name") == "original-name":
                return {"id": 4301, "name": "original-name", "ping_url": "/other/"}
            if ansible_data.get("name") == "renamed-name":
                return {"id": 4300, "name": "renamed-name", "ping_url": "/ping/"}
            raise ValueError("Resource with name=%s not found" % ansible_data.get("name"))
        raise AssertionError("unexpected %s" % operation)

    manager.execute.side_effect = find_or_update
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run(task_vars={})
    return result, manager


def test_rename_rejects_a_target_name_owned_by_another_service_type():
    result, manager = _run({"name": "original-name", "new_name": "renamed-name", "state": "present"})

    assert result["failed"] is True
    assert "service type 'renamed-name' already exists" in result["msg"]
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find", "find"]


def test_rename_updates_when_the_target_name_is_free():
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(args={"name": "original-name", "new_name": "renamed-name", "state": "present"}, check_mode=False)
    action._task.environment = []
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()

    def find_and_update(*, operation, ansible_data, **kwargs):
        if operation == "find":
            if ansible_data.get("name") == "original-name":
                return {"id": 4300, "name": "original-name", "ping_url": "/ping/"}
            raise ValueError("Resource with name=%s not found" % ansible_data.get("name"))
        if operation == "update":
            return {"id": 4300, "name": "renamed-name", "ping_url": "/ping/", "changed": True}
        raise AssertionError("unexpected %s" % operation)

    manager.execute.side_effect = find_and_update
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run(task_vars={})

    assert result["failed"] is False
    assert result["changed"] is True
    assert result["service_type"]["id"] == 4300
    assert result["service_type"]["name"] == "renamed-name"
