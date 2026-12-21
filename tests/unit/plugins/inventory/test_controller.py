from unittest.mock import MagicMock

import pytest
import yaml
from ansible.constants import config as ansible_config
from ansible.errors import AnsibleOptionsError, AnsibleParserError
from ansible.inventory.data import InventoryData
from ansible.parsing.dataloader import DataLoader
from ansible_collections.ansible.platform.plugins.doc_fragments.auth_lookup import ModuleDocFragment
from ansible_collections.ansible.platform.plugins.inventory import controller as controller_inventory
from ansible_collections.ansible.platform.plugins.inventory.controller import InventoryModule
from ansible_collections.ansible.platform.plugins.plugin_utils.manager import process_manager

SCRIPT = {
    "all": {"vars": {"inventory_level": "top"}, "children": ["ungrouped", "parent"]},
    "ungrouped": {"hosts": ["lonely"]},
    "parent": {"hosts": ["db1"], "children": ["child"], "vars": {"tier": "parent"}},
    "child": {"hosts": ["web1"], "vars": {"tier": "child"}},
    "_meta": {
        "hostvars": {
            "web1": {"role": "web", "remote_tower_id": 1},
            "db1": {"role": "db", "remote_tower_id": 2},
            "lonely": {},
        }
    },
}
CONFIG = {"version": "4.9.0", "ansible_version": "2.16.0", "license_info": {"license_type": "enterprise"}}


@pytest.fixture
def plugin():
    module = InventoryModule()
    module.inventory = InventoryData()
    return module


@pytest.fixture
def client(monkeypatch):
    fake = MagicMock()

    def search_api(endpoint, query_params=None, service="gateway"):
        return CONFIG if endpoint == "config/" else SCRIPT

    fake.search_api.side_effect = search_api
    spawn = MagicMock(return_value=(fake, None))
    monkeypatch.setattr(process_manager, "spawn_ephemeral_client", spawn)
    monkeypatch.setattr(process_manager.ProcessManager, "terminate_manager_process", MagicMock())
    fake.spawn = spawn
    return fake


def set_options(module, monkeypatch, **options):
    defaults = {
        "host": "https://aap.example.com",
        "username": "admin",
        "password": "secret",
        "oauth_token": None,
        "verify_ssl": False,
        "request_timeout": None,
        "aap_max_retries": None,
        "aap_retry_backoff_factor": None,
        "inventory_id": 42,
        "include_metadata": False,
    }
    defaults.update(options)
    monkeypatch.setattr(module, "get_option", lambda name: defaults[name])
    monkeypatch.setattr(module, "_read_config_data", lambda path: None)
    monkeypatch.setattr(module, "set_options", lambda *a, **kw: None)


@pytest.mark.parametrize(
    ("path", "expected", "env_only"),
    [
        ("@controller_inventory", True, True),
        ("@tower_inventory", True, True),
        ("controller.yml", True, False),
        ("my_controller_inventory.yaml", True, False),
        ("tower.yml", True, False),
        ("tower_inventory.yaml", True, False),
        ("inventory.yml", False, False),
    ],
)
def test_verify_file(tmp_path, path, expected, env_only):
    module = InventoryModule()
    if not path.startswith("@"):
        (tmp_path / path).write_text("plugin: ansible.platform.controller\n")
        path = str(tmp_path / path)
    assert module.verify_file(path) is expected
    assert module.no_config_file_supplied is env_only


def test_verify_file_rejects_missing_file(tmp_path):
    assert InventoryModule().verify_file(str(tmp_path / "controller.yml")) is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (42, "42"),
        ("42", "42"),
        ("Demo Inventory++Default", "Demo%20Inventory++Default"),
        ("a%2Fb++Default", "a%252Fb++Default"),
        ("Spe#cial & ?% x[+]y++My Org", "Spe%23cial%20%26%20%3F%25%20x[+]y++My%20Org"),
        ("Spe#cial %26 %3F% x[+]y++Default", "Spe%23cial%20%2526%20%253F%25%20x[+]y++Default"),
        ("ünï++Default", "%C3%BCn%C3%AF++Default"),
        # A literal "%" written as "%25" survives Controller's extra decoding pass.
        ("Demo%2520Inventory++Default", "Demo%252520Inventory++Default"),
    ],
)
def test_inventory_id(plugin, monkeypatch, value, expected):
    set_options(plugin, monkeypatch, inventory_id=value)
    assert plugin._inventory_id() == expected


@pytest.mark.parametrize("inventory_id", ["a/b++Default", "Demo++a/b"])
def test_raw_slash_rejected_before_connecting(plugin, client, monkeypatch, inventory_id):
    set_options(plugin, monkeypatch, inventory_id=inventory_id)
    with pytest.raises(AnsibleOptionsError, match="inventory_id.*%2F"):
        plugin.parse(plugin.inventory, None, "controller.yml")
    client.spawn.assert_not_called()


def test_inventory_id_rejects_unconvertible_value(plugin, monkeypatch):
    set_options(plugin, monkeypatch, inventory_id={"bad": "value"})
    with pytest.raises(AnsibleOptionsError, match="Invalid type for configuration option inventory_id"):
        plugin._inventory_id()


def test_parse_populates_groups_hosts_and_vars(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch)
    plugin.parse(plugin.inventory, None, "controller.yml")

    client.search_api.assert_called_once_with(
        endpoint="inventories/42/script/",
        query_params={"hostvars": "1", "towervars": "1", "all": "1"},
        service="controller",
    )
    groups = plugin.inventory.groups
    assert {h.name for h in groups["parent"].get_hosts()} == {"db1", "web1"}
    assert [g.name for g in groups["parent"].child_groups] == ["child"]
    assert [h.name for h in groups["child"].hosts] == ["web1"]
    assert [h.name for h in groups["ungrouped"].hosts] == ["lonely"]
    assert groups["parent"].vars == {"tier": "parent"}
    assert groups["all"].vars == {"inventory_level": "top"}
    assert plugin.inventory.hosts["web1"].vars["role"] == "web"
    assert plugin.inventory.hosts["db1"].vars["remote_tower_id"] == 2
    assert "controller_metadata" not in groups["all"].vars


def test_parse_builds_gateway_config_and_closes_client(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch, oauth_token={"token": "abc123"}, request_timeout=5, verify_ssl=True)
    plugin.parse(plugin.inventory, None, "controller.yml")

    config = client.spawn.call_args.args[1]
    assert config.base_url.startswith("https://aap.example.com")
    assert config.oauth_token == "abc123"
    assert config.request_timeout == 5.0
    assert config.verify_ssl is True
    assert config.connection_mode == "direct"
    client.shutdown_manager.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize(("verify_ssl", "expected"), [(None, True), (True, True), (False, False)])
def test_verify_ssl_defaults_to_enabled(plugin, client, monkeypatch, verify_ssl, expected):
    set_options(plugin, monkeypatch, verify_ssl=verify_ssl)
    plugin.parse(plugin.inventory, None, "controller.yml")
    assert client.spawn.call_args.args[1].verify_ssl is expected


@pytest.mark.parametrize(
    "credentials",
    [
        {"username": None, "password": None},
        {"username": "admin", "password": None},
        {"username": None, "password": "secret"},
        {"username": "", "password": "", "oauth_token": {"token": ""}},
    ],
)
def test_missing_credentials_raise_before_connecting(plugin, client, monkeypatch, credentials):
    set_options(plugin, monkeypatch, **credentials)
    with pytest.raises(AnsibleParserError, match="No Controller credentials provided"):
        plugin.parse(plugin.inventory, None, "controller.yml")
    client.spawn.assert_not_called()


def test_token_without_username_is_enough(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch, username=None, password=None, oauth_token="abc123")
    plugin.parse(plugin.inventory, None, "controller.yml")
    assert client.spawn.call_args.args[1].oauth_token == "abc123"


def test_retry_aliases_from_inventory_file_reach_gateway_config(plugin, client, tmp_path):
    options = yaml.safe_load(controller_inventory.DOCUMENTATION)["options"]
    options.update(yaml.safe_load(ModuleDocFragment.DOCUMENTATION)["options"])
    plugin._load_name = "ansible.platform.controller_alias_test"
    plugin._redirected_names = []
    ansible_config.initialize_plugin_configuration_definitions("inventory", plugin._load_name, options)

    path = tmp_path / "controller.yml"
    path.write_text("plugin: ansible.platform.controller\ninventory_id: 42\noauth_token: test\nmax_retries: 0\nretry_backoff_factor: 3\n")
    plugin.parse(plugin.inventory, DataLoader(), str(path))

    config = client.spawn.call_args.args[1]
    assert config.max_retries == 0
    assert config.retry_backoff_factor == 3


def test_legacy_option_names_are_rejected(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch)
    monkeypatch.setattr(plugin, "_read_config_data", lambda path: {"plugin": "ansible.platform.controller", "aap_token": "x", "aap_request_timeout": 3})
    with pytest.raises(AnsibleParserError, match=r"aap_request_timeout \(use request_timeout\), aap_token \(use oauth_token\)"):
        plugin.parse(plugin.inventory, None, "controller.yml")
    client.spawn.assert_not_called()


def test_include_metadata(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch, include_metadata=True)
    plugin.parse(plugin.inventory, None, "controller.yml")

    client.search_api.assert_any_call(endpoint="config/", query_params=None, service="controller")
    expected = {"license_type": "enterprise", "version": "4.9.0", "ansible_version": "2.16.0"}
    assert plugin.inventory.groups["all"].vars["controller_metadata"] == expected
    assert plugin.inventory.groups["all"].vars["tower_metadata"] == expected


@pytest.mark.parametrize("config", [{"license_info": None}, {"license_info": {}}, {}])
def test_include_metadata_without_license_type(plugin, client, monkeypatch, config):
    set_options(plugin, monkeypatch, include_metadata=True)
    client.search_api.side_effect = lambda endpoint, query_params=None, service="gateway": config if endpoint == "config/" else SCRIPT
    plugin.parse(plugin.inventory, None, "controller.yml")

    expected = {"license_type": "unknown", "version": "unknown", "ansible_version": "unknown"}
    assert plugin.inventory.groups["all"].vars["controller_metadata"] == expected


def test_api_error_is_parser_error_and_client_is_closed(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch)
    client.search_api.side_effect = RuntimeError("404 Not Found")

    with pytest.raises(AnsibleParserError, match=r"Failed to read 'inventories/42/script/' from Controller: 404 Not Found"):
        plugin.parse(plugin.inventory, None, "controller.yml")
    client.shutdown_manager.assert_called_once()
    client.close.assert_called_once()


def test_connection_failure_is_parser_error(plugin, monkeypatch):
    set_options(plugin, monkeypatch)
    monkeypatch.setattr(process_manager, "spawn_ephemeral_client", MagicMock(side_effect=OSError("no socket")))

    with pytest.raises(AnsibleParserError, match="Failed to connect to the platform manager: no socket"):
        plugin.parse(plugin.inventory, None, "controller.yml")


def test_cleanup_failures_do_not_mask_result(plugin, client, monkeypatch):
    set_options(plugin, monkeypatch)
    client.shutdown_manager.side_effect = RuntimeError("already gone")
    plugin.parse(plugin.inventory, None, "controller.yml")
    client.close.assert_called_once()


def test_plugin_name():
    assert controller_inventory.InventoryModule.NAME == "ansible.platform.controller"
