# -*- coding: utf-8 -*-
"""Object lookups must go to the service that owns the resource."""
from __future__ import absolute_import, division, print_function

__metaclass__ = type

import sys
from pathlib import Path

import pytest
from ansible.errors import AnsibleError

sys.path.insert(0, str(Path(__file__).resolve().parents[6]))

from ansible_collections.ansible.platform.plugins.module_utils.resource_type_map import (
    get_expected_assignment_type,
    lookup_path_for,
)
from ansible_collections.ansible.platform.plugins.modules.role_user_assignment import (
    _as_object_id,
    _resolve_object_id,
)


class FakeModule:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get_one(self, endpoint, allow_none=True, name_or_id=None, **kwargs):
        self.calls.append((endpoint, name_or_id))
        return self.response

    def fail_json(self, **kwargs):
        raise AnsibleError(kwargs["msg"])


# Previously every content_type was reduced to its bare suffix and pluralised,
# which sent awx/eda/galaxy resources to the Gateway, where they 404.
@pytest.mark.parametrize(
    ("content_type", "expected_path"),
    [
        ("shared.organization", "organizations"),
        ("shared.team", "teams"),
        ("awx.inventory", "/api/controller/v2/inventories/"),
        ("awx.jobtemplate", "/api/controller/v2/job_templates/"),
        ("awx.credential", "/api/controller/v2/credentials/"),
        ("awx.project", "/api/controller/v2/projects/"),
        ("eda.project", "/api/eda/v1/projects/"),
    ],
)
def test_content_type_routes_to_owning_service(content_type, expected_path):
    assert lookup_path_for(get_expected_assignment_type(content_type)) == expected_path


def test_awx_types_do_not_route_to_the_gateway():
    """Regression guard for the HTTP 404 on api/gateway/v1/inventories/."""
    for content_type in ("awx.inventory", "awx.jobtemplate", "awx.credential", "awx.project"):
        path = lookup_path_for(get_expected_assignment_type(content_type))
        assert path.startswith("/api/controller/"), content_type


def test_unknown_content_type_is_reported_not_guessed():
    with pytest.raises(ValueError, match="Unknown content_type"):
        get_expected_assignment_type("awx.notarealtype")


@pytest.mark.parametrize("value", ["3", " 42 ", 7])
def test_numeric_values_are_used_as_ids(value):
    assert _as_object_id(value) is not None


@pytest.mark.parametrize("value", ["Default", "my-inventory", "00000000-0000-0000-0000-000000000000"])
def test_non_numeric_values_need_resolution(value):
    assert _as_object_id(value) is None


def test_named_lookup_uses_the_service_path():
    module = FakeModule({"id": 11, "name": "prod-inv"})

    object_id = _resolve_object_id(module, "awx.inventory", "/api/controller/v2/inventories/", "prod-inv")

    assert object_id == 11
    assert module.calls == [("/api/controller/v2/inventories/", "prod-inv")]


def test_missing_named_object_fails_clearly():
    module = FakeModule(None)

    with pytest.raises(AnsibleError, match="Unable to find awx.inventory with name or id: nope"):
        _resolve_object_id(module, "awx.inventory", "/api/controller/v2/inventories/", "nope")


def test_hub_object_id_comes_from_pulp_href():
    href = "/api/galaxy/pulp/api/v3/pulp_container/namespaces/0199-abcd/"
    module = FakeModule({"name": "ns", "pulp_href": href})

    object_id = _resolve_object_id(module, "galaxy.containernamespace", "/api/galaxy/pulp/api/v3/pulp_container/namespaces/", "ns")

    assert object_id == "0199-abcd"


def test_hub_object_without_pulp_href_fails():
    module = FakeModule({"name": "ns"})

    with pytest.raises(AnsibleError, match="returned no 'pulp_href' field"):
        _resolve_object_id(module, "galaxy.namespace", "/api/galaxy/v3/namespaces/", "ns")
