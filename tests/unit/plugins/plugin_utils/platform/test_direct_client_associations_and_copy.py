# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for DirectHTTPClient.manage_associations/manage_sub_resource/copy_resource."""

from __future__ import absolute_import, division, print_function

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.inventory import InventoryTransformMixin_v2
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.base_client import BaseAPIClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError, ValidationError

__metaclass__ = type


def _client(base_url="https://gw.example.com"):
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client._authenticated = True
    client.base_url = base_url
    client.cache = {}
    client.api_versions = {"gateway": "2", "controller": "2"}
    client.api_version = "2"
    client.session = MagicMock()
    client.session.headers = {}
    client.lookup_resource_id = MagicMock()
    client.search_api = MagicMock()
    client.get_api_version = MagicMock(return_value="2")
    return client


def _http_resp(status=200, body=None):
    resp = MagicMock()
    resp.status = status
    resp.read.return_value = json.dumps(body or {}).encode("utf-8")
    return resp


class TestManageAssociations(unittest.TestCase):
    def test_check_mode_compares_without_writes(self):
        """Dry-run comparisons detect additions, removals, and unchanged sets."""
        client = _client()
        client._make_request = MagicMock()
        client.search_api.return_value = {"results": [{"id": 1}]}
        for desired, preserve, expected in (([2], False, True), ([], False, True), ([1], False, False), ([], True, False)):
            with self.subTest(desired=desired, preserve=preserve):
                changed = client.manage_associations("groups", 42, "hosts", desired, "hosts", "name", preserve_existing=preserve, check_mode=True)
                self.assertEqual(changed, expected)
        client._make_request.assert_not_called()

    def test_ordered_check_mode_detects_reorder(self):
        """Instance group priority is order-sensitive in check mode."""
        client = _client()
        client._make_request = MagicMock()
        client.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}
        self.assertTrue(
            client.manage_associations(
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
            client.manage_associations(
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
        client._make_request.assert_not_called()

    def setUp(self):
        self.client = _client()

    def test_associates_and_disassociates_to_reconcile(self):
        self.client.lookup_resource_id.side_effect = lambda endpoint, field, value, service, extra_query_params=None: {"cred-a": 3}[value]
        self.client.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations(
                "/api/controller/v2/job_templates",
                42,
                "credentials",
                ["cred-a", 1],
                "credentials",
                "name",
                service="controller",
            )

        self.assertTrue(changed)
        post_calls = [c for c in mock_request.call_args_list if c.args[0] == "POST"]
        payloads = [c.kwargs["json"] for c in post_calls]
        # Unordered fields must add before remove so a failed associate leaves current membership intact.
        self.assertEqual(payloads, [{"id": 3, "associate": True}, {"id": 2, "disassociate": True}])

    def test_preserve_existing_keeps_unrequested_associations(self):
        self.client.lookup_resource_id.side_effect = lambda endpoint, field, value, service, extra_query_params=None: {"cred-c": 3}[value]
        self.client.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations(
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
        payloads = [call.kwargs["json"] for call in mock_request.call_args_list]
        self.assertIn({"id": 3, "associate": True}, payloads)
        self.assertNotIn({"id": 1, "disassociate": True}, payloads)
        self.assertNotIn({"id": 2, "disassociate": True}, payloads)

    def test_no_change_when_already_in_sync(self):
        self.client.search_api.return_value = {"results": [{"id": 1}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations("/api/controller/v2/job_templates", 42, "credentials", [1], "credentials", "name")

        self.assertFalse(changed)
        mock_request.assert_not_called()

    def test_ordered_reorder_clears_and_reassociates_in_sequence(self):
        """Same membership with a new order must rewrite associations in priority order."""
        self.client.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2, 1],
                "instance_groups",
                "name",
                service="controller",
            )

        self.assertTrue(changed)
        payloads = [call.kwargs["json"] for call in mock_request.call_args_list]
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
        self.client.search_api.return_value = {"results": [{"id": 2}, {"id": 1}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations(
                "/api/controller/v2/organizations",
                7,
                "instance_groups",
                [2, 1],
                "instance_groups",
                "name",
                service="controller",
            )

        self.assertFalse(changed)
        mock_request.assert_not_called()

    def test_unordered_ignores_sequence(self):
        """Non-ordered associations still treat equal membership as unchanged."""
        self.client.search_api.return_value = {"results": [{"id": 1}, {"id": 2}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations(
                "/api/controller/v2/job_templates",
                42,
                "credentials",
                [2, 1],
                "credentials",
                "name",
                service="controller",
            )

        self.assertFalse(changed)
        mock_request.assert_not_called()

    def test_blank_association_entry_is_rejected(self):
        self.client.search_api.return_value = {"results": [{"id": 1}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            with self.assertRaisesRegex(ValueError, "must not be blank"):
                self.client.manage_associations(
                    "/api/controller/v2/organizations",
                    7,
                    "instance_groups",
                    ["", 1],
                    "instance_groups",
                    "name",
                    service="controller",
                )

        mock_request.assert_not_called()

    def test_unresolved_association_entry_is_rejected(self):
        self.client.lookup_resource_id.return_value = None
        self.client.search_api.return_value = {"results": [{"id": 1}]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            with self.assertRaisesRegex(ValueError, "Could not resolve association entry"):
                self.client.manage_associations(
                    "/api/controller/v2/organizations",
                    7,
                    "instance_groups",
                    ["missing-ig"],
                    "instance_groups",
                    "name",
                    service="controller",
                )

        mock_request.assert_not_called()

    def test_ordered_missing_numeric_id_rejected_before_writes(self):
        """Bogus numeric IDs must fail before ordered detach/rewrite starts."""
        self.client.search_api.side_effect = [
            {"results": [{"id": 1}, {"id": 2}]},
            {"id": 2},
            {"id": 1},
            APIError("not found", status_code=404),
        ]

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            with self.assertRaisesRegex(ValueError, "ID 999999 was not found"):
                self.client.manage_associations(
                    "/api/controller/v2/organizations",
                    7,
                    "instance_groups",
                    [2, 1, 999999],
                    "instance_groups",
                    "name",
                    service="controller",
                )

        mock_request.assert_not_called()

    def test_ordered_attach_failure_restores_original_order(self):
        """If a later associate fails after mutation, restore the original ordered list."""
        self.client.search_api.side_effect = [
            {"results": [{"id": 1}, {"id": 2}]},
            {"id": 2},
            {"id": 1},
            {"id": 3},
            {"results": [{"id": 2}, {"id": 1}]},
        ]

        def _post(method, url, operation=None, resource=None, json=None, **kwargs):
            if json == {"id": 3, "associate": True}:
                raise APIError("rejected", operation="associate", resource="instance_groups", status_code=400)
            return _http_resp()

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=_post) as mock_request:
            with self.assertRaisesRegex(APIError, "Failed to associate instance_groups ID 3"):
                self.client.manage_associations(
                    "/api/controller/v2/organizations",
                    7,
                    "instance_groups",
                    [2, 1, 3],
                    "instance_groups",
                    "name",
                    service="controller",
                )

        payloads = [call.kwargs["json"] for call in mock_request.call_args_list]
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
        self.client.search_api.side_effect = [
            {"results": [{"id": 1}, {"id": 2}]},
            {"id": 2},
            {"id": 1},
            {"id": 3},
            {"results": [{"id": 2}, {"id": 1}]},
        ]
        associate_one_calls = []

        def _post(method, url, operation=None, resource=None, json=None, **kwargs):
            if json == {"id": 3, "associate": True}:
                raise APIError("rejected", operation="associate", resource="instance_groups", status_code=400)
            if json == {"id": 1, "associate": True}:
                associate_one_calls.append(True)
                if len(associate_one_calls) >= 2:
                    raise OSError("restore associate 1 failed")
            return _http_resp()

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=_post) as mock_request:
            with self.assertRaisesRegex(APIError, r"Unrestored association IDs: \[1\]"):
                self.client.manage_associations(
                    "/api/controller/v2/organizations",
                    7,
                    "instance_groups",
                    [2, 1, 3],
                    "instance_groups",
                    "name",
                    service="controller",
                )

        payloads = [call.kwargs["json"] for call in mock_request.call_args_list]
        self.assertIn({"id": 2, "associate": True}, payloads)
        # Rewrite associates 2 then 1, then fails on 3; restore clears and retries 1 (fails) then 2.
        self.assertEqual(payloads[-1], {"id": 2, "associate": True})
        self.assertGreaterEqual(associate_one_calls.__len__(), 2)

    def test_ordered_transport_failure_after_write_restores_original_order(self):
        """Transport errors after a committed write must still trigger restore."""
        self.client.search_api.side_effect = [
            {"results": [{"id": 1}]},
            {"id": 2},
            {"results": []},
        ]

        def _post(method, url, operation=None, resource=None, json=None, **kwargs):
            if json == {"id": 2, "associate": True}:
                raise OSError("connection lost")
            return _http_resp()

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=_post) as mock_request:
            with self.assertRaises(OSError):
                self.client.manage_associations(
                    "/api/controller/v2/organizations",
                    7,
                    "instance_groups",
                    [2],
                    "instance_groups",
                    "name",
                    service="controller",
                )

        payloads = [call.kwargs["json"] for call in mock_request.call_args_list]
        self.assertEqual(
            payloads,
            [
                {"id": 1, "disassociate": True},
                {"id": 2, "associate": True},
                {"id": 1, "associate": True},
            ],
        )

    def test_current_associations_are_paginated(self):
        """Regression test: associations beyond page 1 must not be treated as absent."""
        self.client.search_api.return_value = {"results": [{"id": i} for i in range(1, 31)]}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_associations("/api/controller/v2/job_templates", 42, "credentials", list(range(1, 31)), "credentials", "name")

        self.assertFalse(changed)
        mock_request.assert_not_called()
        self.client.search_api.assert_called_once_with(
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
        self.client.api_version = "2"
        self.client.search_api = DirectHTTPClient.search_api.__get__(self.client, DirectHTTPClient)

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=[_http_resp(body=page1), _http_resp(body=page2)]) as mock_request:
            changed = self.client.manage_associations(
                "/api/controller/v2/job_templates",
                42,
                "credentials",
                list(range(1, 251)),
                "credentials",
                "name",
            )

        self.assertFalse(changed)
        self.assertEqual(mock_request.call_count, 2)
        self.assertEqual(mock_request.call_args_list[1].args[1], "https://gw.example.com" + association_path + "?page=2")

    def test_multiple_names_are_resolved_in_one_query(self):
        self.client.search_api.side_effect = [
            {"results": [{"id": 3, "name": "cred-a"}, {"id": 4, "name": "cred-b"}]},
            {"results": [{"id": 3}, {"id": 4}]},
        ]

        changed = self.client.manage_associations("/api/controller/v2/job_templates", 42, "credentials", ["cred-a", "cred-b"], "credentials", "name")

        self.assertFalse(changed)
        self.assertEqual(self.client.search_api.call_args_list[0].kwargs["query_params"], {"name__in": "cred-a,cred-b"})
        self.client.lookup_resource_id.assert_not_called()

    def test_long_name_list_is_split_to_fit_url_limit(self):
        names = [f"credential-{index:02d}-" + "x" * 340 for index in range(20)]
        ids_by_name = {name: index + 1 for index, name in enumerate(names)}

        def search_api(endpoint, query_params=None, **kwargs):
            if query_params:
                return {"results": [{"id": ids_by_name[name], "name": name} for name in query_params["name__in"].split(",")]}
            return {"results": [{"id": i + 1} for i in range(len(names))]}

        self.client.search_api.side_effect = search_api

        changed = self.client.manage_associations("/api/controller/v2/job_templates", 42, "credentials", names, "credentials", "name")

        self.assertFalse(changed)
        lookup_calls = [call for call in self.client.search_api.call_args_list if call.kwargs.get("query_params")]
        self.assertGreater(len(lookup_calls), 1)
        for call in lookup_calls:
            url = self.client._build_url(call.args[0], call.kwargs["query_params"])
            self.assertLessEqual(len(url.encode("utf-8")), self.client.MAX_BATCH_LOOKUP_URL_BYTES)

    def test_association_error_identifies_resource_id(self):
        self.client.search_api.return_value = {"results": []}
        error = APIError("API request failed: HTTP 404", operation="associate", resource="credentials", status_code=404)

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=error):
            with self.assertRaisesRegex(APIError, "Failed to associate credentials ID 5"):
                self.client.manage_associations("/api/controller/v2/job_templates", 42, "credentials", [5], "credentials", "name")

    def test_relative_association_path_uses_requested_service(self):
        self.client.get_api_version = MagicMock(return_value="2")
        self.client.search_api.return_value = {"results": []}

        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            self.client.manage_associations("job_templates", 42, "credentials", [5], "credentials", "name", service="controller")

        self.client.search_api.assert_called_once_with(
            "/api/controller/v2/job_templates/42/credentials/", return_all=True, max_objects=100000, service="controller"
        )
        mock_request.assert_called_once_with(
            "POST",
            "https://gw.example.com/api/controller/v2/job_templates/42/credentials/",
            operation="associate",
            resource="credentials",
            json={"id": 5, "associate": True},
        )

    def test_search_api_follows_relative_next_link(self):
        self.client.api_version = "2"
        pages = [
            _http_resp(body={"count": 3, "next": "/api/controller/v2/job_templates/42/labels/?page=2", "results": [{"id": 1}, {"id": 2}]}),
            _http_resp(body={"count": 3, "next": None, "results": [{"id": 3}]}),
        ]
        with unittest.mock.patch.object(self.client, "_make_request", side_effect=pages) as mock_request:
            result = DirectHTTPClient.search_api(self.client, "/api/controller/v2/job_templates/42/labels/", return_all=True)

        self.assertEqual([item["id"] for item in result["results"]], [1, 2, 3])
        self.assertEqual(mock_request.call_args_list[1].args[1], "https://gw.example.com/api/controller/v2/job_templates/42/labels/?page=2")

    def test_invalid_association_response_is_not_treated_as_empty(self):
        self.client.search_api = DirectHTTPClient.search_api.__get__(self.client)
        response = _http_resp()
        response.read.return_value = b"not json"

        with unittest.mock.patch.object(self.client, "_make_request", return_value=response):
            with self.assertRaises(json.JSONDecodeError):
                self.client.manage_associations("/api/controller/v2/job_templates", 42, "labels", [1], "labels", "name")

    def test_extra_query_params_passed_to_lookup(self):
        self.client.lookup_resource_id.side_effect = lambda endpoint, field, value, service, extra_query_params=None: {"my-label": 7}[value]
        self.client.search_api.return_value = {"results": []}

        with unittest.mock.patch.object(self.client, "_make_request"):
            self.client.manage_associations(
                "/api/controller/v2/workflow_job_templates",
                10,
                "labels",
                ["my-label"],
                "labels",
                "name",
                service="controller",
                extra_query_params={"organization": 42},
            )

        self.client.lookup_resource_id.assert_called_once_with("labels", "name", "my-label", service="controller", extra_query_params={"organization": 42})

    def test_extra_query_params_in_batch_query(self):
        self.client.api_versions["controller"] = "2"
        self.client.search_api.side_effect = [
            {"results": [{"id": 7, "name": "label-a"}, {"id": 8, "name": "label-b"}]},
            {"results": []},
        ]

        with unittest.mock.patch.object(self.client, "_make_request"):
            self.client.manage_associations(
                "/api/controller/v2/workflow_job_templates",
                10,
                "labels",
                ["label-a", "label-b"],
                "labels",
                "name",
                service="controller",
                extra_query_params={"organization": 42},
            )

        batch_call = self.client.search_api.call_args_list[0]
        self.assertEqual(batch_call.kwargs["query_params"], {"name__in": "label-a,label-b", "organization": 42})

    def test_batch_lookup_rejects_duplicate_names_without_scope(self):
        self.client.api_versions["controller"] = "2"
        self.client.search_api.return_value = {
            "count": 3,
            "results": [
                {"id": 7, "name": "shared"},
                {"id": 8, "name": "shared"},
                {"id": 9, "name": "other"},
            ],
        }

        with self.assertRaisesRegex(ValidationError, "name=shared matched multiple resources"):
            self.client._lookup_resource_ids("inventories", "name", ["shared", "other"], service="controller")

        self.client.search_api.assert_called_once_with(
            "/api/controller/v2/inventories/",
            query_params={"name__in": "shared,other"},
            return_all=True,
            max_objects=100000,
        )

    def test_same_name_inventory_lookups_are_scoped_by_organization(self):
        self.client.lookup_resource_id = BaseAPIClient.lookup_resource_id.__get__(self.client, DirectHTTPClient)
        self.client.search_api = DirectHTTPClient.search_api.__get__(self.client, DirectHTTPClient)
        self.client.get_api_version = MagicMock(return_value="2")
        inventories = [
            {"id": 10, "name": "shared", "organization": 1},
            {"id": 20, "name": "shared", "organization": 2},
        ]

        def find_inventories(method, url, **kwargs):
            filters = parse_qs(urlparse(url).query)
            matches = [
                inventory
                for inventory in inventories
                if inventory["name"] == filters["name"][0] and str(inventory["organization"]) == filters["organization"][0]
            ]
            return _http_resp(body={"results": matches})

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=find_inventories) as mock_request:
            id1 = self.client.lookup_resource_id(
                "inventories", "name", "shared", service="controller", extra_query_params={"organization": 1}, require_unique=True
            )
            id2 = self.client.lookup_resource_id(
                "inventories", "name", "shared", service="controller", extra_query_params={"organization": 2}, require_unique=True
            )

        self.assertEqual(id1, 10)
        self.assertEqual(id2, 20)
        query_filters = [parse_qs(urlparse(call.args[1]).query) for call in mock_request.call_args_list]
        self.assertEqual(query_filters, [{"name": ["shared"], "organization": ["1"]}, {"name": ["shared"], "organization": ["2"]}])

    def test_lookup_rejects_ambiguous_name_when_unique_required(self):
        self.client.lookup_resource_id = BaseAPIClient.lookup_resource_id.__get__(self.client, DirectHTTPClient)
        self.client.search_api = DirectHTTPClient.search_api.__get__(self.client, DirectHTTPClient)
        self.client.get_api_version = MagicMock(return_value="2")
        cache_key = self.client._resource_lookup_cache_key("controller", "inventories", "name", "shared")
        self.client.cache[cache_key] = 10
        duplicate_results = _http_resp(body={"count": 2, "results": [{"id": 10, "name": "shared"}, {"id": 20, "name": "shared"}]})

        with unittest.mock.patch.object(self.client, "_make_request", return_value=duplicate_results) as mock_request:
            with self.assertRaisesRegex(ValueError, "matched multiple resources"):
                self.client.lookup_resource_id("inventories", "name", "shared", service="controller", require_unique=True)

        mock_request.assert_called_once()
        self.assertEqual(self.client.cache[cache_key], 10)

    def test_unique_lookup_does_not_cache_result(self):
        self.client.lookup_resource_id = BaseAPIClient.lookup_resource_id.__get__(self.client, DirectHTTPClient)
        self.client.search_api = DirectHTTPClient.search_api.__get__(self.client, DirectHTTPClient)
        self.client.get_api_version = MagicMock(return_value="2")
        response = _http_resp(body={"count": 1, "results": [{"id": 15, "name": "shared"}]})

        with unittest.mock.patch.object(self.client, "_make_request", return_value=response):
            result = self.client.lookup_resource_id("inventories", "name", "shared", service="controller", require_unique=True)

        cache_key = self.client._resource_lookup_cache_key("controller", "inventories", "name", "shared")
        self.assertEqual(result, 15)
        self.assertNotIn(cache_key, self.client.cache)

    def test_lookup_refreshes_resource_id_after_delete(self):
        self.client.lookup_resource_id = DirectHTTPClient.lookup_resource_id.__get__(self.client, DirectHTTPClient)
        self.client.search_api = DirectHTTPClient.search_api.__get__(self.client, DirectHTTPClient)
        self.client.get_api_version = MagicMock(return_value="2")
        cache_key = self.client._resource_lookup_cache_key("controller", "inventories", "name", "recreated")
        self.client.cache[cache_key] = 14
        self.client._make_request = MagicMock(
            side_effect=[
                _http_resp(),
                _http_resp(body={"count": 1, "results": [{"id": 29, "name": "recreated"}]}),
            ]
        )
        context = SimpleNamespace(service="controller", api_version="2")

        self.client._delete_resource(SimpleNamespace(id=14), InventoryTransformMixin_v2, context)
        resource_id = self.client.lookup_resource_id("inventories", "name", "recreated", service="controller", require_unique=False)

        self.assertEqual(resource_id, 29)
        self.assertEqual(self.client._make_request.call_count, 2)
        self.assertEqual(self.client.cache[cache_key], 29)

    def test_delete_404_is_unchanged_and_invalidates_lookup_cache(self):
        cache_key = self.client._resource_lookup_cache_key("controller", "inventories", "name", "recreated")
        self.client.cache[cache_key] = 14
        self.client._make_request = MagicMock(side_effect=APIError("Resource not found", status_code=404))
        context = SimpleNamespace(service="controller", api_version="2")

        result = self.client._delete_resource(SimpleNamespace(id=14), InventoryTransformMixin_v2, context)

        self.assertEqual(result, {"changed": False, "id": 14})
        self.assertNotIn(cache_key, self.client.cache)
        self.client._make_request.assert_called_once()


class TestManageSubResource(unittest.TestCase):
    def setUp(self):
        self.client = _client()

    def test_none_data_is_noop(self):
        with unittest.mock.patch.object(self.client, "_make_request") as mock_request:
            changed = self.client.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", None)
        self.assertFalse(changed)
        mock_request.assert_not_called()

    def test_empty_dict_deletes(self):
        with unittest.mock.patch.object(self.client, "_make_request", return_value=_http_resp(body={"name": "Existing"}, status=200)) as mock_request:
            changed = self.client.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", {})
        self.assertTrue(changed)
        self.assertEqual(mock_request.call_count, 2)
        mock_request.assert_called_with(
            "DELETE", "https://gw.example.com/api/controller/v2/job_templates/42/survey_spec/", operation="delete_sub_resource", resource="survey_spec"
        )

    def test_empty_dict_delete_404_is_not_changed(self):
        not_found = APIError("API request failed: HTTP 404", operation="delete_sub_resource", resource="survey_spec", status_code=404)
        with unittest.mock.patch.object(self.client, "_make_request", side_effect=[_http_resp(body={"name": "Existing"}), not_found]):
            changed = self.client.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", {})
        self.assertFalse(changed)

    def test_empty_dict_delete_non_404_error_propagates(self):
        server_error = APIError("API request failed: HTTP 500", operation="delete_sub_resource", resource="survey_spec", status_code=500)
        with unittest.mock.patch.object(self.client, "_make_request", side_effect=server_error):
            with self.assertRaises(APIError):
                self.client.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", {})

    def test_same_data_is_noop(self):
        spec = {"name": "survey"}
        with unittest.mock.patch.object(self.client, "_make_request", return_value=_http_resp(body=spec)) as mock_request:
            changed = self.client.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", spec)
        self.assertFalse(changed)
        self.assertEqual(mock_request.call_count, 1)

    def test_different_data_posts_update(self):
        with unittest.mock.patch.object(self.client, "_make_request", return_value=_http_resp(body={"name": "old"})) as mock_request:
            changed = self.client.manage_sub_resource("/api/controller/v2/job_templates", 42, "survey_spec", {"name": "new"})
        self.assertTrue(changed)
        self.assertEqual(mock_request.call_count, 2)
        self.assertEqual(mock_request.call_args_list[1].args[0], "POST")


class TestCopyResource(unittest.TestCase):
    def setUp(self):
        self.client = _client()

    def test_numeric_source_skips_lookup(self):
        with unittest.mock.patch.object(self.client, "_make_request", return_value=_http_resp(body={"id": 99})) as mock_request:
            result = self.client.copy_resource("job_template", "7", "copied", "/api/controller/v2/job_templates")

        self.assertEqual(mock_request.call_count, 1)
        mock_request.assert_called_once_with(
            "POST",
            "https://gw.example.com/api/controller/v2/job_templates/7/copy/",
            operation="copy_resource",
            resource="job_template",
            json={"name": "copied"},
        )
        self.assertEqual(result, {"id": 99})

    def test_name_source_resolves_then_copies(self):
        with unittest.mock.patch.object(
            self.client, "_make_request", side_effect=[_http_resp(body={"results": [{"id": 12}]}), _http_resp(body={"id": 99})]
        ) as mock_request:
            self.client.copy_resource("job_template", "source jt", "copied", "/api/controller/v2/job_templates")

        self.assertEqual(mock_request.call_count, 2)
        self.assertEqual(mock_request.call_args_list[1].args[0], "POST")
        self.assertEqual(
            mock_request.call_args_list[1].args[1],
            "https://gw.example.com/api/controller/v2/job_templates/12/copy/",
        )

    def test_source_not_found_raises(self):
        with unittest.mock.patch.object(self.client, "_make_request", return_value=_http_resp(body={"results": []})):
            with self.assertRaises(ValueError):
                self.client.copy_resource("job_template", "missing", "copied", "/api/controller/v2/job_templates")


class TestSearchApi(unittest.TestCase):
    def setUp(self):
        self.client = DirectHTTPClient.__new__(DirectHTTPClient)
        self.client._authenticated = True
        self.client.base_url = "https://gw.example.com"
        self.client.api_versions = {"controller": "2"}
        self.client.api_version = "2"
        self.client.cache = {}

    def _bad_json_response(self):
        resp = MagicMock()
        resp.read.return_value = b"not json"
        return resp

    def test_return_all_propagates_json_parse_failure(self):
        """manage_associations diffs this result against desired state, so a parse
        failure must fail the operation rather than be mistaken for an empty page."""
        with unittest.mock.patch.object(self.client, "_make_request", return_value=self._bad_json_response()):
            with self.assertRaises(json.JSONDecodeError):
                self.client.search_api("/api/controller/v2/job_templates/42/credentials/", return_all=True)

    def test_non_return_all_raises_on_json_parse_failure(self):
        with unittest.mock.patch.object(self.client, "_make_request", return_value=self._bad_json_response()):
            with self.assertRaises(json.JSONDecodeError):
                self.client.search_api("/api/controller/v2/job_templates/42/credentials/")

    def test_relative_endpoint_uses_requested_service(self):
        response = _http_resp(body={"count": 1, "results": [{"id": 42}]})
        with unittest.mock.patch.object(self.client, "_make_request", return_value=response) as mock_request:
            self.client.search_api("workflow_jobs/42/workflow_nodes", query_params={"job__name": "Approval"}, service="controller")

        self.assertEqual(mock_request.call_args.args[1], "https://gw.example.com/api/controller/v2/workflow_jobs/42/workflow_nodes/?job__name=Approval")

    def test_return_all_resolves_relative_next_link(self):
        first_page = _http_resp(
            body={
                "count": 2,
                "next": "/api/controller/v2/job_templates/42/credentials/?page=2",
                "results": [{"id": 1}],
            }
        )
        second_page = _http_resp(body={"count": 2, "next": None, "results": [{"id": 2}]})

        with unittest.mock.patch.object(self.client, "_make_request", side_effect=[first_page, second_page]) as mock_request:
            result = self.client.search_api("/api/controller/v2/job_templates/42/credentials/", return_all=True)

        self.assertEqual(mock_request.call_args_list[1].args[1], "https://gw.example.com/api/controller/v2/job_templates/42/credentials/?page=2")
        self.assertEqual(result["results"], [{"id": 1}, {"id": 2}])

    def test_return_all_raises_when_max_objects_is_exceeded(self):
        page1 = {
            "count": 3,
            "results": [{"id": 1}, {"id": 2}],
            "next": "/api/controller/v2/job_templates/42/credentials/?page=2",
        }
        with unittest.mock.patch.object(self.client, "_make_request", return_value=_http_resp(body=page1)) as mock_request:
            with self.assertRaisesRegex(ValueError, "max_objects=2"):
                self.client.search_api("/api/controller/v2/job_templates/42/credentials/", return_all=True, max_objects=2)
        mock_request.assert_called_once()

    def test_return_all_raises_when_pages_exceed_max_objects_with_stale_count(self):
        page1 = {"count": 1, "results": [{"id": 1}, {"id": 2}], "next": "/api/controller/v2/job_templates/42/credentials/?page=2"}
        page2 = {"count": 1, "results": [{"id": 3}, {"id": 4}], "next": None}
        with unittest.mock.patch.object(self.client, "_make_request", side_effect=[_http_resp(body=page1), _http_resp(body=page2)]):
            with self.assertRaisesRegex(ValueError, "max_objects=3"):
                self.client.search_api("/api/controller/v2/job_templates/42/credentials/", return_all=True, max_objects=3)


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize(
    "current,desired,changed",
    [({}, {}, False), ({"name": "Old"}, {}, True), ({"name": "Same"}, {"name": "Same"}, False), ({"name": "Old"}, {"name": "New"}, True)],
)
def test_subresource_comparison_and_clear_idempotency(check_mode, current, desired, changed):
    """Compare sub-resource state without writing during check mode."""
    client = _client()
    client._ensure_authenticated = MagicMock()
    client._make_request = MagicMock(return_value=_http_resp(body=current))
    assert client.manage_sub_resource("/api/controller/v2/workflow_job_templates", 7, "survey_spec", desired, check_mode=check_mode) is changed
    expected_methods = ["GET"]
    if changed and not check_mode:
        expected_methods.append("DELETE" if desired == {} else "POST")
    assert [call.args[0] for call in client._make_request.call_args_list] == expected_methods


def test_subresource_clear_dry_run_handles_absent_survey():
    """Treat a missing survey as an unchanged dry-run clear."""
    client = _client()
    client._ensure_authenticated = MagicMock()
    client._make_request = MagicMock(side_effect=APIError("Not found", status_code=404))
    assert client.manage_sub_resource("/api/controller/v2/workflow_job_templates", 7, "survey_spec", {}, check_mode=True) is False
    client.session.delete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
