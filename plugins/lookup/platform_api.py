# (c) 2020 Ansible Project
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
name: platform_api
author: John Westcott IV (@john-westcott-iv)
short_description: Search the API for objects
requirements:
  - None
description:
  - Query Ansible Automation Platform component API endpoints via the Platform Gateway.
  - Supports pagination (C(return_all)), filtering (C(query_params)), and returning full objects (C(return_objects)) or IDs (C(return_ids)).
  - Use for read-only lookups of users, teams, organizations, settings, and other resources managed by C(ansible.platform) modules.
  - Relative endpoints use the explicit O(service), then the registered service for the resource, then a service prefix, then Gateway.
  - Controller resources with registered defaults include C(ad_hoc_commands), C(hosts), C(inventories), C(groups), C(credentials),
    C(credential_types), C(credential_input_sources), C(execution_environments), C(instances), C(instance_groups),
    C(inventory_sources), C(jobs), C(job_templates), C(labels), C(notification_templates), C(schedules),
    C(workflow_approvals), C(workflow_job_template_nodes), C(workflow_job_templates), and C(workflow_jobs).
  - Event-Driven Ansible resources with registered defaults include C(activation-instances), C(activations), C(audit-rules),
    C(credential-input-sources), C(credential-types), C(decision-environments), C(eda-credentials), C(event-streams), and C(rulebooks).
    The underscore aliases C(activation_instances), C(audit_rules), C(decision_environments), C(eda_credentials), and C(event_streams) also route to EDA.
  - Ambiguous resources such as C(projects) exist in both Controller and EDA. Use O(service) or a full API path.
  - Shared resources such as C(users) and C(organizations) default to Gateway. Use O(service) to select a different API.
  - Endpoints prefixed with C(controller_) or C(eda_) are routed to the matching service with the prefix stripped.
    For example, C(controller_projects) routes to C(/api/controller/v2/projects/) and C(eda_projects) routes to
    C(/api/eda/v1/projects/). A matching O(service) still strips the prefix. A different O(service) selects that API and uses the endpoint as supplied.
  - Full API paths such as C(/api/eda/v1/organizations/) take precedence over O(service) and registered defaults.
  - The Automation Controller, Platform Gateway, Event-Driven Ansible, and Galaxy APIs can all be queried through the gateway.
options:
  _terms:
    description:
      - The API endpoint to query.
      - A relative endpoint such as C(users) or C(instances/42) or a full API path with or without the leading slash.
    required: True
  service:
    description:
      - API service to use for a relative endpoint. Supported identifiers include V(gateway), V(controller), and V(eda).
      - Overrides the registered resource service. The client selects the API version for the service.
    type: str
  query_params:
    description:
      - The query parameters to search for in the form of key/value pairs.
      - Use an C(__in) filter such as C(id__in) for a list of alternative values.
      - Null values, empty lists, and lists containing null values are rejected.
    type: dict
    required: False
    aliases: [query, data, filter, params]
  expect_objects:
    description:
      - Error if the response does not contain either a detail view or a list view.
    type: boolean
    default: False
    aliases: [expect_object]
  expect_one:
    description:
      - Error if the response contains more than one object.
    type: boolean
    default: False
  return_objects:
    description:
      - If a list view is returned, promote the list of results to the top-level of list returned.
      - Allows using this lookup plugin to loop over objects without additional work.
    type: boolean
    default: True
  return_all:
    description:
      - If the response is paginated, return all pages.
    type: boolean
    default: False
  return_ids:
    description:
      - If response contains objects, promote the id key to the top-level entries in the list.
      - Allows looking up a related object and passing it as a parameter to another module.
      - This will convert the return to a string or list of strings depending on the number of selected items.
    type: boolean
    aliases: [return_id]
    default: False
  max_objects:
    description:
      - if C(return_all) is true, this is the maximum of number of objects to return from the list.
      - If a list view returns more an max_objects an exception will be raised
    type: integer
    default: 1000
extends_documentation_fragment: ansible.platform.auth_lookup
notes:
  - If the query is not filtered properly this can cause a performance impact.
"""

RETURN = """
_raw:
  description:
    - Response from the API
  type: dict
  returned: on successful request
"""

EXAMPLES = """
- name: Load notification settings
  set_fact:
    notification_settings: "{{ lookup('ansible.platform.platform_api', 'settings/notification') }}"

- name: Load the notification settings specifying the connection info
  set_fact:
    notification_settings: "{{ lookup('ansible.platform.platform_api', 'settings/notification', host='gateway.example.com',
                             username='admin', password=my_pass_var, verify_ssl=False) }}"

- name: Report the usernames of all users with admin privs
  debug:
    msg: "Admin users: {{ admins }}"
  vars:
    admins: "{{ query('ansible.platform.platform_api', 'users', query_params={ 'is_superuser': true }) | map(attribute='username') | join(', ') }}"

- name: debug all organizations in a loop  # use query to return a list
  debug:
    msg: "Organization description={{ item['description'] }} id={{ item['id'] }}"
  loop: "{{ query('ansible.platform.platform_api', 'organizations') }}"
  loop_control:
    label: "{{ item['name'] }}"

- name: Make sure user 'john' is an org admin of the default org if the user exists
  role:
    organization: Default
    role: admin
    user: john
  when: "lookup('ansible.platform.platform_api', 'users', query_params={ 'username': 'john' }) | length == 1"

- name: Create an inventory group with all 'foo' hosts
  group:
    name: "Foo Group"
    inventory: "Demo Inventory"
    hosts: >-
      {{ query(
           'ansible.platform.platform_api',
            'hosts', service='controller',
            query_params={ 'name__startswith' : 'foo', },
        ) | map(attribute='name') | list }}
  register: group_creation

- name: List Controller instances using the registered service
  set_fact:
    controller_instances: "{{ query('ansible.platform.platform_api', 'instances') }}"

- name: List Controller instances with up to two retries
  set_fact:
    controller_instances: "{{ query('ansible.platform.platform_api', 'instances', max_retries=2, retry_backoff_factor=3) }}"

- name: List organizations in EDA via the gateway
  set_fact:
    eda_organizations: "{{ lookup('ansible.platform.platform_api', 'api/eda/v1/organizations', host='gateway.example.com',
                             username='admin', password=my_pass_var, verify_ssl=False) }}"
...
"""

from ansible.errors import AnsibleError  # noqa
from ansible.module_utils._text import to_native  # noqa
from ansible.plugins.lookup import LookupBase  # noqa
from ansible.utils.display import Display  # noqa
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.query_params import normalize_query_params  # noqa


_RESOURCE_SERVICES = {
    # Controller — /api/controller/v2/<endpoint>/
    "ad_hoc_commands": "controller",
    "credential_input_sources": "controller",
    "credential_types": "controller",
    "credentials": "controller",
    "execution_environments": "controller",
    "groups": "controller",
    "hosts": "controller",
    "instance_groups": "controller",
    "instances": "controller",
    "inventories": "controller",
    "inventory_sources": "controller",
    "jobs": "controller",
    "job_templates": "controller",
    "labels": "controller",
    "notification_templates": "controller",
    "schedules": "controller",
    "workflow_approvals": "controller",
    "workflow_job_template_nodes": "controller",
    "workflow_job_templates": "controller",
    "workflow_jobs": "controller",
    # EDA — /api/eda/v1/<endpoint>/
    "activation-instances": "eda",
    "activation_instances": "eda",
    "activations": "eda",
    "audit-rules": "eda",
    "audit_rules": "eda",
    "credential-input-sources": "eda",
    "credential-types": "eda",
    "decision-environments": "eda",
    "decision_environments": "eda",
    "eda-credentials": "eda",
    "eda_credentials": "eda",
    "event-streams": "eda",
    "event_streams": "eda",
    "rulebooks": "eda",
}

_EDA_API_ENDPOINTS = {
    "activation_instances": "activation-instances",
    "audit_rules": "audit-rules",
    "credential_input_sources": "credential-input-sources",
    "credential_types": "credential-types",
    "decision_environments": "decision-environments",
    "eda_credentials": "eda-credentials",
    "event_streams": "event-streams",
}

_PREFIX_SERVICES = ("controller", "eda")


class LookupModule(LookupBase):
    """
    Lookup plugin that queries component APIs through the Platform Gateway.

    All HTTP/SSL work is delegated to the manager subprocess via
    spawn_ephemeral_client() + client.search_api(), keeping the forked Ansible
    worker process completely free of SSL initialisation.  This avoids the
    macOS + Python 3.12 SIGABRT ("A worker was found in a dead state") that
    occurs when urllib or requests initialises an SSL context inside a fork.

    The stable-2.6 call signature is fully preserved: the same plugin options
    (host, username, password, verify_ssl, oauth_token, request_timeout,
    query_params, return_objects, return_ids, expect_one, expect_objects,
    return_all, max_objects) are accepted unchanged.  aap_module.py and
    aap_object.py are retained in plugins/module_utils/ for import backward
    compatibility with any custom code that imports them directly.
    """

    display = Display()

    @staticmethod
    def _to_plain(value):
        """
        Strip Ansible tagged types (e.g. _AnsibleTaggedStr, AnsibleUnsafeText)
        and return plain Python objects.

        multiprocessing.managers RPC serialises arguments with pickle. Ansible
        forbids pickling its lazy/tagged objects, so we must convert everything
        to plain Python types before any cross-process call.

        A JSON round-trip is the simplest universal approach: it handles nested
        dicts/lists/strings and always produces plain builtins.
        """
        import json

        if value is None:
            return None
        try:
            return json.loads(json.dumps(value))
        except (TypeError, ValueError):
            # Fallback for non-JSON-serialisable edge cases
            return str(value)

    def _build_gateway_config(self):
        """Build a GatewayConfig from the lookup options (plain Python types only)."""
        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig

        host = self._to_plain(self.get_option("host")) or "https://localhost/"
        return GatewayConfig(
            base_url=str(host),
            username=str(self._to_plain(self.get_option("username")) or ""),
            password=str(self._to_plain(self.get_option("password")) or ""),
            oauth_token=str(self._to_plain(self.get_option("oauth_token")) or ""),
            verify_ssl=bool(self.get_option("verify_ssl")),
            request_timeout=float(self.get_option("request_timeout") or 60),
            connection_mode="direct",
            max_retries=self._to_plain(self.get_option("aap_max_retries")),
            retry_backoff_factor=self._to_plain(self.get_option("aap_retry_backoff_factor")),
        )

    def run(self, terms, variables=None, **kwargs):
        if len(terms) != 1:
            raise AnsibleError("You must pass exactly one endpoint to query")

        self.set_options(var_options=variables, direct=kwargs)

        # Strip Ansible tagged types before any RPC/pickle boundary.
        # multiprocessing.managers serialises call arguments with pickle, and
        # Ansible explicitly forbids pickling its lazy objects.
        endpoint = str(self._to_plain(terms[0]))
        relative_path = endpoint.removeprefix("/")
        service = "gateway"
        if not relative_path.startswith("api/"):
            resource = relative_path.partition("?")[0].partition("/")[0]
            endpoint_resource = resource
            explicit_service = self._to_plain(self.get_option("service"))
            registered_service = _RESOURCE_SERVICES.get(resource)
            service = explicit_service or registered_service or "gateway"
            if registered_service is None:
                prefix, separator, unprefixed_resource = resource.partition("_")
                if separator and prefix in _PREFIX_SERVICES and (not explicit_service or explicit_service == prefix):
                    service = prefix
                    endpoint_resource = unprefixed_resource
            if service == "eda":
                endpoint_resource = _EDA_API_ENDPOINTS.get(endpoint_resource, endpoint_resource)
            if endpoint_resource != resource:
                endpoint_suffix = relative_path[len(resource) :]
                leading_slash = "/" if endpoint.startswith("/") else ""
                endpoint = leading_slash + endpoint_resource + endpoint_suffix
        try:
            query_params = normalize_query_params(self._to_plain(self.get_option("query_params")))
        except ValueError as e:
            raise AnsibleError("platform_api lookup: {0}".format(to_native(e))) from e
        return_all = bool(self.get_option("return_all"))
        max_objects_option = self.get_option("max_objects")
        max_objects = 1000 if max_objects_option is None else int(max_objects_option)

        # Delegate all HTTP/SSL work to a fresh manager subprocess so the
        # forked Ansible worker never touches SSL (macOS + Python 3.12 safety).
        try:
            from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import spawn_ephemeral_client

            gateway_config = self._build_gateway_config()
            # spawn_ephemeral_client expects task_vars for facts; pass empty dict
            # since lookups don't set host facts.
            client, _facts = spawn_ephemeral_client({}, gateway_config)
        except Exception as e:
            raise AnsibleError("platform_api lookup: failed to connect to platform manager: {0}".format(to_native(e)))

        try:
            return_data = client.search_api(
                endpoint=endpoint,
                query_params=query_params,
                return_all=return_all,
                max_objects=max_objects,
                service=service,
            )
        except ValueError as e:
            raise AnsibleError("platform_api lookup: {0}".format(to_native(e)))
        except Exception as e:
            raise AnsibleError("platform_api lookup: API request failed for '{0}': {1}".format(endpoint, to_native(e)))
        finally:
            try:
                result = client.shutdown_manager()
                self._display.vvvv("platform_api: shutdown signal sent to manager: %s" % result)
            except Exception as e:
                self._display.vvvv("platform_api: shutdown RPC failed (manager may have already exited): %s" % e)
            try:
                from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager

                ProcessManager.terminate_manager_process(getattr(client, "_process", None))
                self._display.vvvv("platform_api: manager process terminated")
            except Exception as e:
                self._display.warning("platform_api: failed to terminate manager process: %s" % e)
            try:
                client.close()
                self._display.vvvv("platform_api: client connection closed")
            except Exception as e:
                self._display.vvvv("platform_api: error closing client connection: %s" % e)

        # --- response validation ---
        if self.get_option("expect_objects") or self.get_option("expect_one"):
            if ("id" not in return_data) and ("results" not in return_data):
                raise AnsibleError("Did not obtain a list or detail view at '{0}', and expect_objects or expect_one is set to True".format(endpoint))

        if self.get_option("expect_one"):
            if "results" in return_data and len(return_data["results"]) != 1:
                raise AnsibleError("Expected one object from endpoint {0}, but obtained {1} from API".format(endpoint, len(return_data["results"])))

        # --- result shaping ---
        if self.get_option("return_ids"):
            if "results" in return_data:
                return_data["results"] = [str(item["id"]) for item in return_data["results"]]
            elif "id" in return_data:
                return_data = str(return_data["id"])

        if self.get_option("return_objects") and "results" in return_data:
            return return_data["results"]
        return [return_data]
