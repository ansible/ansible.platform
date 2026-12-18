# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for ambiguous Controller CRUD lookups."""

from __future__ import absolute_import, division, print_function

import json
import threading
import unittest
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.job_template import AnsibleJobTemplate
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.label import AnsibleLabel
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.job_template import JobTemplateTransformMixin_v2
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.label import LabelTransformMixin_v2
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformService
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import TransformContext


def _response(payload, direct):
    response = MagicMock()
    response.json.return_value = payload
    response.read.return_value = json.dumps(payload).encode() if direct else b""
    return response


def _client(client_mode, payload):
    if client_mode == "direct":
        client = DirectHTTPClient.__new__(DirectHTTPClient)
        client._lock = threading.Lock()
        client._http_request_count = 0
        client._authenticated = True
        client.api_versions = {"controller": "2"}
        client.api_version = "2"
    else:
        client = PlatformService.__new__(PlatformService)
        client.cache = {}
        client.record_activity = MagicMock()

    client.base_url = "https://gateway.example"
    client.api_versions = {"controller": "2"}
    client.session = MagicMock()
    client._make_request = MagicMock(return_value=_response(payload, direct=client_mode == "direct"))
    return client


def _context(client):
    return TransformContext(manager=client, session=client.session, cache={}, api_version="2", service="controller", operation="find")


def _query_params(client, client_mode):
    request = client._make_request.call_args
    if client_mode != "direct" and "params" in request.kwargs:
        return {key: [str(value)] for key, value in request.kwargs["params"].items()}
    return parse_qs(urlparse(request.args[1]).query)


class TestControllerLookupCollisions(unittest.TestCase):
    """Controller lookups must scope by organization or fail when ambiguous."""

    def test_job_template_lookup_is_scoped_by_organization(self):
        payload = {"count": 1, "results": [{"id": 202, "name": "Deploy", "organization": 20}]}
        ansible = AnsibleJobTemplate(name="Deploy", organization="20")

        for client_mode in ("direct", "persistent"):
            with self.subTest(client=client_mode):
                client = _client(client_mode, payload)
                result = client._find_resource(ansible, JobTemplateTransformMixin_v2, _context(client))

                self.assertEqual(result["id"], 202)
                self.assertEqual(_query_params(client, client_mode)["organization"], ["20"])

    def test_label_lookup_is_scoped_by_organization(self):
        payload = {"count": 1, "results": [{"id": 302, "name": "Deploy", "organization": 20}]}
        ansible = AnsibleLabel(name="Deploy", organization="20")

        for client_mode in ("direct", "persistent"):
            with self.subTest(client=client_mode):
                client = _client(client_mode, payload)
                result = client._find_resource(ansible, LabelTransformMixin_v2, _context(client))

                self.assertEqual(result["id"], 302)
                self.assertEqual(_query_params(client, client_mode)["organization"], ["20"])

    def test_unscoped_controller_name_collision_fails_in_both_client_modes(self):
        payload = {
            "count": 2,
            "results": [
                {"id": 101, "name": "Deploy", "organization": 10},
                {"id": 202, "name": "Deploy", "organization": 20},
            ],
        }
        ansible = AnsibleJobTemplate(name="Deploy")

        for client_mode in ("direct", "persistent"):
            with self.subTest(client=client_mode):
                client = _client(client_mode, payload)

                with self.assertRaisesRegex(ValueError, "matched multiple resources"):
                    client._find_resource(ansible, JobTemplateTransformMixin_v2, _context(client))

    def test_duplicate_labels_within_requested_organization_fail(self):
        payload = {
            "count": 2,
            "results": [
                {"id": 301, "name": "Deploy", "organization": 20},
                {"id": 302, "name": "Deploy", "organization": 20},
            ],
        }
        ansible = AnsibleLabel(name="Deploy", organization="20")

        for client_mode in ("direct", "persistent"):
            with self.subTest(client=client_mode):
                client = _client(client_mode, payload)

                with self.assertRaisesRegex(ValueError, "matched multiple resources"):
                    client._find_resource(ansible, LabelTransformMixin_v2, _context(client))


if __name__ == "__main__":
    unittest.main()
