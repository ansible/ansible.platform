# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for PlatformService.manage_associations/manage_sub_resource/copy_resource."""

from __future__ import absolute_import, division, print_function

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.inventory import InventoryTransformMixin_v2
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformService
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.base_client import BaseAPIClient

__metaclass__ = type


def _service(base_url="https://gw.example.com"):
    service = PlatformService.__new__(PlatformService)
    service.record_activity = MagicMock()
    service.session = MagicMock()
    service.cache = {}
    service.base_url = base_url
    service.request_timeout = 30
    service.config = None
    service.verify_ssl = True
    service.ca_bundle = None
    service.api_versions = {"gateway": "2", "controller": "2"}
    service.lookup_resource_id = MagicMock()
    service.search_api = MagicMock()
    service._make_request = MagicMock()
    service.get_api_version = MagicMock(return_value="2")
    return service


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data or {}
    r.raise_for_status = MagicMock()
    return r


class TestManageAssociations(unittest.TestCase):
    def test_check_mode_compares_without_writes(self):
        """Dry-run comparisons detect additions, removals, and unchanged sets."""
        service = _service()
        service.search_api.return_value = {"results": [{"id": 1}]}
        for desired, preserve, expected in (([2], False, True), ([], False, True), ([1], False, False), ([], True, False)):
            with self.subTest(desired=desired, preserve=preserve):
                changed = service.manage_associations(
                    "/api/controller/v2/groups", 42, "hosts", desired, "hosts", "name", preserve_existing=preserve, check_mode=True
                )
                self.assertEqual(changed, expected)
        service.session.post.assert_not_called()
        service._make_request.assert_not_called()

    def test_ordered_check_mode_detects_reorder(self):
        """Instance group priority is order-sensitive in check mode."""
        service = _service()
        service.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}
        self.assertTrue(
            service.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2, 1],
                "instance_groups",
                "name",
                service="controller",
                check_mode=True,
            )
        )
        self.assertFalse(
            service.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [1, 2],
                "instance_groups",
                "name",
                service="controller",
                check_mode=True,
            )
        )
        service.session.post.assert_not_called()

    def setUp(self):
        self.svc = _service()

    def test_lookup_resource_id_rejects_ambiguous_name_when_unique_required(self):
        self.svc.lookup_resource_id = BaseAPIClient.lookup_resource_id.__get__(self.svc, PlatformService)
        self.svc.search_api = PlatformService.search_api.__get__(self.svc, PlatformService)
        self.svc.get_api_version = MagicMock(return_value="2")
        cache_key = self.svc._resource_lookup_cache_key("controller", "inventories", "name", "shared")
        self.svc.cache[cache_key] = 10
        self.svc._make_request.return_value = _resp(json_data={"count": 2, "results": [{"id": 10, "name": "shared"}, {"id": 20, "name": "shared"}]})

        with self.assertRaisesRegex(ValueError, "matched multiple resources"):
            self.svc.lookup_resource_id("inventories", "name", "shared", service="controller", require_unique=True)

        self.svc._make_request.assert_called_once()
        self.assertEqual(self.svc.cache[cache_key], 10)

    def test_unique_lookup_does_not_cache_result(self):
        self.svc.lookup_resource_id = BaseAPIClient.lookup_resource_id.__get__(self.svc, PlatformService)
        self.svc.search_api = PlatformService.search_api.__get__(self.svc, PlatformService)
        self.svc.get_api_version = MagicMock(return_value="2")
        self.svc._make_request.return_value = _resp(json_data={"count": 1, "results": [{"id": 15, "name": "shared"}]})

        result = self.svc.lookup_resource_id("inventories", "name", "shared", service="controller", require_unique=True)

        cache_key = self.svc._resource_lookup_cache_key("controller", "inventories", "name", "shared")
        self.assertEqual(result, 15)
        self.assertNotIn(cache_key, self.svc.cache)

    def test_lookup_refreshes_resource_id_after_delete(self):
        self.svc.lookup_resource_id = PlatformService.lookup_resource_id.__get__(self.svc, PlatformService)
        self.svc.search_api = PlatformService.search_api.__get__(self.svc, PlatformService)
        self.svc.get_api_version = MagicMock(return_value="2")
        cache_key = self.svc._resource_lookup_cache_key("controller", "inventories", "name", "recreated")
        self.svc.cache[cache_key] = 14
        self.svc._make_request.side_effect = [
            _resp(),
            _resp(json_data={"count": 1, "results": [{"id": 29, "name": "recreated"}]}),
        ]
        context = SimpleNamespace(service="controller", api_version="2")

        self.svc._delete_resource(SimpleNamespace(id=14), InventoryTransformMixin_v2, context)
        resource_id = self.svc.lookup_resource_id("inventories", "name", "recreated", service="controller", require_unique=False)

        self.assertEqual(resource_id, 29)
        self.assertEqual(self.svc._make_request.call_count, 2)
        delete_call, lookup_call = self.svc._make_request.call_args_list
        self.assertEqual(delete_call.args[0], "delete")
        self.assertIn("/inventories/14/", delete_call.args[1])
        self.assertEqual(lookup_call.args[0], "get")
        self.assertEqual(lookup_call.kwargs["params"], {"name": "recreated"})
        self.assertEqual(self.svc.cache[cache_key], 29)

    def test_associates_and_disassociates_to_reconcile(self):
        self.svc.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}
        self.svc.lookup_resource_id.side_effect = lambda endpoint, field, value, service, extra_query_params=None: {"cred-a": 3}[value]

        changed = self.svc.manage_associations(
            "/api/controller/v2/job_templates",
            42,
            "credentials",
            ["cred-a", 1],
            "credentials",
            "name",
            service="controller",
        )

        self.assertTrue(changed)
        expected_url = "https://gw.example.com/api/controller/v2/job_templates/42/credentials/"
        self.assertTrue(all(c.args[0] == expected_url for c in self.svc.session.post.call_args_list))
        payloads = [c.kwargs["json"] for c in self.svc.session.post.call_args_list]
        # Unordered fields must add before remove so a failed associate leaves current membership intact.
        self.assertEqual(payloads, [{"id": 3, "associate": True}, {"id": 2, "disassociate": True}])

    def test_preserve_existing_keeps_unrequested_associations(self):
        self.svc.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}
        self.svc.lookup_resource_id.side_effect = lambda endpoint, field, value, service, extra_query_params=None: {"cred-c": 3}[value]

        changed = self.svc.manage_associations(
            "/api/controller/v2/job_templates",
            42,
            "credentials",
            ["cred-c"],
            "credentials",
            "name",
            service="controller",
            preserve_existing=True,
        )

        self.assertTrue(changed)
        payloads = [call.kwargs["json"] for call in self.svc.session.post.call_args_list]
        self.assertIn({"id": 3, "associate": True}, payloads)
        self.assertNotIn({"id": 1, "disassociate": True}, payloads)
        self.assertNotIn({"id": 2, "disassociate": True}, payloads)

    def test_no_change_when_already_in_sync(self):
        self.svc.search_api.return_value = {"results": [{"id": 1}]}

        changed = self.svc.manage_associations(
            "/api/controller/v2/job_templates",
            42,
            "credentials",
            [1],
            "credentials",
            "name",
        )

        self.assertFalse(changed)
        self.svc.session.post.assert_not_called()

    def test_ordered_reorder_clears_and_reassociates_in_sequence(self):
        """Same membership with a new order must rewrite associations in priority order."""
        self.svc.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}

        changed = self.svc.manage_associations(
            "/api/controller/v2/organizations",
            7,
            "instance_groups",
            [2, 1],
            "instance_groups",
            "name",
            service="controller",
        )

        self.assertTrue(changed)
        payloads = [call.kwargs["json"] for call in self.svc.session.post.call_args_list]
        self.assertEqual(
            payloads,
            [
                {"id": 1, "disassociate": True},
                {"id": 2, "disassociate": True},
                {"id": 2, "associate": True},
                {"id": 1, "associate": True},
            ],
        )

    def test_ordered_same_sequence_is_unchanged(self):
        self.svc.search_api.return_value = {"results": [{"id": 2}, {"id": 1}]}

        changed = self.svc.manage_associations(
            "/api/controller/v2/organizations",
            7,
            "instance_groups",
            [2, 1],
            "instance_groups",
            "name",
            service="controller",
        )

        self.assertFalse(changed)
        self.svc.session.post.assert_not_called()

    def test_unordered_ignores_sequence(self):
        """Non-ordered associations still treat equal membership as unchanged."""
        self.svc.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}

        changed = self.svc.manage_associations(
            "/api/controller/v2/job_templates",
            42,
            "credentials",
            [2, 1],
            "credentials",
            "name",
            service="controller",
        )

        self.assertFalse(changed)
        self.svc.session.post.assert_not_called()

    def test_blank_association_entry_is_rejected(self):
        self.svc.search_api.return_value = {"results": [{"id": 1}]}

        with self.assertRaisesRegex(ValueError, "must not be blank"):
            self.svc.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                ["", 1],
                "instance_groups",
                "name",
                service="controller",
            )

        self.svc.session.post.assert_not_called()

    def test_unresolved_association_entry_is_rejected(self):
        self.svc.lookup_resource_id.return_value = None
        self.svc.search_api.return_value = {"results": [{"id": 1}]}

        with self.assertRaisesRegex(ValueError, "Could not resolve association entry"):
            self.svc.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                ["missing-ig"],
                "instance_groups",
                "name",
                service="controller",
            )

        self.svc.session.post.assert_not_called()

    def test_ordered_missing_numeric_id_rejected_before_writes(self):
        """Bogus numeric IDs must fail before ordered detach/rewrite starts."""
        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError

        self.svc.search_api.side_effect = [
            {"results": [{"id": 1}, {"id": 2}]},
            {"id": 2},
            {"id": 1},
            APIError("not found", status_code=404),
        ]

        with self.assertRaisesRegex(ValueError, "ID 999999 was not found"):
            self.svc.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2, 1, 999999],
                "instance_groups",
                "name",
                service="controller",
            )

        self.svc.session.post.assert_not_called()

    def test_ordered_attach_failure_restores_original_order(self):
        """If a later associate fails after mutation, restore the original ordered list."""
        self.svc.search_api.side_effect = [
            {"results": [{"id": 1}, {"id": 2}]},
            {"id": 2},
            {"id": 1},
            {"id": 3},
            {"results": [{"id": 2}, {"id": 1}]},
        ]

        def _post(url, json=None, timeout=None, verify=None):
            resp = _resp()
            if json == {"id": 3, "associate": True}:
                import requests

                http_error = requests.exceptions.HTTPError(response=resp)
                resp.raise_for_status.side_effect = http_error
            return resp

        self.svc.session.post.side_effect = _post

        with self.assertRaisesRegex(ValueError, "Failed to associate instance_groups ID 3"):
            self.svc.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2, 1, 3],
                "instance_groups",
                "name",
                service="controller",
            )

        payloads = [call.kwargs["json"] for call in self.svc.session.post.call_args_list]
        self.assertEqual(
            payloads,
            [
                {"id": 1, "disassociate": True},
                {"id": 2, "disassociate": True},
                {"id": 2, "associate": True},
                {"id": 1, "associate": True},
                {"id": 3, "associate": True},
                {"id": 2, "disassociate": True},
                {"id": 1, "disassociate": True},
                {"id": 1, "associate": True},
                {"id": 2, "associate": True},
            ],
        )

    def test_ordered_restore_attempts_all_readds_then_reports_unrestored_ids(self):
        """A failed restore re-add must not skip later original IDs."""
        self.svc.search_api.side_effect = [
            {"results": [{"id": 1}, {"id": 2}]},
            {"id": 2},
            {"id": 1},
            {"id": 3},
            {"results": [{"id": 2}, {"id": 1}]},
        ]
        associate_one_calls = []

        def _post(url, json=None, timeout=None, verify=None):
            resp = _resp()
            if json == {"id": 3, "associate": True}:
                import requests

                http_error = requests.exceptions.HTTPError(response=resp)
                resp.raise_for_status.side_effect = http_error
                return resp
            if json == {"id": 1, "associate": True}:
                associate_one_calls.append(True)
                if len(associate_one_calls) >= 2:
                    raise OSError("restore associate 1 failed")
            return resp

        self.svc.session.post.side_effect = _post

        with self.assertRaisesRegex(ValueError, r"Unrestored association IDs: \[1\]"):
            self.svc.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2, 1, 3],
                "instance_groups",
                "name",
                service="controller",
            )

        payloads = [call.kwargs["json"] for call in self.svc.session.post.call_args_list]
        self.assertEqual(payloads[-1], {"id": 2, "associate": True})
        self.assertGreaterEqual(len(associate_one_calls), 2)

    def test_ordered_transport_failure_after_write_restores_original_order(self):
        """Transport errors after a committed write must still trigger restore."""
        self.svc.search_api.side_effect = [
            {"results": [{"id": 1}]},
            {"id": 2},
            {"results": []},
        ]

        def _post(url, json=None, timeout=None, verify=None):
            if json == {"id": 2, "associate": True}:
                raise OSError("connection lost")
            return _resp()

        self.svc.session.post.side_effect = _post

        with self.assertRaises(OSError):
            self.svc.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2],
                "instance_groups",
                "name",
                service="controller",
            )

        payloads = [call.kwargs["json"] for call in self.svc.session.post.call_args_list]
        self.assertEqual(
            payloads,
            [
                {"id": 1, "disassociate": True},
                {"id": 2, "associate": True},
                {"id": 1, "associate": True},
            ],
        )

    def test_numeric_desired_items_skip_lookup(self):
        self.svc.search_api.return_value = {"results": []}

        self.svc.manage_associations("/api/controller/v2/job_templates", 42, "credentials", [5], "credentials", "name")

        self.svc.lookup_resource_id.assert_not_called()

    def test_multiple_names_are_resolved_in_one_query(self):
        self.svc.api_versions = {"gateway": "2"}
        self.svc.search_api.side_effect = [
            {"results": [{"id": 3, "name": "cred-a"}, {"id": 4, "name": "cred-b"}]},
            {"results": [{"id": 3}, {"id": 4}]},
        ]

        changed = self.svc.manage_associations("/api/controller/v2/job_templates", 42, "credentials", ["cred-a", "cred-b"], "credentials", "name")

        self.assertFalse(changed)
        self.assertEqual(self.svc.search_api.call_args_list[0].kwargs["query_params"], {"name__in": "cred-a,cred-b"})
        self.svc.lookup_resource_id.assert_not_called()

    def test_long_name_list_is_split_to_fit_url_limit(self):
        self.svc.api_versions = {"gateway": "2"}
        names = [f"credential-{index:02d}-" + "x" * 340 for index in range(20)]
        ids_by_name = {name: index + 1 for index, name in enumerate(names)}

        def search_api(endpoint, query_params=None, **kwargs):
            if query_params:
                return {"results": [{"id": ids_by_name[name], "name": name} for name in query_params["name__in"].split(",")]}
            return {"results": [{"id": i + 1} for i in range(len(names))]}

        self.svc.search_api.side_effect = search_api

        changed = self.svc.manage_associations("/api/controller/v2/job_templates", 42, "credentials", names, "credentials", "name")

        self.assertFalse(changed)
        lookup_calls = [call for call in self.svc.search_api.call_args_list if call.kwargs.get("query_params")]
        self.assertGreater(len(lookup_calls), 1)
        for call in lookup_calls:
            url = self.svc._build_url(call.args[0], call.kwargs["query_params"])
            self.assertLessEqual(len(url.encode("utf-8")), self.svc.MAX_BATCH_LOOKUP_URL_BYTES)

    def test_association_error_identifies_resource_id(self):
        class FakeHTTPError(Exception):
            pass

        response = _resp()
        response.raise_for_status.side_effect = FakeHTTPError("404 missing")
        self.svc.search_api.return_value = {"results": []}
        self.svc.session.post.return_value = response

        requests_stub = SimpleNamespace(exceptions=SimpleNamespace(HTTPError=FakeHTTPError))
        with patch(
            "ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager._get_requests",
            return_value=requests_stub,
        ):
            with self.assertRaisesRegex(ValueError, "Failed to associate credentials ID 5"):
                self.svc.manage_associations("/api/controller/v2/job_templates", 42, "credentials", [5], "credentials", "name")

    def test_relative_association_path_uses_requested_service(self):
        self.svc.get_api_version = MagicMock(return_value="2")
        self.svc.search_api.return_value = {"results": []}

        self.svc.manage_associations("job_templates", 42, "credentials", [5], "credentials", "name", service="controller")

        self.svc.search_api.assert_called_once_with(
            "/api/controller/v2/job_templates/42/credentials/", return_all=True, max_objects=100000, service="controller"
        )
        self.svc.session.post.assert_called_once_with(
            "https://gw.example.com/api/controller/v2/job_templates/42/credentials/",
            json={"id": 5, "associate": True},
            timeout=30,
            verify=True,
        )

    def test_current_associations_are_paginated(self):
        """Regression test: associations beyond page 1 must not be treated as absent."""
        # 30 existing associations (ids 1-30), spanning what would be 2 pages at page_size=25.
        self.svc.search_api.return_value = {"results": [{"id": i} for i in range(1, 31)]}

        changed = self.svc.manage_associations("/api/controller/v2/job_templates", 42, "credentials", list(range(1, 31)), "credentials", "name")

        # All 30 are already associated and desired — nothing to do, and crucially no
        # disassociate calls for ids that would have been invisible without pagination.
        self.assertFalse(changed)
        self.svc.session.post.assert_not_called()
        self.svc.search_api.assert_called_once_with(
            "/api/controller/v2/job_templates/42/credentials/", return_all=True, max_objects=100000, service="gateway"
        )

    def test_current_associations_over_200_follow_multiple_pages(self):
        """All association pages are considered when reconciling more than 200 items."""
        association_path = "/api/controller/v2/job_templates/42/credentials/"
        page1 = {
            "count": 250,
            "results": [{"id": i} for i in range(1, 201)],
            "next": association_path + "?page=2",
        }
        page2 = {"count": 250, "results": [{"id": i} for i in range(201, 251)], "next": None}
        self.svc._make_request = MagicMock(side_effect=[_resp(json_data=page1), _resp(json_data=page2)])
        self.svc.search_api = PlatformService.search_api.__get__(self.svc, PlatformService)

        changed = self.svc.manage_associations(
            "/api/controller/v2/job_templates",
            42,
            "credentials",
            list(range(1, 251)),
            "credentials",
            "name",
        )

        self.assertFalse(changed)
        self.assertEqual(self.svc._make_request.call_count, 2)
        self.assertEqual(
            self.svc._make_request.call_args_list[1].args[1],
            "https://gw.example.com" + association_path + "?page=2",
        )
        self.svc.session.post.assert_not_called()

    def test_extra_query_params_passed_to_lookup(self):
        self.svc.lookup_resource_id.side_effect = lambda endpoint, field, value, service, extra_query_params=None: {"my-label": 7}[value]
        self.svc.search_api.return_value = {"results": []}

        self.svc.manage_associations(
            "/api/controller/v2/workflow_job_templates",
            10,
            "labels",
            ["my-label"],
            "labels",
            "name",
            service="controller",
            extra_query_params={"organization": 42},
        )

        self.svc.lookup_resource_id.assert_called_once_with(
            "labels",
            "name",
            "my-label",
            service="controller",
            extra_query_params={"organization": 42},
        )

    def test_extra_query_params_in_batch_query(self):
        self.svc.get_api_version = MagicMock(return_value="2")
        self.svc.search_api.side_effect = [
            {"results": [{"id": 7, "name": "label-a"}, {"id": 8, "name": "label-b"}]},
            {"results": []},
        ]

        self.svc.manage_associations(
            "/api/controller/v2/workflow_job_templates",
            10,
            "labels",
            ["label-a", "label-b"],
            "labels",
            "name",
            service="controller",
            extra_query_params={"organization": 42},
        )

        batch_call = self.svc.search_api.call_args_list[0]
        self.assertEqual(batch_call.kwargs["query_params"], {"name__in": "label-a,label-b", "organization": 42})


class TestManageSubResource(unittest.TestCase):
    def setUp(self):
        self.svc = _service()

    def test_none_data_is_noop(self):
        changed = self.svc.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", None)
        self.assertFalse(changed)
        self.svc.session.get.assert_not_called()

    def test_empty_dict_deletes(self):
        self.svc.session.get.return_value = _resp(json_data={"name": "Existing"})
        self.svc.session.delete.return_value = _resp(status_code=200)
        changed = self.svc.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", {})
        self.assertTrue(changed)
        self.svc.session.delete.assert_called_once_with("https://gw.example.com/api/controller/v2/job_templates/42/survey_spec/", timeout=30, verify=True)

    def test_empty_dict_delete_404_is_not_changed(self):
        self.svc.session.get.return_value = _resp(json_data={"name": "Existing"})
        self.svc.session.delete.return_value = _resp(status_code=404)
        changed = self.svc.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", {})
        self.assertFalse(changed)

    def test_same_data_is_noop(self):
        spec = {"name": "survey", "spec": []}
        self.svc.session.get.return_value = _resp(json_data=spec)
        changed = self.svc.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", spec)
        self.assertFalse(changed)
        self.svc.session.post.assert_not_called()

    def test_different_data_posts_update(self):
        self.svc.session.get.return_value = _resp(json_data={"name": "old"})
        new_spec = {"name": "new"}
        changed = self.svc.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", new_spec)
        self.assertTrue(changed)
        self.svc.session.post.assert_called_once_with(
            "https://gw.example.com/api/controller/v2/job_templates/42/survey_spec/", json=new_spec, timeout=30, verify=True
        )


class TestCopyResource(unittest.TestCase):
    def setUp(self):
        self.svc = _service()

    def test_numeric_source_skips_lookup(self):
        self.svc.session.post.return_value = _resp(json_data={"id": 99, "name": "copied"})

        result = self.svc.copy_resource("job_template", "7", "copied", "/api/controller/v2/job_templates")

        self.svc.session.get.assert_not_called()
        self.svc.session.post.assert_called_once_with(
            "https://gw.example.com/api/controller/v2/job_templates/7/copy/", json={"name": "copied"}, timeout=30, verify=True
        )
        self.assertEqual(result, {"id": 99, "name": "copied"})

    def test_name_source_resolves_via_lookup_then_copies(self):
        self.svc.session.get.return_value = _resp(json_data={"results": [{"id": 12}]})
        self.svc.session.post.return_value = _resp(json_data={"id": 99})

        self.svc.copy_resource("job_template", "source jt", "copied", "/api/controller/v2/job_templates")

        self.svc.session.post.assert_called_once_with(
            "https://gw.example.com/api/controller/v2/job_templates/12/copy/", json={"name": "copied"}, timeout=30, verify=True
        )

    def test_source_not_found_raises(self):
        self.svc.session.get.return_value = _resp(json_data={"results": []})

        with self.assertRaises(ValueError):
            self.svc.copy_resource("job_template", "missing", "copied", "/api/controller/v2/job_templates")


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize(
    "current,desired,changed",
    [({}, {}, False), ({"name": "Old"}, {}, True), ({"name": "Same"}, {"name": "Same"}, False), ({"name": "Old"}, {"name": "New"}, True)],
)
def test_subresource_comparison_and_clear_idempotency(check_mode, current, desired, changed):
    """Compare sub-resource state without writing during check mode."""
    client = _service()
    client.session.get.return_value.status_code = 200
    client.session.get.return_value.json.return_value = current
    assert client.manage_sub_resource("/api/controller/v2/workflow_job_templates", 7, "survey_spec", desired, check_mode=check_mode) is changed
    if check_mode or not changed:
        client.session.post.assert_not_called()
        client.session.delete.assert_not_called()
    else:
        method = client.session.delete if desired == {} else client.session.post
        method.assert_called_once()


def test_subresource_clear_dry_run_handles_absent_survey():
    """Treat a missing survey as an unchanged dry-run clear."""
    client = _service()
    client.session.get.return_value.status_code = 404
    assert client.manage_sub_resource("/api/controller/v2/workflow_job_templates", 7, "survey_spec", {}, check_mode=True) is False
    client.session.delete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
