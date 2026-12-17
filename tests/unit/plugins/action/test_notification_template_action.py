"""Unit tests for notification-template action behavior."""

from unittest.mock import MagicMock, patch

import pytest
from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.notification_template import ActionModule

_WEBHOOK = {"id": 42, "name": "Webhook", "notification_type": "webhook"}
_WEBHOOK_RESULT = {"id": 42, "failed": False, "notification_template": _WEBHOOK}


def _make_action():
    return ActionModule.__new__(ActionModule)


def test_notification_configuration_tolerates_api_defaults_and_encrypted_values():
    action = _make_action()

    assert not action._should_update(
        {
            "name": "Webhook",
            "notification_configuration": {
                "url": "https://example.invalid/webhook",
                "headers": {"Authorization": "$encrypted$"},
            },
        },
        {
            "name": "Webhook",
            "notification_configuration": {
                "url": "https://example.invalid/webhook",
                "http_method": "POST",
                "headers": {"Authorization": "$encrypted$"},
            },
        },
    )


def test_notification_configuration_detects_requested_value_changes():
    action = _make_action()

    assert action._should_update(
        {"name": "Webhook", "notification_configuration": {"url": "https://example.invalid/updated"}},
        {"name": "Webhook", "notification_configuration": {"url": "https://example.invalid/webhook"}},
    )


def test_notification_configuration_secret_replacement_forces_update():
    action = _make_action()

    assert action._should_update(
        {"name": "Webhook", "notification_configuration": {"password": "replacement"}},
        {"name": "Webhook", "notification_configuration": {"password": "$encrypted$"}},
    )


@pytest.mark.parametrize(
    "state,check_mode,stored_header,write_operation,expected_result",
    [
        pytest.param("exists", False, "previous", None, {**_WEBHOOK_RESULT, "changed": False, "exists": True}, id="exists"),
        pytest.param("present", False, "synthetic-notification-value", None, {**_WEBHOOK_RESULT, "changed": False}, id="unchanged"),
        pytest.param("present", False, None, "create", {**_WEBHOOK_RESULT, "changed": True, "name": "Webhook"}, id="create"),
        pytest.param("present", False, "previous", "update", {**_WEBHOOK_RESULT, "changed": True}, id="update"),
        pytest.param(
            "present",
            True,
            "previous",
            None,
            {"id": 42, "changed": True, "failed": False, "notification_template": {"id": 42, "name": "Webhook"}},
            id="check-mode",
        ),
    ],
)
def test_result_excludes_notification_configuration(state, check_mode, stored_header, write_operation, expected_result):
    configuration = {"headers": {"X-Test-Header": "synthetic-notification-value"}}
    args = {"name": "Webhook", "state": state}
    if state == "present":
        args.update(notification_type="webhook", notification_configuration=configuration)
    action = _make_action()
    action._task = MagicMock(args=args, check_mode=check_mode)
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()
    found = dict(_WEBHOOK, notification_configuration={"headers": {"X-Test-Header": stored_header}}) if stored_header is not None else {}
    responses = {"find": found}
    if write_operation:
        responses[write_operation] = dict(_WEBHOOK, notification_configuration=configuration, changed=True)
    manager.execute.side_effect = lambda *, operation, **kwargs: responses.pop(operation)

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert result == expected_result
