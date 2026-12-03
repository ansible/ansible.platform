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
    """Records which lookup path a resolution takes.

    get_one is the generic Gateway/Controller/EDA helper; get_endpoint is the
    raw call the Pulp-aware hub lookup uses.
    """

    def __init__(self, response=None, endpoint_payload=None, pages=None):
        self.response = response
        self.endpoint_payload = endpoint_payload
        self.pages = pages or []
        self.calls = []
        self.endpoint_calls = []

    def get_one(self, endpoint, allow_none=True, name_or_id=None, **kwargs):
        self.calls.append((endpoint, name_or_id))
        return self.response

    def get_endpoint(self, endpoint, data=None):
        self.endpoint_calls.append((endpoint, data))
        return {"status_code": 200, "json": self.endpoint_payload}

    def make_request(self, method, url):
        return self.pages.pop(0)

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
    module = FakeModule(response={"id": 11, "name": "prod-inv"})

    object_id = _resolve_object_id(module, "awx.inventory", "/api/controller/v2/inventories/", "prod-inv")

    assert object_id == 11
    assert module.calls == [("/api/controller/v2/inventories/", "prod-inv")]


def test_missing_named_object_fails_clearly():
    module = FakeModule(response=None)

    with pytest.raises(AnsibleError, match="Unable to find awx.inventory with name or id: nope"):
        _resolve_object_id(module, "awx.inventory", "/api/controller/v2/inventories/", "nope")


def test_hub_object_id_comes_from_pulp_href():
    href = "/api/galaxy/pulp/api/v3/pulp_container/namespaces/0199-abcd/"
    path = "/api/galaxy/pulp/api/v3/pulp_container/namespaces/"
    module = FakeModule(endpoint_payload={"results": [{"name": "ns", "pulp_href": href}], "next": None})

    object_id = _resolve_object_id(module, "galaxy.containernamespace", path, "ns")

    assert object_id == "0199-abcd"
    # Hub must never reach get_one(): a Pulp list response has no count/results
    # pair, so the generic helper fails before pulp_href is ever read.
    assert module.calls == []
    assert module.endpoint_calls == [(path, {"name": "ns"})]


def test_hub_lookup_accepts_pulp_data_key():
    """Some Pulp endpoints return rows under 'data' rather than 'results'."""
    href = "/api/galaxy/pulp/api/v3/repositories/abcd-0199/"
    module = FakeModule(endpoint_payload={"data": [{"name": "repo", "pulp_href": href}], "next": None})

    object_id = _resolve_object_id(module, "galaxy.ansiblerepository", "/api/galaxy/pulp/api/v3/repositories/", "repo")

    assert object_id == "abcd-0199"


def test_hub_lookup_matches_name_exactly():
    """A prefix collision must not be accepted as the match."""
    href = "/api/galaxy/v3/namespaces/9999/"
    module = FakeModule(
        endpoint_payload={"results": [{"name": "ns-copy", "pulp_href": "/x/1/"}, {"name": "ns", "pulp_href": href}], "next": None}
    )

    assert _resolve_object_id(module, "galaxy.namespace", "/api/galaxy/v3/namespaces/", "ns") == "9999"


def test_hub_object_without_pulp_href_fails():
    module = FakeModule(endpoint_payload={"results": [{"name": "ns"}], "next": None})

    with pytest.raises(AnsibleError, match="returned no 'pulp_href' field"):
        _resolve_object_id(module, "galaxy.namespace", "/api/galaxy/v3/namespaces/", "ns")


def test_hub_lookup_fails_when_no_resource_matches():
    module = FakeModule(endpoint_payload={"results": [], "next": None})

    with pytest.raises(AnsibleError, match="Expected exactly one resource named 'ns'"):
        _resolve_object_id(module, "galaxy.namespace", "/api/galaxy/v3/namespaces/", "ns")


def test_non_hub_types_still_use_get_one():
    module = FakeModule(response={"id": 11, "name": "prod-inv"})

    assert _resolve_object_id(module, "awx.inventory", "/api/controller/v2/inventories/", "prod-inv") == 11
    assert module.endpoint_calls == []
