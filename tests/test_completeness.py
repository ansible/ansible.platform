#!/usr/bin/env python

import glob
import importlib
import os
import re
import sys

import requests
import urllib3
import yaml

base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
sys.path.insert(0, base_dir)  # Tekton invokes this script with python -I.
from plugins.plugin_utils.platform.registry import APIVersionRegistry  # noqa: E402
from tools.eda_completeness import check_eda_module  # noqa: E402

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Analysis variables
# -----------------------------------------------------------------------------------------------------------

# Read-only endpoints are dynamically created by an options page with no POST section.
# Normally a read-only endpoint should not have a module (e.g. /api/gateway/v1/me/) but sometimes we reuse a name.
# For example, we have a role module but /api/gateway/v1/roles/ is a read-only endpoint.
# This list indicates which read-only endpoints have associated modules with them.
read_only_endpoints_with_modules = ["settings", "authenticator_user", "service_key", "workflow_approval", "project_update"]

# If a module should not be created for an endpoint and the endpoint is not read-only add it here
# THINK HARD ABOUT DOING THIS
no_module_for_endpoint = []

# Some modules work on the related fields of an endpoint. These modules will not have an auto-associated endpoint
no_endpoint_for_module = [
    "token",
    "job_template",
    "job_list",
    "group",
    "instance",
    "workflow_job_template",
    "subscriptions",
    "bulk_host_create",
    "controller_meta",
    "workflow_node_wait",
    "job_wait",
    "ad_hoc_command_cancel",
    "bulk_host_delete",
    "bulk_job_launch",
    "inventory_source_update",
    "project_update",
    "ad_hoc_command_wait",
    "job_cancel",
    "job_launch",
    "license",
    "workflow_launch",
    "export",
    "import",
]

# Module params that exist in the module but not in the controller API POST schema.
# Common across controller modules: "organization" is a lookup helper, "survey_spec"
# is set via a separate endpoint. Pre-populated so migrators don't need to investigate.
controller_no_api_parameter_ok = {
    "job_template": ["organization", "inventory_organization", "survey_spec"],
    "workflow_job_template": ["organization", "survey_spec"],
    "host": [],
    # Gateway team IDs are resolved to Controller team IDs before the request.
    "controller_credential": ["gateway_team_id"],
    "controller_credential_type": [],
    "controller_project": ["wait", "update_project", "interval"],
    # Constructed source settings use the separate constructed_inventories endpoint.
    "inventory": ["source_vars", "limit"],
    "inventory_source": ["organization"],
    "schedule": ["organization"],
    "workflow_job_template_node": ["organization", "lookup_organization", "approval_node"],
    "ad_hoc_command": ["wait", "interval", "timeout"],
    # These are client-side inputs for the dynamic settings/all singleton,
    # whose arbitrary setting keys cannot be compared against a static schema.
    "controller_settings": ["name", "value", "settings"],
}

# Modules that have conditional endpoints (only exist under certain configuration conditions)
conditional_endpoint_modules = {
    "feature_flag": "RUNTIME_FEATURE_FLAGS"  # feature_flags endpoint only exists when RUNTIME_FEATURE_FLAGS is True
}

# Add modules with endpoints not auto-discovered from gateway or controller APIs
extra_endpoints = {
    "bulk_job_launch": "/api/controller/v2/bulk/job_launch/",
}

# Global module parameters we can ignore
ignore_module_parameters = ["state", "new_name", "new_organization", "new_authenticator", "update_secrets", "copy_from", "assignment_objects"]
ignore_api_parameters = {
    "team": ["users", "admins"],  # TODO: remove when removed from API
    "organization": ["users", "admins"],  # TODO: remove when removed from API
    "role_team_assignment": ["object_ansible_id", "object_id"],  # TODO: remove when removed from API
    "role_user_assignment": ["object_id"],  # module option removed (AAP-105495); API field kept as internal wire format
    "instance": ["peers"],
    # Removed module options; Gateway still advertises these API fields.
    "user": ["organization_ids", "is_platform_auditor", "authenticators", "authenticator_uid"],
}

# Some modules take additional parameters that do not appear in the API
# Add the module name as the key with the value being the list of params to ignore
no_api_parameter_ok = {
    # Existing_token and id are for working with an existing tokens
    "token": ["existing_token", "existing_token_id", "organization"],
    # Controller-only organization options are applied to the linked Controller
    # organization; they are not fields on the Gateway organization endpoint.
    "organization": [
        "default_environment",
        "max_hosts",
        "instance_groups",
        "notification_templates_started",
        "notification_templates_success",
        "notification_templates_error",
        "notification_templates_approvals",
        "galaxy_credentials",
        "opa_query_path",
    ],
    # These control polling behavior rather than the Controller launch payload.
    "bulk_job_launch": ["wait", "interval", "timeout"],
    # organization scopes receiving-team name lookup only (AAP-92255); not an API field
    "role_team_assignment": ["organization"],
    "role_user_assignment": ["object_name", "object_type", "object_credential_type", "organization", "user_id"],
}

# Modules that need to be developed. If the module is found on the file system it will auto-detect
# that the work is being done and will bypass this check.
needs_development = ["ui_plugin_route"]
needs_param_development = {
    "inventory": ["opa_query_path"],
}
# -----------------------------------------------------------------------------------------------------------

return_value = 0
read_only_endpoint = []

# Error output
failed_modules = []


meta_filename = "meta/runtime.yml"
with open(os.path.join(base_dir, meta_filename)) as f:
    action_groups = yaml.safe_load(f).get("action_groups", {})


def test_meta_runtime():
    print("\n=======================\nmeta/runtime.yml check:\n-----------------------")

    # Group entries may include Ansible metadata such as extend_group. Only
    # strings are module names, and inherited modules are declared in their
    # source groups.
    all_action_groups = {name: {entry for entry in entries if isinstance(entry, str)} for name, entries in action_groups.items()}
    all_grouped_modules = set()
    for group_modules in all_action_groups.values():
        all_grouped_modules.update(group_modules)

    not_in_any_group = list(set(needs_grouping) - all_grouped_modules)
    not_in_any_group.sort()

    if not_in_any_group:
        print(
            cause_error(
                "Meta/runtime.yml check",
                "The following items should be added to an action group in {0}:\n    {1}".format(meta_filename, "\n    ".join(not_in_any_group)),
            )
        )

    for group_name, group_modules in all_action_groups.items():
        extra = list(set(group_modules) - set(needs_grouping))
        extra.sort()
        if extra:
            print(
                cause_error(
                    "Meta/runtime.yml check",
                    "The following items should be removed from {0} action-groups.{1}:\n    {2}".format(meta_filename, group_name, "\n    ".join(extra)),
                )
            )

    if not not_in_any_group and all(not (set(g) - set(needs_grouping)) for g in all_action_groups.values()):
        print("OK\n")


def cause_error(module_name, msg):
    global return_value
    return_value = 255
    try:
        failed_modules.index(module_name)
    except ValueError:
        failed_modules.append(module_name)
    return msg


def determine_state(module_id, endpoint, module, parameter, api_option, module_option):
    # This is a hierarchical list of things that are ok/failures based on conditions
    # If we know this module needs development this is a non-blocking failure
    if module_id in needs_development and module == "N/A":
        return "Warning, module needs development"

    # If the module is a read only endpoint:
    #    If it has no module on disk that is ok.
    #    If it has a module on disk, but it's listed in read_only_endpoints_with_modules that is ok
    #    Else we have a module for a read only endpoint that should not exit
    if module_id in read_only_endpoint:
        if module == "N/A":
            # There may be some cases where a read only endpoint has a module
            return "OK, this endpoint is read-only and should not have a module"
        elif module_id in read_only_endpoints_with_modules:
            return "OK, module params can not be checked to read-only"
        else:
            return cause_error(module_id, "Failed, read-only endpoint should not have an associated module")

    # If the endpoint is listed as not needing a module and we don't have one we are ok
    if module_id in no_module_for_endpoint and module == "N/A":
        return "OK, this endpoint should not have a module"

    # If module is listed as not needing an endpoint and we don't have one we are ok
    if module_id in no_endpoint_for_module and endpoint == "N/A":
        return "OK, this module does not require an endpoint"

    # If module has a conditional endpoint and we don't have one, check if the condition is met
    if module_id in conditional_endpoint_modules and endpoint == "N/A":
        condition_setting = conditional_endpoint_modules[module_id]
        return f"OK, conditional endpoint - {condition_setting} may not be enabled"

    # All the end/point module conditionals are done so if we don't have a module or endpoint we have a problem
    if module == "N/A":
        return cause_error(module_id, "Failed, missing module")
    if endpoint == "N/A":
        return cause_error(module_id, "Failed, why does this module have no endpoint")

    # Now perform parameter checks

    # First, if the parameter is in the ignore_module_parameters list we are ok
    if parameter in ignore_module_parameters:
        return "OK, globally ignored module parameter"

    # Second, if the parameter is in the ignore_api_parameters list are ok to ignore
    if parameter in ignore_api_parameters.get(module, []):
        return "OK, ignored api parameter"

    # Third, if this is a read only parameter we are ok to ignore
    if api_option and api_option.get("read_only", False):
        return "OK, read only api parameters"

    # If both the api option and the module option are both either objects or none
    if (api_option is None) ^ (module_option is None):
        # If the API option is node and the parameter is in the no_api_parameter list we are ok
        if api_option is None and parameter in no_api_parameter_ok.get(module, {}):
            return "OK, no api parameter is ok"
        # If we know this parameter needs development and we don't have a module option we are non-blocking
        if module_option is None and parameter in needs_param_development.get(module_id, {}):
            return "Failed (non-blocking), parameter needs development"
        # Check for deprecated in the node, if its deprecated and has no api option we are ok, otherwise we have a problem
        if module_option and module_option.get("description"):
            description = ""
            if isinstance(module_option.get("description"), str):
                description = module_option.get("description")
            else:
                description = " ".join(module_option.get("description"))

            if "deprecated" in description.lower():
                if api_option is None:
                    return "OK, deprecated module option"
                else:
                    return cause_error(module_id, "Failed, module marks option as deprecated but option still exists in API")
        # If we don't have a corresponding API option but we are a list then we are likely a relation
        if not api_option and module_option and module_option.get("type", "str") == "list":
            return "OK, Field appears to be relation"
            # TODO, at some point try and check the object model to confirm its actually a relation

        return cause_error(module_id, "Failed, option mismatch")

    # We made it through all the checks, so we are ok
    return "OK"


# Load the container-startup.yml file
with open(os.path.join(base_dir, os.pardir, "container-startup.yml"), "r") as f:
    container_startup_info = yaml.safe_load(f)

option_comparison = {}
# Load a list of existing module files from disk
module_directory = os.path.join(base_dir, "plugins", "modules")
sys.path.append(module_directory)
needs_grouping = []

for root, dirs, files in os.walk(module_directory):
    if root == module_directory:
        for filename in files:
            file = os.path.join(root, filename)
            if os.path.islink(file):
                continue
            # must begin with a letter a-z, and end in .py
            if re.match(r"^[a-z].*.py$", filename):
                module_name = filename[:-3]
                resource_module = importlib.import_module(f"plugins.modules.{module_name}")

                option_comparison[module_name] = {
                    "endpoint": "N/A",
                    "api_options": {},
                    "module_options": {},
                    "module_name": module_name,
                }
                try:
                    documentation = yaml.load(resource_module.DOCUMENTATION, Loader=yaml.SafeLoader)
                    option_comparison[module_name]["module_options"] = documentation.get("options", {})
                    if "ansible.platform.auth" in documentation.get("extends_documentation_fragment", []):
                        needs_grouping.append(module_name)

                except yaml.parser.ParserError as e:
                    print(f"Failed to load documentation for {module_name}: {e}")

request_session = requests.Session()
request_session.auth = (container_startup_info["gateway_admin_username"], container_startup_info["gateway_admin_password"])

endpoint_response = request_session.get(f"{container_startup_info['gateway_host']}/api/gateway/v1/", verify=False)

json_response = endpoint_response.json()


def probe_service(service, path):
    try:
        response = request_session.get(f"{container_startup_info['gateway_host']}{path}", verify=False, timeout=10)
        if response.status_code == 200:
            return response
        reason = f"HTTP {response.status_code}"
    except (requests.ConnectionError, requests.Timeout) as exc:
        reason = str(exc)
    print(f"{service} API unavailable at {path}: {reason}; skipping {service} module validation")
    return None


_controller_endpoints = {}
controller_response = probe_service("Controller", "/api/controller/v2/")
if controller_response is not None:
    try:
        _controller_endpoints = controller_response.json()
    except ValueError as exc:
        sys.exit(f"Cannot read Controller API endpoints: {exc}")
    if not isinstance(_controller_endpoints, dict) or not _controller_endpoints:
        sys.exit("Cannot read Controller API endpoints: expected a non-empty JSON object at /api/controller/v2/")

eda_available = probe_service("EDA", "/api/eda/v1/status/") is not None
if eda_available:
    # A missing service is optional; a missing schema on a reachable service is not.
    try:
        response = request_session.get(f"{container_startup_info['gateway_host']}/api/eda/v1/openapi.json", verify=False, timeout=10)
        response.raise_for_status()
        eda_spec = response.json()
    except (requests.RequestException, ValueError) as exc:
        sys.exit(f"Cannot read EDA OpenAPI schema: {exc}")
    if not isinstance(eda_spec, dict) or not isinstance(eda_spec.get("paths"), dict) or not eda_spec["paths"]:
        sys.exit("EDA OpenAPI schema has no paths to validate")

# EDA names and detail actions do not follow Gateway/Controller's pluralization
# rules. Check these modules separately against their own declared operations.
registry = APIVersionRegistry(api_base_path=os.path.join(base_dir, "plugins/plugin_utils/api"))
eda_names = set(registry.get_modules_for_version("1", service="eda"))
eda_names.update(name for name in action_groups.get("eda", []) if isinstance(name, str))
eda_modules = {name: option_comparison.pop(name, None) for name in sorted(eda_names)}

# Extra endpoints are currently Controller endpoints that are not advertised by
# either API root. Do not probe them when running against a Gateway-only
# environment: the Controller route returns a non-JSON 404 response there.
if _controller_endpoints:
    json_response.update(extra_endpoints)

# Build set of known controller modules by checking for API model files.

_controller_module_names = set()
for api_file in glob.glob(os.path.join(base_dir, "plugins", "plugin_utils", "api", "controller", "v*", "*.py")):
    fname = os.path.basename(api_file).replace(".py", "")
    if fname != "__init__":
        _controller_module_names.add(fname)

for endpoint in json_response.keys():
    # Module names are singular and endpoints are plural, so we need to convert to singular
    singular_endpoint = "{0}".format(endpoint)
    if singular_endpoint.endswith("ies"):
        singular_endpoint = singular_endpoint[:-3] + "y"
    elif singular_endpoint != "settings" and singular_endpoint.endswith("s"):
        singular_endpoint = singular_endpoint[:-1]
    module_name = "{0}".format(singular_endpoint)

    endpoint_url = json_response.get(endpoint)

    # If we don't have a module for this endpoint then we can create an empty one
    if module_name not in option_comparison:
        option_comparison[module_name] = {}
        option_comparison[module_name]["module_name"] = "N/A"
        option_comparison[module_name]["module_options"] = {}

    # Add in our endpoint and an empty api_options
    option_comparison[module_name]["endpoint"] = endpoint_url
    option_comparison[module_name]["api_options"] = {}

    # Get out the endpoint, load and parse its options page
    options_response = request_session.options(f"{container_startup_info['gateway_host']}{endpoint_url}", verify=False)
    if "POST" in options_response.json().get("actions", {}):
        option_comparison[module_name]["api_options"] = options_response.json().get("actions").get("POST")
    else:
        read_only_endpoint.append(module_name)

# Controller fallback: modules with no gateway endpoint are matched against
# the controller API automatically. No manual list maintenance needed.
if _controller_endpoints:
    for module_name, module_data in list(option_comparison.items()):
        if module_data.get("endpoint") != "N/A":
            continue
        if module_name in no_endpoint_for_module:
            continue
        if module_data.get("module_name") == "N/A":
            continue
        for endpoint_key, endpoint_url in _controller_endpoints.items():
            singular = endpoint_key
            if singular.endswith("ies"):
                singular = singular[:-3] + "y"
            elif singular.endswith("s"):
                singular = singular[:-1]
            is_controller_settings = module_name == "controller_settings" and endpoint_key == "settings"
            if module_name == singular or module_name == f"controller_{singular}" or is_controller_settings:
                if is_controller_settings:
                    # Controller settings is a singleton subresource, not the
                    # read-only /settings/ index. Its write operation is PATCH.
                    endpoint_url = f"{endpoint_url.rstrip('/')}/all/"
                option_comparison[module_name]["endpoint"] = endpoint_url
                option_comparison[module_name]["api_options"] = {}
                if module_name in controller_no_api_parameter_ok:
                    no_api_parameter_ok[module_name] = controller_no_api_parameter_ok[module_name]
                options_response = request_session.options(f"{container_startup_info['gateway_host']}{endpoint_url}", verify=False)
                actions = options_response.json().get("actions", {})
                if is_controller_settings:
                    # Setting names are dynamic and the module maps name/value
                    # or settings to the PATCH body, so there is no static
                    # module-to-API field comparison to perform here. DRF may
                    # omit PATCH from OPTIONS actions, so also inspect Allow.
                    write_methods = {"PUT", "PATCH"}
                    allowed_methods = {method.strip().upper() for method in options_response.headers.get("Allow", "").split(",")}
                    if not (write_methods.intersection(actions) or write_methods.intersection(allowed_methods)):
                        cause_error(module_name, "Failed, Controller settings singleton does not expose a writable method")
                elif "POST" in actions:
                    option_comparison[module_name]["api_options"] = actions["POST"]
                else:
                    read_only_endpoint.append(module_name)
                print(f"Controller fallback: validating {module_name} against {endpoint_key}")
                break

# When the controller API is unreachable, modules with no gateway endpoint
# can't be validated. Auto-exempt them instead of failing. When the controller
# API IS available, the fallback loop above already matched valid modules —
# any remaining unmatched module is a real problem and should fail.
if not _controller_endpoints:
    for module_name, module_data in list(option_comparison.items()):
        if module_data.get("endpoint") != "N/A":
            continue
        if module_name in no_endpoint_for_module:
            continue
        if module_data.get("module_name") == "N/A":
            continue
        if module_name not in _controller_module_names:
            continue
        no_endpoint_for_module.append(module_name)
        print(f"Controller module without reachable endpoint: {module_name} (skipped)")

# Parse through our data to get string lengths to make a pretty report
longest_module_name = 0
longest_option_name = 0
longest_endpoint = 0

for module, module_value in option_comparison.items():
    if len(module_value["module_name"]) > longest_module_name:
        longest_module_name = len(module_value["module_name"])
    if len(module_value["endpoint"]) > longest_endpoint:
        longest_endpoint = len(module_value["endpoint"])
    for option in module_value["api_options"], module_value["module_options"]:
        if len(option) > longest_option_name:
            longest_option_name = len(option)

# Print out some headers
print(
    "".join(
        [
            "End Point",
            " " * (longest_endpoint - len("End Point")),
            " | Module Name",
            " " * (longest_module_name - len("Module Name")),
            " | Option",
            " " * (longest_option_name - len("Option")),
            " | API | Module | State",
        ]
    )
)


def table_separator_line(char="-"):
    print(
        f"{char}|{char}".join(
            [
                f"{char}" * longest_endpoint,
                f"{char}" * longest_module_name,
                f"{char}" * longest_option_name,
                f"{char}" * 3,
                f"{char}" * 6,
                f"{char}" * 45,
            ]
        )
    )


table_separator_line("=")


# Print out all of our data
for module in sorted(option_comparison):
    first_line = True

    module_data = option_comparison[module]
    all_param_names = list(set(module_data["api_options"]) | set(module_data["module_options"]))
    for parameter in sorted(all_param_names):
        if first_line:
            endpoint_name, endpoint_spaces_cnt = module_data["endpoint"], longest_endpoint - len(module_data["endpoint"])
            module_name, module_spaces_cnt = module_data["module_name"], longest_module_name - len(module_data["module_name"])
            first_line = False
        else:
            endpoint_name, endpoint_spaces_cnt = "", longest_endpoint
            module_name, module_spaces_cnt = "", longest_module_name

        print(
            "".join(
                [
                    endpoint_name,
                    " " * endpoint_spaces_cnt,
                    " | ",
                    module_name,
                    " " * module_spaces_cnt,
                    " | ",
                    parameter,
                    " " * (longest_option_name - len(parameter)),
                    " | ",
                    " X " if (parameter in module_data["api_options"]) else "   ",
                    " | ",
                    "  X   " if (parameter in module_data["module_options"]) else "      ",
                    " | ",
                    determine_state(
                        module,
                        module_data["endpoint"],
                        module_data["module_name"],
                        parameter,
                        module_data["api_options"][parameter] if (parameter in module_data["api_options"]) else None,
                        module_data["module_options"][parameter] if (parameter in module_data["module_options"]) else None,
                    ),
                ]
            )
        )
    # This handles cases were we got no params from the options page nor from the modules
    if len(all_param_names) == 0:
        print(
            "".join(
                [
                    module_data["endpoint"],
                    " " * (longest_endpoint - len(module_data["endpoint"])),
                    " | ",
                    module_data["module_name"],
                    " " * (longest_module_name - len(module_data["module_name"])),
                    " | ",
                    "N/A",
                    " " * (longest_option_name - len("N/A")),
                    " | ",
                    "   ",
                    " | ",
                    "      ",
                    " | ",
                    determine_state(module, module_data["endpoint"], module_data["module_name"], "N/A", None, None),
                ]
            )
        )

    table_separator_line("-")

if eda_available:
    print("\nEDA endpoint and request schema checks:")
    for module_name, module_data in eda_modules.items():
        if module_data is None:
            errors = ["missing collection module"]
        else:
            try:
                errors = check_eda_module(module_name, module_data["module_options"], eda_spec)
            except (ImportError, AttributeError, KeyError, TypeError, ValueError) as exc:
                errors = [f"cannot validate EDA operations: {exc}"]
        if errors:
            for error in errors:
                print(cause_error(module_name, f"Failed, {module_name}: {error}"))
        else:
            print(f"OK, {module_name}")

test_meta_runtime()

if return_value == 255:
    print("=======================\nSummary: Failed modules\n-----------------------")
    for module_name in failed_modules:
        print(f"- {module_name}")


sys.exit(return_value)
