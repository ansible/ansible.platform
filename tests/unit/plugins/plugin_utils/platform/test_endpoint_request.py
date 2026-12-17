"""Tests for shared endpoint request construction."""

import unittest

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import EndpointOperation, TransformContext, build_endpoint_request


class TestBuildEndpointRequest(unittest.TestCase):
    def test_projects_declared_fields_and_resolves_path_values(self):
        operation = EndpointOperation(
            path="/api/controller/v2/job_templates/{id}/launch/",
            method="POST",
            fields=["inventory", "limit", "extra_vars"],
            path_params=["id"],
        )
        context = TransformContext(manager=None, session=None, cache={}, api_version="2", service="controller", operation="launch")

        path, payload = build_endpoint_request(
            operation,
            {"inventory": 17, "limit": None, "extra_vars": {"env": "test"}, "wait": True},
            context,
            path_values={"id": 42},
        )

        self.assertEqual(
            {"path": path, "payload": payload},
            {
                "path": "/api/controller/v2/job_templates/42/launch/",
                "payload": {"inventory": 17, "extra_vars": {"env": "test"}},
            },
        )

    def test_preserves_explicit_nulls_and_flattened_body(self):
        operation = EndpointOperation(path="/api/gateway/v1/settings/", method="PATCH", fields=["settings"], flatten_body=True)
        context = TransformContext(manager=None, session=None, cache={}, api_version="1", service="gateway", operation="update")

        path, payload = build_endpoint_request(operation, {"settings": {"FOO": None}}, context)

        self.assertEqual({"path": path, "payload": payload}, {"path": "/api/gateway/v1/settings/", "payload": {"FOO": None}})

    def test_keeps_only_declared_null_fields(self):
        operation = EndpointOperation(path="/api/controller/v2/hosts/{id}/", method="PATCH", fields=["name", "organization"], path_params=["id"])
        context = TransformContext(manager=None, session=None, cache={}, api_version="2", service="controller", operation="update")

        path, payload = build_endpoint_request(operation, {"id": 5, "name": None, "organization": None}, context, fields_to_null={"name"})

        self.assertEqual({"path": path, "payload": payload}, {"path": "/api/controller/v2/hosts/5/", "payload": {"name": None}})

    def test_update_preserves_explicit_empty_strings_and_omits_missing_values(self):
        operation = EndpointOperation(
            path="/api/controller/v2/workflow_job_templates/{id}/",
            method="PATCH",
            fields=["description", "name", "scm_branch", "limit", "credential"],
            path_params=["id"],
        )
        context = TransformContext(manager=None, session=None, cache={}, api_version="2", service="controller", operation="update")

        path, payload = build_endpoint_request(
            operation,
            {"id": 3, "description": "", "name": "", "scm_branch": "", "limit": "", "credential": None},
            context,
            omit_empty_strings=True,
        )

        self.assertEqual(
            {"path": path, "payload": payload},
            {"path": "/api/controller/v2/workflow_job_templates/3/", "payload": {"description": "", "name": "", "scm_branch": "", "limit": ""}},
        )

    def test_omits_empty_strings_on_create_when_requested(self):
        operation = EndpointOperation(
            path="/api/controller/v2/workflow_job_templates/",
            method="POST",
            fields=["description", "limit"],
        )
        context = TransformContext(manager=None, session=None, cache={}, api_version="2", service="controller", operation="create")

        path, payload = build_endpoint_request(operation, {"description": "", "limit": ""}, context, omit_empty_strings=True)

        self.assertEqual(path, "/api/controller/v2/workflow_job_templates/")
        self.assertEqual(payload, {})

    def test_clearable_fields_keeps_only_declared_empty_strings(self):
        operation = EndpointOperation(
            path="/api/controller/v2/workflow_job_templates/{id}/",
            method="PATCH",
            fields=["description", "name", "scm_branch", "limit"],
            path_params=["id"],
            clearable_string_fields={"description", "scm_branch", "limit"},
        )
        context = TransformContext(manager=None, session=None, cache={}, api_version="2", service="controller", operation="update")

        path, payload = build_endpoint_request(
            operation,
            {"id": 3, "description": "", "name": "", "scm_branch": "", "limit": ""},
            context,
            omit_empty_strings=True,
        )

        self.assertEqual(payload, {"description": "", "scm_branch": "", "limit": ""})

    def test_empty_clearable_set_omits_all_empty_strings_on_update(self):
        operation = EndpointOperation(
            path="/api/gateway/v1/http_ports/{id}/",
            method="PATCH",
            fields=["name", "number"],
            path_params=["id"],
            clearable_string_fields=set(),
        )
        context = TransformContext(manager=None, session=None, cache={}, api_version="1", service="gateway", operation="update")

        path, payload = build_endpoint_request(
            operation,
            {"id": 5, "name": "", "number": 443},
            context,
            omit_empty_strings=True,
        )

        self.assertEqual(payload, {"number": 443})

    def test_no_clearable_declaration_keeps_all_empty_strings_on_update(self):
        """Backward compatibility: operations without clearable_string_fields keep all empty strings."""
        operation = EndpointOperation(
            path="/api/gateway/v1/resources/{id}/",
            method="PATCH",
            fields=["name", "description"],
            path_params=["id"],
        )
        context = TransformContext(manager=None, session=None, cache={}, api_version="1", service="gateway", operation="update")

        path, payload = build_endpoint_request(
            operation,
            {"id": 1, "name": "", "description": ""},
            context,
            omit_empty_strings=True,
        )

        self.assertEqual(payload, {"name": "", "description": ""})


if __name__ == "__main__":
    unittest.main()
