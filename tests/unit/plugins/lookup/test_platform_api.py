import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from ansible.constants import config as ansible_config
from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.doc_fragments.auth_lookup import ModuleDocFragment
from ansible_collections.ansible.platform.plugins.lookup import platform_api
from ansible_collections.ansible.platform.plugins.plugin_utils.manager import process_manager
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformService

PLUGIN_NAME = "ansible.platform.platform_api_env_test"
ENV_NAMES = (
    "GATEWAY_HOSTNAME",
    "AAP_HOSTNAME",
    "GATEWAY_USERNAME",
    "AAP_USERNAME",
    "GATEWAY_PASSWORD",
    "AAP_PASSWORD",
    "GATEWAY_API_TOKEN",
    "AAP_TOKEN",
    "GATEWAY_VERIFY_SSL",
    "AAP_VALIDATE_CERTS",
    "GATEWAY_REQUEST_TIMEOUT",
    "AAP_REQUEST_TIMEOUT",
    "AAP_MAX_RETRIES",
    "AAP_RETRY_BACKOFF_FACTOR",
    "GATEWAY_HOST",
)


def _new_lookup_plugin():
    options = yaml.safe_load(platform_api.DOCUMENTATION)["options"]
    options.update(yaml.safe_load(ModuleDocFragment.DOCUMENTATION)["options"])
    options.pop("_terms")
    ansible_config.initialize_plugin_configuration_definitions("lookup", PLUGIN_NAME, options)

    plugin = platform_api.LookupModule()
    plugin._load_name = PLUGIN_NAME
    return plugin


def _stub_client(monkeypatch, search_api):
    client = Mock(search_api=search_api, _process=None)
    spawn = Mock(return_value=(client, None))
    monkeypatch.setattr(process_manager, "spawn_ephemeral_client", spawn)
    monkeypatch.setattr(process_manager.ProcessManager, "terminate_manager_process", lambda process: None)
    return spawn


def _run_lookup(monkeypatch, env, variables=None, **kwargs):
    for env_name in ENV_NAMES:
        monkeypatch.delenv(env_name, raising=False)
    for env_name, value in env.items():
        monkeypatch.setenv(env_name, value)

    spawn = _stub_client(monkeypatch, Mock(return_value={"results": []}))
    _new_lookup_plugin().run(["users"], variables=variables, **kwargs)
    return spawn.call_args.args[1]


def _assert_config(config, **expected):
    assert {field: getattr(config, field) for field in expected} == expected


def test_exported_gateway_variables_reach_manager_config(monkeypatch):
    config = _run_lookup(
        monkeypatch,
        {
            "GATEWAY_HOSTNAME": "https://gateway.example.com",
            "GATEWAY_USERNAME": "admin",
            "GATEWAY_PASSWORD": "secret",
            "GATEWAY_VERIFY_SSL": "false",
            "GATEWAY_API_TOKEN": "token-value",
            "GATEWAY_REQUEST_TIMEOUT": "4.5",
        },
    )

    _assert_config(
        config,
        base_url="https://gateway.example.com",
        username="admin",
        password="secret",
        oauth_token="token-value",
        verify_ssl=False,
        request_timeout=4.5,
    )


def test_aap_environment_aliases_are_fallbacks(monkeypatch):
    config = _run_lookup(
        monkeypatch,
        {
            "AAP_HOSTNAME": "https://legacy.example.com",
            "AAP_USERNAME": "legacy-admin",
            "AAP_PASSWORD": "legacy-secret",
            "AAP_VALIDATE_CERTS": "true",
            "AAP_TOKEN": "legacy-token",
            "AAP_REQUEST_TIMEOUT": "9",
        },
    )

    _assert_config(
        config,
        base_url="https://legacy.example.com",
        username="legacy-admin",
        password="legacy-secret",
        oauth_token="legacy-token",
        verify_ssl=True,
        request_timeout=9.0,
    )


def test_gateway_environment_takes_precedence_over_aap_aliases(monkeypatch):
    config = _run_lookup(
        monkeypatch,
        {
            "GATEWAY_HOSTNAME": "https://gateway.example.com",
            "AAP_HOSTNAME": "https://legacy.example.com",
            "GATEWAY_USERNAME": "gateway-user",
            "AAP_USERNAME": "legacy-user",
            "GATEWAY_PASSWORD": "gateway-secret",
            "AAP_PASSWORD": "legacy-secret",
            "GATEWAY_API_TOKEN": "gateway-token",
            "AAP_TOKEN": "legacy-token",
            "GATEWAY_VERIFY_SSL": "false",
            "AAP_VALIDATE_CERTS": "true",
            "GATEWAY_REQUEST_TIMEOUT": "4.5",
            "AAP_REQUEST_TIMEOUT": "9",
        },
    )

    _assert_config(
        config,
        base_url="https://gateway.example.com",
        username="gateway-user",
        password="gateway-secret",
        oauth_token="gateway-token",
        verify_ssl=False,
        request_timeout=4.5,
    )


def test_explicit_lookup_options_override_environment(monkeypatch):
    config = _run_lookup(
        monkeypatch,
        {
            "GATEWAY_HOSTNAME": "https://environment.example.com",
            "GATEWAY_USERNAME": "environment-user",
            "GATEWAY_VERIFY_SSL": "false",
        },
        host="https://explicit.example.com",
        username="explicit-user",
        verify_ssl=True,
    )

    _assert_config(config, base_url="https://explicit.example.com", username="explicit-user", verify_ssl=True)


def test_gateway_host_legacy_spelling_is_not_used(monkeypatch):
    config = _run_lookup(monkeypatch, {"GATEWAY_HOST": "https://old-name.example.com"})

    assert config.base_url == "https://localhost/"


@pytest.mark.parametrize(
    ("variables", "options", "expected"),
    [
        ({}, {}, (6, 5)),
        ({"aap_max_retries": 4, "retry_backoff_factor": 3}, {"max_retries": 0}, (0, 3)),
    ],
)
def test_retry_settings_reach_manager_config(monkeypatch, variables, options, expected):
    config = _run_lookup(monkeypatch, {"AAP_MAX_RETRIES": "6", "AAP_RETRY_BACKOFF_FACTOR": "5"}, variables=variables, **options)

    assert (config.max_retries, config.retry_backoff_factor) == expected


@pytest.mark.parametrize("value", [False, -1])
def test_lookup_rejects_invalid_retry_counts(monkeypatch, value):
    spawn = _stub_client(monkeypatch, Mock())

    with pytest.raises(AnsibleError, match="aap_max_retries must be an integer"):
        _new_lookup_plugin().run(["users"], max_retries=value)

    spawn.assert_not_called()


@pytest.fixture
def api(monkeypatch):
    manager = PlatformService.__new__(PlatformService)
    manager.base_url = "https://gateway.example.com"
    manager.api_versions = {}
    manager._detect_service_version = {"gateway": "1", "controller": "7", "eda": "1"}.__getitem__
    manager.record_activity = lambda: None
    manager._make_request = Mock(return_value=SimpleNamespace(json=lambda: {"results": []}))
    _stub_client(monkeypatch, manager.search_api)
    return manager


@pytest.mark.parametrize(
    ("endpoint", "service", "expected_path"),
    [
        # Existing registered controller resources
        ("instances", None, "/api/controller/v7/instances/"),
        ("/instances/42", None, "/api/controller/v7/instances/42/"),
        ("instances?enabled=true", None, "/api/controller/v7/instances?enabled=true"),
        ("job_templates", None, "/api/controller/v7/job_templates/"),
        ("instance_groups", None, "/api/controller/v7/instance_groups/"),
        ("workflow_job_templates", None, "/api/controller/v7/workflow_job_templates/"),
        # New registered controller resources
        ("ad_hoc_commands/42", None, "/api/controller/v7/ad_hoc_commands/42/"),
        ("hosts", None, "/api/controller/v7/hosts/"),
        ("inventories", None, "/api/controller/v7/inventories/"),
        ("groups", None, "/api/controller/v7/groups/"),
        ("credentials", None, "/api/controller/v7/credentials/"),
        ("credential_types", None, "/api/controller/v7/credential_types/"),
        ("credential_input_sources", None, "/api/controller/v7/credential_input_sources/"),
        ("execution_environments", None, "/api/controller/v7/execution_environments/"),
        ("inventory_sources", None, "/api/controller/v7/inventory_sources/"),
        ("jobs", None, "/api/controller/v7/jobs/"),
        ("labels", None, "/api/controller/v7/labels/"),
        ("notification_templates", None, "/api/controller/v7/notification_templates/"),
        ("schedules", None, "/api/controller/v7/schedules/"),
        ("workflow_approvals", None, "/api/controller/v7/workflow_approvals/"),
        ("workflow_job_template_nodes", None, "/api/controller/v7/workflow_job_template_nodes/"),
        ("workflow_jobs/42", None, "/api/controller/v7/workflow_jobs/42/"),
        # Existing registered EDA resources
        ("activations", None, "/api/eda/v1/activations/"),
        ("decision-environments", None, "/api/eda/v1/decision-environments/"),
        # EDA API paths and underscore aliases
        ("decision_environments", None, "/api/eda/v1/decision-environments/"),
        ("eda_credentials", None, "/api/eda/v1/eda-credentials/"),
        ("event_streams", None, "/api/eda/v1/event-streams/"),
        ("eda-credentials", None, "/api/eda/v1/eda-credentials/"),
        ("event-streams", None, "/api/eda/v1/event-streams/"),
        ("credential-input-sources", None, "/api/eda/v1/credential-input-sources/"),
        ("credential-types", None, "/api/eda/v1/credential-types/"),
        ("activation-instances", None, "/api/eda/v1/activation-instances/"),
        ("activation_instances", None, "/api/eda/v1/activation-instances/"),
        ("audit-rules", None, "/api/eda/v1/audit-rules/"),
        ("audit_rules", None, "/api/eda/v1/audit-rules/"),
        ("rulebooks", None, "/api/eda/v1/rulebooks/"),
        # Prefix stripping — controller_* and eda_*
        ("controller_projects", None, "/api/controller/v7/projects/"),
        ("eda_projects", None, "/api/eda/v1/projects/"),
        ("controller_projects/42", None, "/api/controller/v7/projects/42/"),
        ("/controller_projects/42", None, "/api/controller/v7/projects/42/"),
        ("/eda_decision_environments/42", None, "/api/eda/v1/decision-environments/42/"),
        ("eda_credential_types", None, "/api/eda/v1/credential-types/"),
        # Matching explicit service keeps prefix stripping; a conflicting service takes precedence.
        ("controller_projects", "controller", "/api/controller/v7/projects/"),
        ("eda_projects", "eda", "/api/eda/v1/projects/"),
        ("/eda_event_streams/42/?name=test", "eda", "/api/eda/v1/event-streams/42/?name=test"),
        ("controller_projects", "gateway", "/api/gateway/v1/controller_projects/"),
        ("decision_environments", "eda", "/api/eda/v1/decision-environments/"),
        # Ambiguous resources default to gateway
        ("projects", None, "/api/gateway/v1/projects/"),
        # Explicit service, gateway defaults, full paths
        ("instances", "gateway", "/api/gateway/v1/instances/"),
        ("organizations", "eda", "/api/eda/v1/organizations/"),
        ("organizations", None, "/api/gateway/v1/organizations/"),
        ("custom_endpoint", None, "/api/gateway/v1/custom_endpoint/"),
        ("/api/eda/v1/organizations/", "controller", "/api/eda/v1/organizations/"),
        ("api/controller/v2/instances/", "eda", "/api/controller/v2/instances/"),
    ],
)
def test_platform_api_routes_endpoints(api, endpoint, service, expected_path):
    lookup = _new_lookup_plugin()
    options = {"service": service} if service else {}

    lookup.run([endpoint], **options)
    assert api._make_request.call_args.args[1] == api.base_url + expected_path


def test_gateway_api_redirects_to_platform_api(tmp_path):
    collection = tmp_path / "ansible_collections" / "ansible" / "platform"
    collection.parent.mkdir(parents=True)
    collection.symlink_to(Path(__file__).resolve().parents[4], target_is_directory=True)
    old_name = "ansible.platform.gateway_api"
    new_name = "ansible.platform.platform_api"
    docs = subprocess.run(
        [sys.executable, "-m", "ansible.cli.doc", "-t", "lookup", "-j", old_name, new_name],
        env={**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(tmp_path), "ANSIBLE_HOME": str(tmp_path)},
        check=True,
        capture_output=True,
        text=True,
    )
    resolved = json.loads(docs.stdout)

    assert resolved[old_name]["doc"]["filename"] == resolved[new_name]["doc"]["filename"]


@pytest.mark.parametrize("max_objects", [0, 5])
def test_platform_api_forwards_pagination_options_and_returns_ids(monkeypatch, max_objects):
    search_api = Mock(return_value={"results": [{"id": 42}, {"id": 43}]})
    _stub_client(monkeypatch, search_api)
    filters = {"enabled": True}

    assert _new_lookup_plugin().run(["instances"], query_params=filters, return_all=True, max_objects=max_objects, return_ids=True) == ["42", "43"]
    search_api.assert_called_once_with(endpoint="instances", query_params=filters, return_all=True, max_objects=max_objects, service="controller")


@pytest.mark.parametrize("invalid_value", [None, [], [42, None]])
def test_platform_api_rejects_empty_query_values_before_spawning_manager(monkeypatch, invalid_value):
    spawn = _stub_client(monkeypatch, Mock())

    with pytest.raises(AnsibleError, match="Query filter 'id__in' has an empty value"):
        _new_lookup_plugin().run(["instances"], query_params={"id__in": invalid_value})

    spawn.assert_not_called()


def test_platform_api_reports_request_error(monkeypatch):
    _stub_client(monkeypatch, Mock(side_effect=RuntimeError("request failed")))

    with pytest.raises(AnsibleError, match="API request failed for 'instances': request failed"):
        _new_lookup_plugin().run(["instances"])
