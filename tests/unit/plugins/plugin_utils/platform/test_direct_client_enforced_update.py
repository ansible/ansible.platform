# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Verify DirectHTTPClient._update_resource enforced-update nulling matches PlatformService."""

from dataclasses import dataclass
from typing import ClassVar, Dict, Optional
from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import EndpointOperation, TransformContext


@dataclass
class _StubAPI:
    name: Optional[str] = None
    organization: Optional[str] = None
    credential: Optional[int] = None
    description: Optional[str] = None
    id: Optional[int] = None
    map_type: Optional[str] = None
    role: Optional[str] = None
    team: Optional[str] = None


class _StubMixin:
    _MAP_TYPE_EXCLUDED_FIELDS: ClassVar[Dict[str, tuple]] = {
        "is_superuser": ("role", "team", "organization"),
    }

    @classmethod
    def from_ansible_data(cls, ansible_instance, context):
        data = {}
        for field in ("name", "organization", "credential", "description", "id", "map_type", "role", "team"):
            val = getattr(ansible_instance, field, None)
            if val is not None:
                data[field] = val
        return _StubAPI(**data)

    @classmethod
    def get_endpoint_operations(cls):
        fields = ["name", "organization", "credential", "description", "map_type", "role", "team"]
        return {
            "update": EndpointOperation(
                path="/api/gateway/v1/resources/{id}/", method="PATCH", fields=fields, path_params=["id"], required_for="update", order=1
            ),
        }

    @classmethod
    def get_lookup_field(cls):
        return "name"

    @classmethod
    def get_fields_to_null_for_update(cls, api_data, context=None):
        map_type = getattr(api_data, "map_type", None)
        if not map_type:
            return frozenset()
        return frozenset(cls._MAP_TYPE_EXCLUDED_FIELDS.get(map_type, ()))

    @classmethod
    def from_api(cls, api_data, context):
        return _StubAPI(**{k: v for k, v in api_data.items() if hasattr(_StubAPI, k)})


def _make_client():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client._authenticated = True
    client.base_url = "https://gw.example.com"
    client.cache = {}
    client.api_versions = {"gateway": "1"}
    client.api_version = "1"
    client.session = MagicMock()
    client.session.headers = {}
    client._lock = MagicMock()
    client._http_request_count = 0
    client.lookup_resource_id = MagicMock()
    client.search_api = MagicMock()
    return client


def _context(enforced=False, explicit_null_fields=frozenset()):
    return TransformContext(
        manager=None,
        session=None,
        cache={},
        api_version="1",
        service="gateway",
        operation="update",
        include_nulls_for_update=enforced,
        explicit_null_fields=explicit_null_fields,
    )


class TestDirectClientEnforcedUpdate:
    def test_enforced_update_nulls_omitted_organization(self):
        """Enforced update clears organization when user did not specify it."""
        client = _make_client()
        current = {"id": 5, "name": "res", "organization": "Org1", "credential": 3, "description": "old"}
        client._find_resource = MagicMock(return_value=current)

        captured = {}

        def capture_execute(ops, api_data, ctx, **kwargs):
            captured["api_data"] = api_data
            captured["fields_to_null"] = kwargs.get("fields_to_null", set())
            return {"id": 5, "name": "res", "organization": None, "credential": None, "description": "new"}

        client._execute_operations = capture_execute

        ansible_data = _StubAPI(id=5, name="res", description="new")
        client._update_resource(
            ansible_data, _StubMixin, _context(enforced=True, explicit_null_fields=frozenset({"organization", "credential"}))
        )

        assert "organization" in captured["fields_to_null"]
        assert "credential" in captured["fields_to_null"]
        assert getattr(captured["api_data"], "organization") is None
        assert getattr(captured["api_data"], "credential") is None

    def test_non_enforced_update_preserves_omitted_organization(self):
        """Normal update does not clear organization when user did not specify it."""
        client = _make_client()
        current = {"id": 5, "name": "res", "organization": "Org1", "credential": 3, "description": "old"}
        client._find_resource = MagicMock(return_value=current)

        captured = {}

        def capture_execute(ops, api_data, ctx, **kwargs):
            captured["fields_to_null"] = kwargs.get("fields_to_null", set())
            return {"id": 5, "name": "res", "organization": "Org1", "credential": 3, "description": "new"}

        client._execute_operations = capture_execute

        ansible_data = _StubAPI(id=5, name="res", description="new")
        client._update_resource(ansible_data, _StubMixin, _context(enforced=False))

        assert "organization" not in captured["fields_to_null"]
        assert "credential" not in captured["fields_to_null"]

    def test_enforced_update_keeps_user_supplied_organization(self):
        """Enforced update preserves organization when user explicitly provided it."""
        client = _make_client()
        current = {"id": 5, "name": "res", "organization": "Org1", "credential": 3}
        client._find_resource = MagicMock(return_value=current)

        captured = {}

        def capture_execute(ops, api_data, ctx, **kwargs):
            captured["api_data"] = api_data
            captured["fields_to_null"] = kwargs.get("fields_to_null", set())
            return {"id": 5, "name": "res", "organization": "NewOrg"}

        client._execute_operations = capture_execute

        ansible_data = _StubAPI(id=5, name="res", organization="NewOrg")
        client._update_resource(ansible_data, _StubMixin, _context(enforced=True))

        assert "organization" not in captured["fields_to_null"]
        assert getattr(captured["api_data"], "organization") == "NewOrg"

    def test_map_type_change_nulls_user_unset_fields(self):
        """Changing map_type to is_superuser nulls role/team/organization the user did not set."""
        client = _make_client()
        current = {"id": 5, "name": "res", "map_type": "team", "role": "Admin", "team": "T1", "organization": "Org1"}
        client._find_resource = MagicMock(return_value=current)

        captured = {}

        def capture_execute(ops, api_data, ctx, **kwargs):
            captured["api_data"] = api_data
            captured["fields_to_null"] = kwargs.get("fields_to_null", set())
            return {"id": 5, "name": "res", "map_type": "is_superuser"}

        client._execute_operations = capture_execute

        ansible_data = _StubAPI(id=5, name="res", map_type="is_superuser")
        client._update_resource(ansible_data, _StubMixin, _context())

        assert "role" in captured["fields_to_null"]
        assert "team" in captured["fields_to_null"]
        assert "organization" in captured["fields_to_null"]

    def test_map_type_change_preserves_user_supplied_field(self):
        """A field the user explicitly set is not nulled even if get_fields_to_null_for_update lists it."""
        client = _make_client()
        current = {"id": 5, "name": "res", "map_type": "team", "role": "Admin", "team": "T1", "organization": "Org1"}
        client._find_resource = MagicMock(return_value=current)

        captured = {}

        def capture_execute(ops, api_data, ctx, **kwargs):
            captured["api_data"] = api_data
            captured["fields_to_null"] = kwargs.get("fields_to_null", set())
            return {"id": 5, "name": "res", "map_type": "is_superuser", "organization": "Org1"}

        client._execute_operations = capture_execute

        ansible_data = _StubAPI(id=5, name="res", map_type="is_superuser", organization="Org1")
        client._update_resource(ansible_data, _StubMixin, _context())

        assert "organization" not in captured["fields_to_null"]
        assert "role" in captured["fields_to_null"]
        assert "team" in captured["fields_to_null"]
