"""Tests for role_user_assignment input validation."""

from unittest.mock import MagicMock

import pytest
from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.action.role_user_assignment import ActionModule
from ansible_collections.ansible.platform.plugins.modules.role_user_assignment import DOCUMENTATION


@pytest.fixture
def action():
    instance = ActionModule.__new__(ActionModule)
    instance._display = MagicMock()
    return instance


def validate(action, data):
    argspec = action._build_argspec_from_docs(DOCUMENTATION)
    return action._validate_data(data, argspec, "input")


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

    assert result.validated_parameters["object_name"] == "Engineering"
    assert result.validated_parameters["object_type"] == "organizations"
