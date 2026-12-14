# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for the export action plugin's data transformation logic.

Tests the FK resolution, resource cleaning, and field filtering logic
through the production action plugin.
"""

from __future__ import absolute_import, division, print_function

from unittest.mock import MagicMock, Mock

import pytest

__metaclass__ = type


from ansible_collections.ansible.platform.plugins.action.export import (
    CONTROLLER_ORGANIZATION_ENDPOINT,
    GROUP_EXPORT_FIELDS,
    HOST_EXPORT_FIELDS,
    PROJECT_ORGANIZATION_CACHE,
    ActionModule,
)
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError
from ansible_collections.ansible.platform.plugins.plugin_utils.workflow_export import export_workflow_nodes


def clean_resource(resource, name_cache, resource_type=None):
    """Invoke the production action plugin transformation logic."""
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()
    return action._clean_resource(resource, name_cache, resource_type)


class TestCleanResource:
    def test_strips_internal_fields(self):
        resource = {
            "id": 1,
            "name": "Test",
            "url": "/api/v2/organizations/1/",
            "related": {},
            "summary_fields": {},
            "created": "2025-01-01",
            "modified": "2025-01-02",
            "description": "A test org",
        }
        result = clean_resource(resource, {})
        assert "id" not in result
        assert "url" not in result
        assert "related" not in result
        assert "summary_fields" not in result
        assert "created" not in result
        assert result["name"] == "Test"
        assert result["description"] == "A test org"

    def test_preserves_authenticator_type(self):
        resource = {
            "id": 1,
            "name": "OIDC",
            "type": "ansible_base.authentication.authenticator_plugins.oidc",
            "slug": "oidc",
        }

        result = clean_resource(resource, {}, "authenticators")

        assert result["type"] == "ansible_base.authentication.authenticator_plugins.oidc"
        assert "id" not in result
        assert "slug" not in result

    def test_resolves_fk_ids_to_names(self):
        resource = {"name": "My JT", "inventory": 42, "project": 7, "organization": 1}
        name_cache = {
            "api/controller/v2/inventories/": {42: "Production"},
            "api/controller/v2/projects/": {7: "Demo Project"},
            "api/controller/v2/organizations/": {1: "Default"},
        }
        result = clean_resource(resource, name_cache)
        assert result["inventory"] == "Production"
        assert result["project"] == "Demo Project"
        assert result["organization"] == "Default"

    def test_inventory_source_export_qualifies_source_project(self):
        resource = {
            "name": "Source",
            "source_project": 7,
            "summary_fields": {"source_project": {"id": 7, "name": "Shared Project"}},
        }
        name_cache = {
            "api/controller/v2/projects/": {7: "Shared Project"},
            PROJECT_ORGANIZATION_CACHE: {7: 2},
            CONTROLLER_ORGANIZATION_ENDPOINT: {2: "Other Org"},
        }

        result = clean_resource(resource, name_cache, "inventory_sources")

        assert result["source_project"] == "Shared Project++Other Org"

    def test_preserves_fk_id_on_cache_miss(self):
        resource = {"name": "Test", "inventory": 999}
        result = clean_resource(resource, {"api/controller/v2/inventories/": {}})
        assert result["inventory"] == 999

    def test_inventory_reference_preserves_owning_organization(self):
        result = clean_resource(
            {"name": "JT", "inventory": 42},
            {
                "api/controller/v2/inventories/": {42: "Hosts"},
                "api/controller/v2/inventories/:organizations": {42: 7},
                "api/controller/v2/organizations/": {7: "Inventory Org"},
            },
            "job_templates",
        )

        assert result["inventory"] == "Hosts"
        assert result["inventory_organization"] == "Inventory Org"

    def test_preserves_non_fk_fields(self):
        resource = {
            "name": "Test",
            "description": "desc",
            "verbosity": 2,
            "extra_vars": '{"key": "val"}',
            "playbook": "site.yml",
        }
        result = clean_resource(resource, {})
        assert result == resource

    def test_normalizes_yaml_and_json_variables_to_dictionaries(self):
        yaml_result = clean_resource({"name": "Inventory", "variables": "ansible_host: 10.0.1.10"}, {}, "inventory")
        json_result = clean_resource({"name": "Inventory", "variables": '{"env": "test"}'}, {}, "inventory")
        empty_result = clean_resource({"name": "Inventory", "variables": ""}, {}, "inventory")

        assert yaml_result["variables"] == {"ansible_host": "10.0.1.10"}
        assert json_result["variables"] == {"env": "test"}
        assert empty_result["variables"] == {}

    def test_handles_null_fk_fields(self):
        resource = {"name": "Test", "organization": None, "inventory": None}
        result = clean_resource(resource, {})
        assert result["organization"] is None
        assert result["inventory"] is None

    def test_handles_string_fk_fields(self):
        resource = {"name": "Test", "organization": "Default"}
        result = clean_resource(resource, {})
        assert result["organization"] == "Default"

    def test_multiple_fk_fields(self):
        resource = {
            "name": "JT",
            "inventory": 1,
            "project": 2,
            "execution_environment": 3,
            "credential_type": 4,
            "organization": 5,
        }
        name_cache = {
            "api/controller/v2/inventories/": {1: "Inv1"},
            "api/controller/v2/projects/": {2: "Proj1"},
            "api/controller/v2/execution_environments/": {3: "EE1"},
            "api/controller/v2/credential_types/": {4: "Machine"},
            "api/controller/v2/organizations/": {5: "Org1"},
        }
        result = clean_resource(resource, name_cache)
        assert result["inventory"] == "Inv1"
        assert result["project"] == "Proj1"
        assert result["execution_environment"] == "EE1"
        assert result["credential_type"] == "Machine"
        assert result["organization"] == "Org1"


class TestHostGroupFieldFilter:
    def test_host_fields_filter(self):
        raw = {
            "id": 1,
            "name": "web01",
            "enabled": True,
            "variables": "{}",
            "url": "/api/...",
            "related": {},
            "summary_fields": {},
            "created": "2025-01-01",
            "description": "Web server",
        }
        filtered = {k: v for k, v in raw.items() if k in HOST_EXPORT_FIELDS and v is not None}
        assert "id" not in filtered
        assert "url" not in filtered
        assert filtered["name"] == "web01"
        assert filtered["enabled"] is True
        assert "description" in filtered

    def test_group_fields_filter(self):
        raw = {
            "id": 5,
            "name": "webservers",
            "description": "",
            "variables": '{"env": "prod"}',
            "url": "/api/...",
            "related": {},
        }
        filtered = {k: v for k, v in raw.items() if k in GROUP_EXPORT_FIELDS and v is not None}
        assert "id" not in filtered
        assert "url" not in filtered
        assert filtered["name"] == "webservers"

    def test_host_strips_empty_values(self):
        raw = {"name": "host1", "enabled": True, "variables": None, "description": None}
        filtered = {k: v for k, v in raw.items() if k in HOST_EXPORT_FIELDS and v is not None}
        assert "variables" not in filtered
        assert "description" not in filtered

    def test_inventory_export_normalizes_inline_host_and_group_variables(self):
        manager = Mock()
        manager.search_api.side_effect = [
            {"results": [{"name": "host1", "variables": "ansible_host: 10.0.1.10"}]},
            {"results": [{"name": "group1", "variables": ""}]},
            {"results": []},
            {"results": []},
        ]
        action = ActionModule.__new__(ActionModule)
        action._display = Mock()
        exported = {"name": "Inventory"}

        action._fetch_associations(manager, "inventory", {"id": 1}, exported, {}, "api/controller/v2/inventories/", 10)

        assert exported["hosts"][0]["variables"] == {"ansible_host": "10.0.1.10"}
        assert exported["groups"][0]["variables"] == {}


class TestExportImportRoundTrip:
    def test_exported_org_importable(self):
        raw = {
            "id": 1,
            "name": "Default",
            "description": "",
            "url": "/api/...",
            "related": {},
            "summary_fields": {},
            "created": "2025-01-01",
            "modified": "2025-01-01",
        }
        cleaned = clean_resource(raw, {})
        assert "name" in cleaned
        assert "id" not in cleaned
        assert "url" not in cleaned

    def test_exported_credential_importable(self):
        raw = {
            "id": 5,
            "name": "My Cred",
            "credential_type": 1,
            "organization": 1,
            "inputs": {"username": "admin", "password": "$encrypted$"},
            "url": "/api/...",
            "related": {},
            "summary_fields": {},
            "created": "2025-01-01",
            "modified": "2025-01-01",
        }
        cache = {
            "api/controller/v2/credential_types/": {1: "Machine"},
            "api/controller/v2/organizations/": {1: "Default"},
        }
        cleaned = clean_resource(raw, cache)
        assert cleaned["credential_type"] == "Machine"
        assert cleaned["organization"] == "Default"
        assert cleaned["inputs"] == {"username": "admin", "password": "$encrypted$"}
        assert "id" not in cleaned

    def test_exported_job_template_importable(self):
        raw = {
            "id": 10,
            "name": "Deploy",
            "inventory": 42,
            "project": 7,
            "organization": 1,
            "playbook": "deploy.yml",
            "job_type": "run",
            "verbosity": 0,
            "forks": 0,
            "extra_vars": "",
            "url": "/api/...",
            "related": {},
            "summary_fields": {},
            "created": "2025-01-01",
            "modified": "2025-01-01",
        }
        cache = {
            "api/controller/v2/inventories/": {42: "Production"},
            "api/controller/v2/projects/": {7: "Demo Project"},
            "api/controller/v2/organizations/": {1: "Default"},
        }
        cleaned = clean_resource(raw, cache)
        assert cleaned["name"] == "Deploy"
        assert cleaned["inventory"] == "Production"
        assert cleaned["project"] == "Demo Project"
        assert cleaned["organization"] == "Default"
        assert cleaned["playbook"] == "deploy.yml"
        assert "id" not in cleaned
        assert "url" not in cleaned

    def test_user_organization_ids_are_not_exported(self):
        """organization_ids is dropped for users; membership is captured by role_user_assignments export."""
        cleaned = clean_resource(
            {"username": "alice", "organization_ids": [1, 2]},
            {"api/gateway/v1/organizations/": {1: "Default", 2: "Engineering"}},
            "users",
        )

        assert cleaned == {"username": "alice"}

    def test_user_is_platform_auditor_is_not_exported(self):
        """is_platform_auditor is dropped for users; it is captured by role_user_assignments export."""
        cleaned = clean_resource({"username": "alice", "is_platform_auditor": True}, {}, "users")

        assert cleaned == {"username": "alice"}

    def test_organization_fk_uses_the_resource_service_id_space(self):
        cache = {
            "api/controller/v2/organizations/": {10: "Controller Org"},
            "api/gateway/v1/organizations/": {10: "Gateway Org"},
        }

        controller_resource = clean_resource({"name": "Project", "organization": 10}, cache, "projects")
        gateway_team = clean_resource({"name": "Team", "organization": 10}, cache, "teams")
        gateway_user = clean_resource({"username": "alice", "organization_ids": [10]}, cache, "users")

        assert controller_resource["organization"] == "Controller Org"
        assert gateway_team["organization"] == "Gateway Org"
        assert "organizations" not in gateway_user
        assert "organization_ids" not in gateway_user

    def test_project_sync_revision_is_not_exported_as_a_module_input(self):
        cleaned = clean_resource({"name": "Demo", "scm_revision": "abc123"}, {})

        assert cleaned == {"name": "Demo"}

    def test_job_template_legacy_credential_aliases_are_not_exported(self):
        cleaned = clean_resource(
            {"name": "Demo JT", "inventory": "Default", "credential": 1, "vault_credential": 2, "credentials": [1, 2]},
            {},
            "job_templates",
        )

        assert cleaned == {"name": "Demo JT", "inventory": "Default", "credentials": [1, 2]}


def test_default_environment_is_preserved_and_resolved():
    resource = {"name": "Project", "default_environment": 7}
    name_cache = {"api/controller/v2/execution_environments/": {7: "Default EE"}}

    result = clean_resource(resource, name_cache)

    assert result["default_environment"] == "Default EE"


def test_schedule_unified_job_template_is_resolved():
    resource = {"name": "Nightly", "unified_job_template": 11}
    name_cache = {"api/controller/v2/unified_job_templates/": {11: "Deploy"}}

    result = clean_resource(resource, name_cache)

    assert result["unified_job_template"] == "Deploy"


def test_filtered_search_uses_endpoint_agnostic_exact_queries():
    from ansible_collections.ansible.platform.plugins.action.export import ActionModule

    class SearchManager:
        def __init__(self):
            self.calls = []

        def search_api(self, **kwargs):
            self.calls.append(kwargs)
            name = kwargs["query_params"]["name"]
            return {"results": [{"id": name, "name": name}]}

    manager = SearchManager()
    action = ActionModule.__new__(ActionModule)

    result = action._search_resources(manager, "api/gateway/v1/organizations/", "name", ["one", "two"], 10)

    assert [item["name"] for item in result["results"]] == ["one", "two"]
    assert all("or__name" not in call["query_params"] for call in manager.calls)


def test_global_role_definitions_are_non_restorable():
    action = ActionModule.__new__(ActionModule)
    action._prepare_action = Mock(
        return_value={
            "result": {},
            "validated_params": {"role_definitions": ["all"]},
            "manager": Mock(),
        }
    )
    action._display = Mock()
    action._build_name_cache = Mock(return_value={})

    def export_resource(_manager, resource_type, *_args):
        if resource_type != "role_definitions":
            return []
        return [
            {
                "name": "Platform Auditor",
                "content_type": None,
                "permissions": ["awx.view_inventory"],
            },
            {
                "name": "Inventory Admin",
                "content_type": "awx.inventory",
                "permissions": ["awx.view_inventory"],
            },
        ]

    action._export_resource_type = Mock(side_effect=export_resource)

    result = action.run()

    assert result["assets"]["role_definitions"] == [
        {
            "name": "Inventory Admin",
            "content_type": "awx.inventory",
            "permissions": ["awx.view_inventory"],
        }
    ]
    assert result["non_restorable"]["role_definitions"] == [
        {
            "name": "Platform Auditor",
            "content_type": None,
            "permissions": ["awx.view_inventory"],
            "non_restorable_reason": ("Global or system-managed role definitions have no content_type and are expected to exist in the target role catalog."),
        }
    ]


def test_export_without_selection_returns_empty_assets():
    from ansible_collections.ansible.platform.plugins.action.export import ActionModule

    action = ActionModule.__new__(ActionModule)
    action._prepare_action = Mock(return_value={"result": {}, "validated_params": {}, "manager": Mock()})
    action._display = Mock()
    action._build_name_cache = Mock(return_value={})
    action._export_resource_type = Mock()

    result = action.run()

    assert result["assets"] == {}
    action._export_resource_type.assert_not_called()


def test_export_with_selected_resource_ignores_other_resource_types():
    from ansible_collections.ansible.platform.plugins.action.export import ActionModule

    action = ActionModule.__new__(ActionModule)
    action._prepare_action = Mock(
        return_value={
            "result": {},
            "validated_params": {"organizations": ["Default"]},
            "manager": Mock(),
        }
    )
    action._display = Mock()
    action._build_name_cache = Mock(return_value={})
    action._export_resource_type = Mock(return_value=[{"name": "Default"}])

    result = action.run()

    assert result["assets"] == {"organizations": [{"name": "Default"}]}
    assert action._export_resource_type.call_count == 1


def test_empty_name_filter_returns_without_querying():
    manager = Mock()
    action = ActionModule.__new__(ActionModule)

    result = action._search_resources(manager, "api/controller/v2/projects/", "name", [], 10)

    assert result == {"results": []}
    manager.search_api.assert_not_called()


def test_resource_search_failures_propagate():
    manager = Mock()
    manager.search_api.side_effect = RuntimeError("gateway unavailable")
    action = ActionModule.__new__(ActionModule)

    try:
        action._export_resource_type(manager, "projects", "api/controller/v2/projects/", "name", {}, None, 10)
    except RuntimeError as exc:
        assert str(exc) == "gateway unavailable"
    else:
        raise AssertionError("search failure was suppressed")


def test_group_associations_include_hosts_and_children():
    manager = Mock()
    manager.search_api.side_effect = [
        {"results": [{"name": "web01"}]},
        {"results": [{"name": "frontend"}]},
    ]
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()
    cleaned = {"name": "web"}

    action._fetch_associations(manager, "group", {"id": 7}, cleaned, {}, "api/controller/v2/groups/", 10)

    assert cleaned["hosts"] == ["web01"]
    assert cleaned["children"] == ["frontend"]


def test_additional_foreign_keys_are_resolved():
    resource = {"name": "Credential", "user": 7, "team": 8, "signature_validation_credential": 9}
    name_cache = {
        "api/gateway/v1/users/": {7: "admin"},
        "api/gateway/v1/teams/": {8: "Platform"},
        "api/controller/v2/credentials/": {9: "Signing Credential"},
    }

    result = clean_resource(resource, name_cache)

    assert result == {"name": "Credential", "user": "admin", "team": "Platform", "signature_validation_credential": "Signing Credential"}


def test_name_cache_failures_abort_export():
    manager = Mock()
    manager.search_api.side_effect = RuntimeError("cache unavailable")
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()

    with pytest.raises(RuntimeError, match="cache unavailable"):
        action._build_name_cache(manager, 10)


@pytest.mark.parametrize(
    ("target_type", "target_status", "inventory_status", "edge_target", "scope_id", "superuser", "bucket"),
    [
        ("job_template", 200, 200, 12, 2, None, "assets"),
        ("job_template", 200, 200, 12, 2, True, "assets"),
        ("job_template", 200, 200, 12, 2, False, "non_restorable"),
        ("job_template", 403, 200, 12, 2, None, "non_restorable"),
        ("job_template", 200, 403, 12, 2, None, "non_restorable"),
        ("job_template", 200, 200, 99, 2, None, "non_restorable"),
        ("job_template", 200, 200, 12, 3, None, "non_restorable"),
        ("job_template", 401, 200, 12, 2, None, "failed"),
        ("job_template", 500, 200, 12, 2, None, "failed"),
        ("project", 200, 200, 12, 2, None, "assets"),
    ],
)
def test_selected_workflow_uses_visible_graph_dependencies(target_type, target_status, inventory_status, edge_target, scope_id, superuser, bucket):
    workflow_endpoint = "api/controller/v2/workflow_job_templates/"
    target_endpoint = f"api/controller/v2/{target_type}s/5/"
    workflow = {"id": 1, "name": "Release", "organization": 1, "summary_fields": {"organization": {"id": 1, "name": "Release Org"}}}
    nodes = [
        {
            "id": node_id,
            "identifier": identifier,
            "unified_job_template": 5,
            "related": {"unified_job_template": f"/{target_endpoint}"},
            "success_nodes": edges,
            "failure_nodes": [],
            "always_nodes": [],
        }
        for node_id, identifier, edges in ((11, "prepare", [edge_target]), (12, "deploy", []))
    ]
    nodes[0].update(inventory=7, execution_environment=9)

    def search_api(endpoint, **kwargs):
        if endpoint == workflow_endpoint:
            return {"results": [workflow]}
        if endpoint == workflow_endpoint + "1/workflow_nodes/":
            return {"results": nodes}
        if endpoint == target_endpoint:
            if target_status != 200:
                raise APIError("Template lookup failed", status_code=target_status)
            return {
                "id": 5,
                "name": "Deploy",
                "organization": 2,
                "summary_fields": {"organization": {"id": scope_id, "name": "Production"}},
                "ask_credential_on_launch": superuser is not None,
                "ask_instance_groups_on_launch": False,
            }
        if endpoint == "api/controller/v2/me/" and superuser is not None:
            return {"results": [{"is_superuser": superuser}]}
        if endpoint == "api/controller/v2/inventories/7/":
            if inventory_status != 200:
                raise APIError("Inventory lookup failed", status_code=inventory_status)
            return {"id": 7, "name": "Hosts", "organization": 2, "summary_fields": {"organization": {"id": 2, "name": "Production"}}}
        if endpoint == "api/controller/v2/execution_environments/9/":
            return {"id": 9, "name": "Global EE", "organization": None}
        if endpoint.startswith((workflow_endpoint + "1/", "api/controller/v2/workflow_job_template_nodes/")):
            return {"results": []}
        raise AssertionError(f"Unexpected dependency read: {endpoint}")

    manager = Mock()
    manager.search_api.side_effect = search_api
    action = ActionModule.__new__(ActionModule)
    action._display = Mock(verbosity=0)
    action._prepare_action = Mock(return_value={"result": {}, "validated_params": {"workflow_job_templates": ["Release"]}, "manager": manager})

    result = action.run()

    if bucket == "failed":
        assert (result["failed"], result["msg"]) == (True, "Template lookup failed")
        return
    exported = result[bucket]["workflow_job_templates"][0]
    assert (result["failed"], exported["organization"]) == (False, "Release Org")
    if bucket == "assets":
        assert exported["workflow_nodes"][0]["unified_job_template"] == {
            "name": "Deploy",
            "type": target_type,
            "organization": {"name": "Production"},
        }
        assert exported["workflow_nodes"][0]["related"]["success_nodes"] == [{"identifier": "deploy"}]
        assert exported["workflow_nodes"][0]["inventory"] == {"name": "Hosts", "organization": {"name": "Production"}}
        assert exported["workflow_nodes"][0]["execution_environment"] == {"name": "Global EE", "organization": None}
        assert ("credentials" in exported["workflow_nodes"][0]["related"]) == (superuser is True)
    else:
        assert result["assets"] == {}
        assert len(exported["workflow_nodes"]) == 2 and exported["non_restorable_reason"]
        if superuser is False:
            assert "has a credentials prompt whose associations cannot be verified" in exported["non_restorable_reason"]


@pytest.mark.parametrize(
    ("credential_response", "expected_credential", "expected_reason"),
    [
        ({"id": 9, "name": "Webhook Token", "organization": 1}, "Webhook Token", None),
        (APIError("Credential is forbidden", status_code=403), None, "workflow webhook_credential could not be resolved"),
        ({"id": 9, "name": "Webhook Token", "organization": 2}, None, "workflow webhook_credential could not be resolved"),
        ({"id": 9, "name": "123", "organization": 1}, None, "workflow webhook_credential could not be resolved"),
    ],
)
def test_workflow_export_resolves_workflow_level_references(credential_response, expected_credential, expected_reason):
    workflow_endpoint = "api/controller/v2/workflow_job_templates/"
    workflow = {
        "id": 1,
        "name": "Release",
        "organization": 1,
        "summary_fields": {"organization": {"id": 1, "name": "Release Org"}},
        "inventory": 7,
        "webhook_credential": 9,
    }

    def search_api(endpoint, **kwargs):
        if endpoint == workflow_endpoint:
            return {"results": [workflow]}
        if endpoint == "api/controller/v2/inventories/7/":
            return {"id": 7, "name": "Hosts", "organization": 1}
        if endpoint == "api/controller/v2/credentials/9/":
            if isinstance(credential_response, APIError):
                raise credential_response
            return credential_response
        if endpoint.startswith(f"{workflow_endpoint}1/"):
            return {"results": []}
        raise AssertionError(f"Unexpected dependency read: {endpoint}")

    manager = Mock()
    manager.search_api.side_effect = search_api
    action = ActionModule.__new__(ActionModule)
    action._display = Mock(verbosity=0)
    action._prepare_action = Mock(return_value={"result": {}, "validated_params": {"workflow_job_templates": ["Release"]}, "manager": manager})

    result = action.run()

    bucket = "assets" if expected_reason is None else "non_restorable"
    exported = result[bucket]["workflow_job_templates"][0]
    assert (exported["organization"], exported["inventory"], exported.get("webhook_credential"), exported.get("non_restorable_reason")) == (
        "Release Org",
        "Hosts",
        expected_credential,
        expected_reason,
    )


@pytest.mark.parametrize(
    ("survey_enabled", "status", "bucket"),
    [(True, 403, "non_restorable"), (True, 404, "non_restorable"), (False, 403, "assets"), (True, 200, "assets")],
)
def test_workflow_export_requires_a_readable_enabled_survey(monkeypatch, survey_enabled, status, bucket):
    workflow_endpoint = "api/controller/v2/workflow_job_templates/"
    workflow = {"id": 1, "name": "Release", "survey_enabled": survey_enabled}
    survey = {"name": "Release inputs", "spec": [{"variable": "release_version", "required": True}]}
    nodes = [{"identifier": "deploy"}]
    monkeypatch.setattr(
        "ansible_collections.ansible.platform.plugins.action.export.export_workflow_nodes",
        lambda manager, workflow_id, max_objects: (nodes, []),
    )

    def search_api(endpoint, **kwargs):
        if endpoint == workflow_endpoint:
            return {"results": [workflow]}
        if endpoint == f"{workflow_endpoint}1/survey_spec/":
            if status != 200:
                raise APIError("Survey lookup denied or missing", status_code=status)
            return survey
        return {"results": []}

    manager = Mock()
    manager.search_api.side_effect = search_api
    action = ActionModule.__new__(ActionModule)
    action._display = Mock(verbosity=0)
    action._prepare_action = Mock(return_value={"result": {}, "validated_params": {"workflow_job_templates": ["Release"]}, "manager": manager})

    result = action.run()

    exported = result[bucket]["workflow_job_templates"][0]
    assert (exported["workflow_nodes"], exported.get("survey_spec"), exported.get("non_restorable_reason")) == (
        nodes,
        survey if status == 200 else None,
        "workflow survey_spec could not be read for the enabled survey" if bucket == "non_restorable" else None,
    )
    if bucket == "non_restorable":
        assert result["assets"] == {}


@pytest.mark.parametrize("accessible", [True, False])
@pytest.mark.parametrize(
    ("target_type", "collection", "target"),
    [
        ("workflow_approval", "workflow_approval_templates", {"name": "Approve deployment", "description": "", "timeout": 0}),
        ("system_job_template", "system_job_templates", {"name": "Cleanup Job Details"}),
    ],
)
def test_workflow_export_target_without_organization(accessible, target_type, collection, target):
    target_endpoint = f"api/controller/v2/{collection}/21/"
    node = {
        "id": 11,
        "identifier": "approve",
        "unified_job_template": 21,
        "related": {"unified_job_template": f"/{target_endpoint}"},
        "success_nodes": [],
        "failure_nodes": [],
        "always_nodes": [],
    }

    def search_api(endpoint, **kwargs):
        if endpoint == "api/controller/v2/workflow_job_templates/1/workflow_nodes/":
            return {"results": [node]}
        if endpoint == target_endpoint:
            if not accessible:
                raise APIError("Target lookup failed", status_code=403)
            return {"id": 21, **target}
        if endpoint.startswith("api/controller/v2/workflow_job_template_nodes/11/"):
            return {"results": []}
        raise AssertionError(f"Unexpected dependency read: {endpoint}")

    manager = Mock()
    manager.search_api.side_effect = search_api
    nodes, reasons = export_workflow_nodes(manager, 1, 10)

    assert (nodes[0].get("unified_job_template"), reasons) == (
        ({"type": target_type, **target}, []) if accessible else (None, ["node 'approve' has an unresolved or unsupported template target"])
    )


def test_workflow_export_rejects_boolean_node_id():
    manager = Mock()
    manager.search_api.return_value = {"results": [{"id": True, "identifier": "deploy"}]}

    with pytest.raises(ValueError, match="Invalid workflow node ID"):
        export_workflow_nodes(manager, 1, 10)


def test_name_cache_loads_gateway_and_controller_organizations():
    manager = Mock()
    manager.search_api.return_value = {"results": [{"id": 10, "name": "Org"}]}
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()

    cache = action._build_name_cache(manager, 10)

    assert "api/controller/v2/organizations/" in cache
    assert "api/gateway/v1/organizations/" in cache
    organization_endpoints = {call.kwargs["endpoint"] for call in manager.search_api.call_args_list if "organizations/" in call.kwargs["endpoint"]}
    assert organization_endpoints == {"api/controller/v2/organizations/", "api/gateway/v1/organizations/"}


@pytest.mark.parametrize("reference,expected", [("42", 42), ("Deploy++Org", 42)])
def test_export_resolves_non_name_selectors(reference, expected):
    """Export numeric IDs and named URLs through the appropriate ID query."""
    from ansible_collections.ansible.platform.plugins.action.export import ActionModule

    manager = MagicMock()
    manager.lookup_resource_id.return_value = 42
    manager.search_api.return_value = {"results": [{"id": 42, "name": "Deploy"}]}
    action = ActionModule.__new__(ActionModule)
    result = action._search_resources(manager, "api/controller/v2/projects/", "name", [reference], 10)
    assert result == {"results": [{"id": 42, "name": "Deploy"}]}
    manager.search_api.assert_called_once_with(endpoint="api/controller/v2/projects/", query_params={"id": expected}, return_all=True, max_objects=10)
    if "++" in reference:
        manager.lookup_resource_id.assert_called_once_with("projects", "name", reference, service="controller")
    else:
        manager.lookup_resource_id.assert_not_called()


def test_managed_gateway_organization_is_exported():
    manager = Mock()
    manager.search_api.return_value = {"results": [{"id": 1, "name": "Default", "description": "", "managed": True}]}
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()

    exported = action._export_resource_type(
        manager,
        "organizations",
        "api/gateway/v1/organizations/",
        "name",
        {},
        None,
        10,
    )

    assert exported == [{"name": "Default", "description": ""}]


def test_managed_credential_type_is_still_skipped():
    manager = Mock()
    manager.search_api.return_value = {"results": [{"id": 1, "name": "Machine", "managed": True}]}
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()

    exported = action._export_resource_type(
        manager,
        "credential_types",
        "api/controller/v2/credential_types/",
        "name",
        {},
        None,
        10,
    )

    assert exported == []


def test_credential_owner_associations_are_flattened():
    manager = Mock()
    manager.search_api.side_effect = [
        {"results": [{"username": "alice"}]},
        {"results": [{"name": "Build Team"}]},
    ]
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()
    cleaned = {"name": "Build Credential"}

    action._fetch_associations(
        manager,
        "credentials",
        {"id": 5},
        cleaned,
        {},
        "api/controller/v2/credentials/",
        10,
    )

    assert cleaned["user"] == "alice"
    assert cleaned["team"] == "Build Team"


def test_instance_group_instances_are_not_exported():
    manager = Mock()
    manager.search_api.return_value = {"results": [{"name": "node-1"}]}
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()
    cleaned = {"name": "Execution"}

    action._fetch_associations(
        manager,
        "instance_groups",
        {"id": 9},
        cleaned,
        {},
        "api/controller/v2/instance_groups/",
        10,
    )

    assert "instances" not in cleaned


def test_export_normalizes_import_sensitive_fields():
    credential = clean_resource(
        {
            "name": "Credential",
            "organization": 1,
            "user": "alice",
            "cloud": True,
            "kind": "ssh",
            "kubernetes": False,
        },
        {"api/controller/v2/organizations/": {1: "Default"}},
        "credentials",
    )
    assert credential == {"name": "Credential", "organization": "Default"}

    execution_environment = clean_resource({"name": "EE", "pull": ""}, {}, "execution_environments")
    assert execution_environment == {"name": "EE"}

    project = clean_resource({"name": "Manual", "scm_type": ""}, {}, "projects")
    assert project["scm_type"] == "manual"
    assert project["wait"] is False

    job_template = clean_resource(
        {"name": "JT", "inventory": None, "extra_vars": '{"answer": 42}'},
        {},
        "job_templates",
    )
    assert job_template["extra_vars"] == {"answer": 42}
    assert job_template["ask_inventory_on_launch"] is True

    inventory_source = clean_resource({"name": "Source", "source_vars": "---\nkey: value\n"}, {}, "inventory_sources")
    assert inventory_source["source_vars"] == {"key": "value"}


def test_masked_authenticator_configuration_is_detected():
    action = ActionModule.__new__(ActionModule)
    assert action._contains_masked_secret({"nested": [{"SECRET": "$encrypted$"}]})
    assert not action._contains_masked_secret({"PUBLIC_KEY": "public"})


def test_user_authenticator_references_are_exported_by_name():
    raw = {
        "username": "alice",
        "authenticator_uid": "alice",
        "authenticators": [7],
        "associated_authenticators": {"7": {"uid": "alice"}},
    }
    result = clean_resource(
        raw,
        {"api/gateway/v1/authenticators/": {7: "Local Database Authenticator"}},
        "users",
    )

    assert "authenticators" not in result
    assert "authenticator_uid" not in result
    assert result["associated_authenticators"] == {"name:Local Database Authenticator": {"uid": "alice"}}


def test_role_user_assignment_resolves_gateway_object_name_from_role_content_type():
    manager = Mock()
    manager.search_api.side_effect = [
        {
            "results": [
                {
                    "summary_fields": {
                        "role_definition": {"id": 4, "name": "Organization Admin"},
                        "user": {"username": "alice"},
                        "content_object": {"id": 10, "name": "Engineering"},
                    },
                    "object_ansible_id": "source-org-uuid",
                }
            ]
        },
        {"results": [{"id": 4, "name": "Organization Admin", "content_type": "shared.organization"}]},
        {"results": [{"id": 10, "name": "Engineering"}]},
    ]
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()

    result = action._export_role_assignments(
        manager,
        "role_user_assignments",
        "api/gateway/v1/role_user_assignments/",
        None,
        {},
        100,
    )

    assert result == [
        {
            "role_definition": "Organization Admin",
            "user": "alice",
            "object_name": "Engineering",
            "object_type": "organizations",
        }
    ]


@pytest.mark.parametrize("team_organization", ["Platform Org", None])
def test_role_team_assignment_requires_portable_team_organization(team_organization):
    manager = Mock()
    manager.search_api.side_effect = [
        {
            "results": [
                {
                    "summary_fields": {
                        "role_definition": {"id": 3, "name": "Team Admin"},
                        "team": {"name": "Platform", "organization": 99},
                        "content_object": {"id": 20, "name": "Engineering"},
                    },
                    "object_ansible_id": "source-team-uuid",
                }
            ]
        },
        {"results": [{"id": 3, "name": "Team Admin", "content_type": "shared.team"}]},
        {"results": [{"id": 20, "name": "Engineering"}]},
    ]
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()
    name_cache = {"api/gateway/v1/organizations/": {99: team_organization}} if team_organization else {}

    result = action._export_role_assignments(
        manager,
        "role_team_assignments",
        "api/gateway/v1/role_team_assignments/",
        None,
        name_cache,
        100,
    )

    principal = {"role_definition": "Team Admin", "team": "Platform"}
    if team_organization:
        assert result == [dict(principal, team_organization=team_organization, assignment_objects=[{"name": "Engineering", "type": "teams"}])]
    else:
        assert (result, getattr(action, "_non_restorable_role_assignments", [])) == (
            [],
            [dict(principal, non_restorable_reason="team organization could not be resolved to a portable name")],
        )


def test_role_assignment_export_partitions_unresolved_references():
    principal = {"user": "alice", "role_definition": "Team Admin"}
    summary = {"role_definition": {"name": "Team Admin", "content_type": "shared.team"}, "user": {"username": "alice"}}
    manager = Mock()
    manager.search_api.side_effect = [
        {
            "results": [
                {"summary_fields": summary, "object_id": 10},
                {"summary_fields": summary, "object_id": 20},
                {"summary_fields": summary, "object_id": 30, "object_ansible_id": "team-uuid"},
            ]
        },
        {"results": []},
        {"results": [{"id": 10, "name": "Engineering", "organization": 99}]},
    ]
    action = ActionModule.__new__(ActionModule)
    action._display = Mock()

    exported = action._export_role_assignments(manager, "role_user_assignments", "api/gateway/v1/role_user_assignments/", None, {}, 100)

    assert (exported, action._non_restorable_role_assignments) == (
        [dict(principal, object_ansible_id="team-uuid")],
        [
            dict(principal, object_id=10, non_restorable_reason="object organization could not be resolved to a portable name"),
            dict(principal, object_id=20, non_restorable_reason="object reference could not be converted to a portable name"),
        ],
    )
