# Copyright (c) 2018 Ansible Project
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
name: controller
author:
  - Matthew Jones (@matburt)
  - Yunfan Zhang (@YunfanZhang42)
short_description: Dynamic inventory plugin for Ansible Automation Platform Controller inventories
description:
  - Reads an inventory from Ansible Automation Platform Controller through the Platform Gateway.
  - Supports reading configuration from both a YAML config file and environment variables.
  - If reading from a YAML file, the file name must end with C(controller.yml), C(controller.yaml), C(controller_inventory.yml),
    C(controller_inventory.yaml), C(tower.yml), C(tower.yaml), C(tower_inventory.yml) or C(tower_inventory.yaml).
    Options missing from the file are read from environment variables.
  - If reading all configuration from environment variables, the inventory source must be C(@controller_inventory).
seealso:
  - plugin: ansible.platform.platform_api
    plugin_type: lookup
options:
  inventory_id:
    description:
      - The ID of the Controller inventory to import.
      - This is either the inventory primary key or its named URL slug.
      - Primary key values are accepted as strings or integers; named URL slugs must be strings.
      - Named URL slugs follow the syntax C(inventory_name++organization_name).
      - Names may contain spaces and URL-reserved characters such as C(#), C(?), C(&) or C(%); they are percent-encoded before the request.
        A C(+) inside a name must be written as C([+]) and a C(/) as C(%2F), matching the C(named_url) Controller reports for the inventory.
    type: raw
    env:
      - name: CONTROLLER_INVENTORY
    required: true
  include_metadata:
    description:
      - Make an extra request to add Controller version and license metadata to the C(all) group
        as C(controller_metadata) and C(tower_metadata).
    type: bool
    default: false
extends_documentation_fragment: ansible.platform.auth_lookup
...
"""

EXAMPLES = """
# controller.yml
plugin: ansible.platform.controller
host: https://aap.example.com
username: admin
password: secret
inventory_id: 42
# Then run:
# ansible-inventory -i controller.yml --list

# To select the inventory by its named URL slug instead of its ID,
# and add Controller metadata to the 'all' group:
#   inventory_id: "Demo Inventory++Default"
#   include_metadata: true

# Reading every option from environment variables:
# export AAP_HOSTNAME=https://aap.example.com
# export AAP_USERNAME=admin
# export AAP_PASSWORD=secret
# export CONTROLLER_INVENTORY=42
# ansible-inventory -i @controller_inventory --list
...
"""

import json  # noqa: E402
from functools import partial  # noqa: E402
from urllib.parse import quote  # noqa: E402

from ansible.config.manager import ensure_type  # noqa: E402
from ansible.errors import AnsibleOptionsError, AnsibleParserError  # noqa: E402
from ansible.module_utils.common.text.converters import to_native, to_text  # noqa: E402
from ansible.plugins.inventory import BaseInventoryPlugin  # noqa: E402

CONFIG_FILE_SUFFIXES = (
    "controller_inventory.yml",
    "controller_inventory.yaml",
    "controller.yml",
    "controller.yaml",
    "tower_inventory.yml",
    "tower_inventory.yaml",
    "tower.yml",
    "tower.yaml",
)
ENV_ONLY_SOURCES = ("@controller_inventory", "@tower_inventory")
SCRIPT_QUERY = {"hostvars": "1", "towervars": "1", "all": "1"}


def _to_plain(value):
    """Strip Ansible tagged types so values can cross the manager RPC (pickle) boundary."""
    if value is None:
        return None
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError):
        return str(value)


class InventoryModule(BaseInventoryPlugin):
    NAME = "ansible.platform.controller"

    def __init__(self):
        super().__init__()
        self.no_config_file_supplied = False

    def verify_file(self, path):
        if path.endswith(ENV_ONLY_SOURCES):
            self.no_config_file_supplied = True
            return True
        return super().verify_file(path) and path.endswith(CONFIG_FILE_SUFFIXES)

    def _gateway_config(self):
        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig

        oauth_token = _to_plain(self.get_option("oauth_token")) or ""
        if isinstance(oauth_token, dict):
            oauth_token = oauth_token.get("token", "")
        return GatewayConfig(
            base_url=str(_to_plain(self.get_option("host")) or "https://localhost/"),
            username=str(_to_plain(self.get_option("username")) or ""),
            password=str(_to_plain(self.get_option("password")) or ""),
            oauth_token=str(oauth_token),
            verify_ssl=bool(self.get_option("verify_ssl")),
            request_timeout=float(self.get_option("request_timeout") or 60),
            connection_mode="direct",
            max_retries=_to_plain(self.get_option("aap_max_retries")),
            retry_backoff_factor=_to_plain(self.get_option("aap_retry_backoff_factor")),
        )

    def _inventory_id(self):
        inventory_id = _to_plain(self.get_option("inventory_id"))
        if isinstance(inventory_id, int):
            inventory_id = to_text(inventory_id, nonstring="simplerepr")
        else:
            try:
                inventory_id = ensure_type(inventory_id, "str")
            except ValueError as e:
                raise AnsibleOptionsError(
                    "Invalid type for configuration option inventory_id, not integer, and cannot convert to string: {0}".format(to_native(e))
                ) from e
        # Controller decodes named URL components after the path itself is
        # decoded, so encoding the whole slug works for both raw names and the
        # already-encoded named_url form. "+" is the component delimiter.
        return quote(inventory_id.replace("/", ""), safe="+[]")

    def _fetch(self, client, endpoint, query_params=None):
        try:
            return client.search_api(endpoint=endpoint, query_params=query_params, service="controller")
        except Exception as e:
            raise AnsibleParserError("Failed to read '{0}' from Controller: {1}".format(endpoint, to_native(e))) from e

    def _close_client(self, client):
        from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager

        steps = (
            getattr(client, "shutdown_manager", None),
            partial(ProcessManager.terminate_manager_process, getattr(client, "_process", None)),
            getattr(client, "close", None),
        )
        for step in steps:
            if step is None:
                continue
            try:
                step()
            except Exception as e:
                self.display.vvvv("controller inventory: client cleanup step failed: %s" % to_native(e))

    def parse(self, inventory, loader, path, cache=True):
        super().parse(inventory, loader, path, cache=cache)
        if self.no_config_file_supplied:
            self.set_options()
        else:
            self._read_config_data(path)

        inventory_id = self._inventory_id()

        from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import spawn_ephemeral_client

        try:
            client, _facts = spawn_ephemeral_client({}, self._gateway_config())
        except Exception as e:
            raise AnsibleParserError("Failed to connect to the platform manager: {0}".format(to_native(e))) from e

        try:
            script = self._fetch(client, "inventories/{0}/script/".format(inventory_id), SCRIPT_QUERY)
            config_data = self._fetch(client, "config/") if self.get_option("include_metadata") else None
        finally:
            self._close_client(client)

        self._populate(script)

        if config_data is not None:
            server_data = {"license_type": (config_data.get("license_info") or {}).get("license_type", "unknown")}
            for key in ("version", "ansible_version"):
                server_data[key] = config_data.get(key, "unknown")
            self.inventory.set_variable("all", "tower_metadata", server_data)
            self.inventory.set_variable("all", "controller_metadata", server_data)

        self.inventory.reconcile_inventory()

    def _populate(self, script):
        # Create every group first so host and child references resolve.
        for group_name in script:
            if group_name != "_meta":
                self.inventory.add_group(group_name)

        for host_name, host_vars in script.get("_meta", {}).get("hostvars", {}).items():
            self.inventory.add_host(host_name)
            for var_name, var_value in host_vars.items():
                self.inventory.set_variable(host_name, var_name, var_value)

        for group_name, group_content in script.items():
            if group_name == "_meta":
                continue
            if group_name != "all":
                for host_name in group_content.get("hosts", []):
                    self.inventory.add_host(host_name, group_name)
                for child_group_name in group_content.get("children", []):
                    self.inventory.add_group(child_group_name)
                    self.inventory.add_child(group_name, child_group_name)
            for var_name, var_value in group_content.get("vars", {}).items():
                self.inventory.set_variable(group_name, var_name, var_value)
