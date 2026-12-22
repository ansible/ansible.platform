#!/usr/bin/env python

import os
from sys import exit

base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
# Modules exempt from the live integration target coverage check.
modules_without_live_integration = {
    "subscriptions": "requires dedicated Red Hat subscription-account credentials not available in the Gateway integration environment",
    "licenses": "requires a manifest or subscription ID not available in the Gateway integration environment",
    "controller_metas": "metadata-only module with no API interaction to test against live instance",
    "imports": "covered by export_import_test (shared with export module)",
}
module_test_name_overrides = {
    "label": "label_test",
    "inventory": "inventory_test",
    "execution_environment": "execution_environment_test",
    "controller_project": "controller_project_test",
    "schedule": "schedule_test",
    "bulk_job_launch": "bulk_job_launches_test",
    "job_launch": "job_launches_test",
    # Both activation modules are exercised by the shared CRUD target.
    "rulebook_activation_copy": "rulebook_activations_test",
    "export": "export_import_test",
}
tests_to_ignore = [
    "lookup_test",
    "controller_inventory_plugin_test",
    "setup_gateway",
    "setup_controller",
    "setup_eda",
    "users_examples_test",
    "flat_result_contract_test",
    "ssl_env_forwarding_test",
    "vault_credentials_test",
]


def get_files(dir_name):
    return [f for f in os.listdir(dir_name) if os.path.isfile(os.path.join(dir_name, f))]


def get_dirs(dir_name):
    return [f for f in os.listdir(dir_name) if os.path.isdir(os.path.join(dir_name, f))]


plugins = get_files(os.path.join(base_dir, "plugins", "modules"))
tests = get_dirs(os.path.join(base_dir, "tests", "integration", "targets"))
for test_name in tests_to_ignore:
    tests.remove(test_name)
matched_tests = set()

missing_tests = []
for plugin in plugins:
    plugin = plugin.replace(".py", "")
    test_name = module_test_name_overrides.get(plugin)
    if test_name is None:
        if plugin[-1] != "s":
            plugin = f"{plugin}s"
        # If we ever have a resource like inventory, update this to account for `ies`.
        test_name = f"{plugin}_test"
    if test_name not in tests:
        missing_tests.append(plugin)
    else:
        matched_tests.add(test_name)

exit_code = 0
if missing_tests:
    print("Missing a test for the following plugins:")
    for test_name in missing_tests:
        if test_name in modules_without_live_integration:
            print(f"    {test_name} [OK, {modules_without_live_integration[test_name]}]")
        else:
            print(f"    {test_name}")
            exit_code = 1

unused_tests = [test_name for test_name in tests if test_name not in matched_tests]
if unused_tests:
    print("We have tests for no plugins:")
    for test_name in unused_tests:
        print(f"    {test_name}")
    exit_code = 1

exit(exit_code)
