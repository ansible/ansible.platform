"""Tests for role_user_assignment input validation."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.action.role_user_assignment import ActionModule


@pytest.fixture
def action():
    instance = ActionModule.__new__(ActionModule)
    instance._display = MagicMock()
    return instance


def validate(action, data):
    action._task = SimpleNamespace(args=data)
    return action._validate_action_input()


@pytest.mark.parametrize(
    "data",
    [
        {"role_definition": "Organization Admin", "user": "alice", "object_name": "Engineering"},
        {"role_definition": "Organization Admin", "user": "alice", "object_type": "organizations"},
    ],
)
def test_portable_object_selector_requires_name_and_type(action, data):
    with pytest.raises(AnsibleError, match="parameters are required together: object_name, object_type"):
        validate(action, data)


@pytest.mark.parametrize(
    "data",
    [
        {"role_definition": "Organization Admin", "user": "alice", "object_name": "", "object_type": "organizations"},
        {"role_definition": "Organization Admin", "user": "alice", "object_name": "  ", "object_type": "organizations"},
        {"role_definition": "Organization Admin", "user": "alice", "object_name": "Engineering", "object_type": ""},
    ],
)
def test_portable_object_selector_rejects_blank_values(action, data):
    with pytest.raises(AnsibleError, match="object_name and object_type must both be non-empty when supplied"):
        validate(action, data)


@pytest.mark.parametrize("field", ["object_name", "object_type"])
def test_falsy_selector_value_is_valid_after_string_coercion(action, field):
    data = {
        "role_definition": "Organization Admin",
        "user": "alice",
        "object_name": "Engineering",
        "object_type": "organizations",
    }
    data[field] = 0

    result = validate(action, data)

    assert result.validated_params[field] == "0"


def test_complete_portable_object_selector_is_valid(action):
    result = validate(
        action,
        {
            "role_definition": "Organization Admin",
            "user": "alice",
            "object_name": "Engineering",
            "object_type": "organizations",
        },
    )

    assert result.validated_params["object_name"] == "Engineering"
    assert result.validated_params["object_type"] == "organizations"
