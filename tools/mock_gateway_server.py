"""
Local mock server for AAP Gateway API.

Purpose
-------
Provides a fully self-contained mock of the AAP Gateway REST API for Molecule
integration tests. No real AAP instance is required.

Supported endpoints (all under /api/gateway/v{1,2}/):
  ping, users, organizations, teams,
  applications, authenticators, authenticator_maps,
  ca_certificates, feature_flags, http_ports,
  role_definitions, role_team_assignments, role_user_assignments,
  routes, service_clusters, service_keys, service_nodes,
  service_types, services, tokens, ui_plugin_routes,
  settings (singleton), settings/all (flat dict read)

Controller settings are also served at /api/controller/vX/settings/all/.

Controller endpoints include job_templates CRUD, associations, survey_spec,
copy, and the related resources needed by the job_template Molecule scenario.
Controller organizations are served independently from Gateway organizations,
matching the service-scoped organization lookups used by Controller resources.
The workflow_node_wait scenario uses a pending-to-successful job fixture.

EDA endpoints (under /api/eda/v{1,2}/) include awx-tokens, organizations,
projects, rulebooks (with a seeded rulebooks/{id}/sources/ sub-resource),
decision-environments, eda-credentials, event-streams, and activations
(with enable/disable/restart/copy sub-actions) for the rulebook_activation
and rulebook_activation_copy Molecule scenarios.

Notes
-----
- Auth is intentionally permissive: any Authorization header is accepted.
- Data is stored in-memory and resets on restart.
"""

from __future__ import annotations

import argparse
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# API services this mock fronts. Each has its own /api/{service}/vN/ prefix and
# version-discovery root, mirroring the real Gateway's per-service routing.
SUPPORTED_SERVICES = ("gateway", "controller", "eda")
WORKFLOW_NODE_WAIT_WORKFLOW_ID = 8001
WORKFLOW_NODE_WAIT_NODE_ID = 8101
WORKFLOW_NODE_WAIT_JOB_ID = 8201
WORKFLOW_NODE_WAIT_NAME = "Molecule Wait Node"


# ---------------------------------------------------------------------------
# Generic in-memory CRUD store for a single resource type
# ---------------------------------------------------------------------------


class GenericResource:
    """Thread-safe CRUD store for any named resource."""

    def __init__(
        self,
        resource_name: str,
        required_fields: Optional[List[str]] = None,
        start_id: int = 2000,
        patch_fields: Optional[List[str]] = None,
        post_only_fields: Optional[Dict[str, Callable[[], Any]]] = None,
        sort_list_fields: Optional[List[str]] = None,
        service: str = "gateway",
    ):
        self.lock = threading.Lock()
        self.resource_name = resource_name
        self.service = service
        self.required_fields: List[str] = required_fields or []
        self.patch_fields: Optional[List[str]] = patch_fields  # None = allow all
        # post_only_fields: generated on POST, returned in create response, never stored.
        # Simulates API-generated secrets like client_secret that are only visible once.
        self.post_only_fields: Dict[str, Callable[[], Any]] = post_only_fields or {}
        # Fields that the real Gateway returns sorted alphabetically.
        # The mock sorts these on write so that Molecule idempotency tests see
        # the same ordering the real API would return, catching order-sensitivity
        # bugs in _should_update() before they reach a real AAP instance.
        self.sort_list_fields: List[str] = sort_list_fields or []
        self._next_id = start_id
        self._items: Dict[int, Dict[str, Any]] = {}
        self._associations: Dict[int, Dict[str, set]] = {}

    def _normalize_item(self, item: Dict[str, Any]) -> None:
        """Sort list fields in-place to match real Gateway alphabetical ordering."""
        for field_name in self.sort_list_fields:
            value = item.get(field_name)
            if isinstance(value, list):
                item[field_name] = sorted(str(x) for x in value)

    def create(self, version: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            for rf in self.required_fields:
                if not payload.get(rf):
                    raise ValueError(f"'{rf}' is required")
            item_id = self._next_id
            self._next_id += 1
            item: Dict[str, Any] = {
                "id": item_id,
                "created": _now_iso(),
                "modified": _now_iso(),
                "url": f"/api/{self.service}/v{version}/{self.resource_name}/{item_id}/",
            }
            item.update({k: v for k, v in payload.items() if v is not None})
            # Normalise: sort list fields so the mock mirrors real Gateway ordering.
            self._normalize_item(item)
            self._items[item_id] = item
            # post_only_fields are returned in the POST response but never stored.
            # On GET/PATCH the fields will be absent, matching real Gateway behaviour.
            response = dict(item)
            for field_name, generator in self.post_only_fields.items():
                response[field_name] = generator()
            return response

    def list_items(self, filters: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        with self.lock:
            items = list(self._items.values())
            if filters:
                # AAPModule.get_one() sends "or__id=X&or__name=Y" to find an item by
                # either its numeric id or its name in a single request (OR semantics).
                # Separate these out from regular AND-filters.
                or_id_val: Optional[str] = None
                or_name_val: Optional[str] = None
                regular: Dict[str, str] = {}
                in_filters: Dict[str, set] = {}
                for k, v in filters.items():
                    if k == "or__id":
                        or_id_val = v
                    elif k in ("or__name", "or__slug"):
                        or_name_val = v
                    elif k.endswith("__in"):
                        in_filters[k[:-4]] = set(v.split(","))
                    else:
                        regular[k] = v
                # Apply AND-filters first
                for k, v in regular.items():
                    items = [i for i in items if str(i.get(k, "")) == str(v)]
                for filter_field, values in in_filters.items():
                    items = [i for i in items if str(i.get(filter_field, "")) in values]
                # Apply OR-filter: match by numeric id OR by name
                if or_id_val is not None or or_name_val is not None:

                    def _or_match(item: Dict[str, Any]) -> bool:
                        if or_id_val is not None:
                            try:
                                if item.get("id") == int(or_id_val):
                                    return True
                            except (ValueError, TypeError):
                                pass
                        if or_name_val is not None:
                            if str(item.get("name", "")) == str(or_name_val):
                                return True
                        return False

                    items = [i for i in items if _or_match(i)]
            return {"count": len(items), "results": items}

    def get(self, item_id: int) -> Dict[str, Any]:
        with self.lock:
            if item_id not in self._items:
                raise KeyError("not found")
            return dict(self._items[item_id])

    def patch(self, item_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            if item_id not in self._items:
                raise KeyError("not found")
            item = dict(self._items[item_id])
            allowed = self.patch_fields
            for k, v in payload.items():
                if k in ("id", "created", "url"):
                    continue
                if allowed is None or k in allowed:
                    item[k] = v
            item["modified"] = _now_iso()
            # Normalise: sort list fields so the mock mirrors real Gateway ordering.
            self._normalize_item(item)
            self._items[item_id] = item
            return item

    def delete(self, item_id: int) -> None:
        with self.lock:
            if item_id not in self._items:
                raise KeyError("not found")
            del self._items[item_id]
            self._associations.pop(item_id, None)

    def list_associations(self, item_id: int, assoc_field: str, assoc_store: "GenericResource") -> Dict[str, Any]:
        with self.lock:
            if item_id not in self._items:
                raise KeyError("not found")
            ids = self._associations.get(item_id, {}).get(assoc_field, set())
        items = [assoc_store.get(aid) for aid in ids if aid in assoc_store._items]
        return {"count": len(items), "results": items}

    def handle_association(self, item_id: int, assoc_field: str, payload: Dict[str, Any]) -> None:
        with self.lock:
            if item_id not in self._items:
                raise KeyError("not found")
            assoc_id = payload.get("id")
            if assoc_id is None:
                raise ValueError("'id' is required")
            if item_id not in self._associations:
                self._associations[item_id] = {}
            if assoc_field not in self._associations[item_id]:
                self._associations[item_id][assoc_field] = set()
            if payload.get("disassociate"):
                self._associations[item_id][assoc_field].discard(assoc_id)
            else:
                self._associations[item_id][assoc_field].add(assoc_id)

    def seed(self, version: str, items: List[Dict[str, Any]]) -> None:
        """Pre-populate with seed data (used for orgs, feature_flags, etc.)."""
        for raw in items:
            item_id = raw.get("id", self._next_id)
            self._next_id = max(self._next_id, item_id + 1)
            item = {
                "id": item_id,
                "created": _now_iso(),
                "modified": _now_iso(),
                "url": f"/api/{self.service}/v{version}/{self.resource_name}/{item_id}/",
            }
            item.update(raw)
            self._items[item_id] = item


# ---------------------------------------------------------------------------
# Top-level Store — holds all resources
# ---------------------------------------------------------------------------


@dataclass
class Store:
    lock: threading.Lock = field(default_factory=threading.Lock)

    # Legacy explicit stores (kept for backward compatibility with existing scenarios)
    next_user_id: int = 1000
    next_org_id: int = 1000
    next_team_id: int = 1000
    users: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    orgs_by_id: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    orgs_by_name: Dict[str, int] = field(default_factory=dict)
    teams_by_id: Dict[int, Dict[str, Any]] = field(default_factory=dict)

    # Settings singleton: flat key→value dict
    _settings: Dict[str, Any] = field(default_factory=dict)
    _settings_lock: threading.Lock = field(default_factory=threading.Lock)
    _controller_settings: Dict[str, Any] = field(default_factory=dict)
    _controller_settings_lock: threading.Lock = field(default_factory=threading.Lock)

    # Generic resource stores, keyed by (service, endpoint_name) so the same
    # resource name can exist under different API services (e.g. a future
    # Controller "credentials" alongside Gateway's own resources) without colliding.
    _resources: Dict[tuple, GenericResource] = field(default_factory=dict)
    _jt_associations: Dict[int, Dict[str, set]] = field(default_factory=dict)
    _jt_surveys: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    _jt_lock: threading.Lock = field(default_factory=threading.Lock)
    _workflow_wait_job_polls: int = 0
    _workflow_wait_job_lock: threading.Lock = field(default_factory=threading.Lock)

    def workflow_node_wait_nodes(self, workflow_id: int, name: Optional[str]) -> Dict[str, Any]:
        """Return a workflow node fixture with a separate related job ID."""
        if workflow_id != WORKFLOW_NODE_WAIT_WORKFLOW_ID or name != WORKFLOW_NODE_WAIT_NAME:
            return {"count": 0, "results": []}

        # Reset the stateful job fixture each time a wait action starts.
        with self._workflow_wait_job_lock:
            self._workflow_wait_job_polls = 0

        return {
            "count": 1,
            "results": [
                {
                    "id": WORKFLOW_NODE_WAIT_NODE_ID,
                    "related": {"job": f"/api/controller/v2/jobs/{WORKFLOW_NODE_WAIT_JOB_ID}/"},
                    "summary_fields": {"job": {"id": WORKFLOW_NODE_WAIT_JOB_ID, "status": "pending"}},
                }
            ],
        }

    def workflow_node_wait_job(self, job_id: int) -> Dict[str, Any]:
        """Return a job that transitions from running to successful on its second poll."""
        if job_id != WORKFLOW_NODE_WAIT_JOB_ID:
            raise KeyError("not found")

        with self._workflow_wait_job_lock:
            self._workflow_wait_job_polls += 1
            poll_count = self._workflow_wait_job_polls
            status = "running" if poll_count == 1 else "successful"

        return {
            "id": WORKFLOW_NODE_WAIT_JOB_ID,
            "status": status,
            "elapsed": float(poll_count),
            "failed": False,
        }

    def _init_resources(self) -> None:
        """Create all generic resource stores with appropriate config."""
        # Applications: client_secret returned on POST only, never on GET/PATCH.
        self._resources[("gateway", "applications")] = GenericResource(
            resource_name="applications",
            required_fields=["name", "organization"],
            start_id=3000,
            post_only_fields={
                "client_id": lambda: secrets.token_hex(16),
                "client_secret": lambda: secrets.token_hex(32),
            },
        )
        self._resources[("gateway", "tokens")] = GenericResource(
            resource_name="tokens",
            required_fields=[],
            start_id=4500,
            post_only_fields={"token": lambda: secrets.token_hex(16)},
        )
        defs: List[tuple] = [
            # (endpoint_name, required_fields, start_id)
            ("authenticators", ["name"], 3100),
            ("authenticator_maps", ["name", "authenticator"], 3200),
            ("ca_certificates", ["name"], 3300),
            ("feature_flags", ["name"], 3400),
            ("http_ports", ["name"], 3500),
            ("role_definitions", ["name"], 3600),
            ("role_team_assignments", [], 3700),
            ("role_user_assignments", [], 3800),
            ("routes", ["name"], 3900),
            ("service_clusters", ["name"], 4000),
            ("service_keys", ["name"], 4100),
            ("service_nodes", ["name"], 4200),
            ("service_types", ["name"], 4300),
            ("services", ["name"], 4400),
            ("ui_plugin_routes", ["name"], 4600),
        ]
        for endpoint, required, start_id in defs:
            self._resources[("gateway", endpoint)] = GenericResource(
                resource_name=endpoint,
                required_fields=required,
                start_id=start_id,
            )

        # Resource-specific normalisation: sort list fields the real Gateway returns
        # alphabetically so Molecule tests catch order-sensitivity regressions.
        self._resources[("gateway", "role_definitions")].sort_list_fields = ["permissions"]

        controller_resources = (
            ("organizations", ["name"], 1000),
            ("job_templates", ["name"], 5000),
            ("inventories", ["name"], 5100),
            ("projects", ["name"], 5200),
            ("execution_environments", ["name", "image"], 5300),
            ("credentials", ["name"], 5400),
            ("labels", ["name", "organization"], 5500),
            ("instance_groups", ["name"], 5600),
            ("notification_templates", ["name"], 5700),
            ("inventory_sources", ["name", "source", "inventory"], 5800),
            ("instances", ["hostname"], 5900),
            ("hosts", ["name", "inventory"], 6000),
            ("groups", ["name", "inventory"], 6100),
            ("credential_types", ["name", "kind"], 6200),
            ("credential_input_sources", ["input_field_name", "target_credential"], 6300),
            ("schedules", ["name"], 6400),
            ("workflow_job_templates", ["name"], 6500),
            ("workflow_job_template_nodes", ["identifier", "workflow_job_template"], 6600),
            ("jobs", [], 6700),
            ("project_updates", [], 6800),
            ("inventory_updates", [], 6900),
            ("workflow_jobs", [], 7000),
        )
        for endpoint, required, start_id in controller_resources:
            self._resources[("controller", endpoint)] = GenericResource(
                resource_name=endpoint,
                required_fields=required,
                start_id=start_id,
                service="controller",
            )
        # Additional controller resources
        controller_defs: List[tuple] = [
            ("workflow_job_templates", ["name"], 6000),
            ("inventories", ["name"], 5000),
        ]
        for endpoint, required, start_id in controller_defs:
            self._resources[("controller", endpoint)] = GenericResource(
                resource_name=endpoint,
                required_fields=required,
                start_id=start_id,
                service="controller",
            )

        # EDA resources
        eda_defs: List[tuple] = [
            ("organizations", ["name"], 1000),
            ("credential-types", ["name"], 1100),
            ("eda-credentials", ["name", "credential_type_id", "organization_id"], 1200),
            ("awx-tokens", ["name", "token"], 6000),
            ("credential-input-sources", ["input_field_name", "target_credential", "source_credential"], 6200),
            ("projects", ["name"], 7200),
            ("rulebooks", ["name", "project_id"], 7300),
            ("decision-environments", ["name"], 7400),
            ("event-streams", ["name"], 7600),
            ("activations", ["name"], 7700),
        ]
        for endpoint, required, start_id in eda_defs:
            self._resources[("eda", endpoint)] = GenericResource(
                resource_name=endpoint,
                required_fields=required,
                start_id=start_id,
                patch_fields=["description", "metadata"] if endpoint == "credential-input-sources" else None,
                service="eda",
            )

    def resource(self, service: str, name: str) -> Optional[GenericResource]:
        return self._resources.get((service, name))

    def list_controller_job_templates(self, filters: Dict[str, str]) -> Dict[str, Any]:
        """Filter job templates by their project's organization."""
        self.seed_defaults()
        job_templates = self.resource("controller", "job_templates")
        if job_templates is None:
            return {"count": 0, "results": []}

        organization_id = filters.get("organization")
        other_filters = {key: value for key, value in filters.items() if key != "organization"}
        result = job_templates.list_items(other_filters or None)
        if organization_id is None:
            return result

        project_store = self.resource("controller", "projects")
        matches = []
        for job_template in result["results"]:
            actual_organization = job_template.get("organization")
            project_id = job_template.get("project")
            if project_id is not None and project_store is not None:
                try:
                    # Controller's organization is read-only and derived from
                    # the project whenever one is assigned.
                    actual_organization = project_store.get(int(project_id)).get("organization")
                except (KeyError, TypeError, ValueError):
                    pass
            if str(actual_organization) == str(organization_id):
                matches.append(job_template)

        return {"count": len(matches), "results": matches}

    def seed_defaults(self) -> None:
        with self.lock:
            if not self.orgs_by_id:
                default_orgs = [
                    {"id": 1, "name": "Default"},
                    {"id": 2, "name": "Engineering"},
                    {"id": 3, "name": "DevOps"},
                ]
                for org in default_orgs:
                    self.orgs_by_id[org["id"]] = org
                    self.orgs_by_name[org["name"]] = org["id"]

        # Controller and EDA use service-local organization endpoints and IDs.
        controller_orgs = self._resources.get(("controller", "organizations"))
        if controller_orgs and not controller_orgs._items:
            controller_orgs.seed("1", [{"id": 1, "name": "Default"}, {"id": 2, "name": "Engineering"}])

        eda_orgs = self._resources.get(("eda", "organizations"))
        if eda_orgs and not eda_orgs._items:
            eda_orgs.seed("1", [{"id": 1, "name": "Default"}, {"id": 2, "name": "Engineering"}])
        eda_credential_types = self._resources.get(("eda", "credential-types"))
        if eda_credential_types and not eda_credential_types._items:
            eda_credential_types.seed("1", [{"id": 1, "name": "Source Control"}])

        # Seed Gateway settings
        with self._settings_lock:
            if not self._settings:
                self._settings = {
                    "RUNTIME_FEATURE_FLAGS": "True",
                    "SESSION_COOKIE_AGE": 1800,
                    "MAX_PAGE_SIZE": 200,
                    "REMOTE_HOST_HEADERS": [],
                }

        # Seed Controller settings separately from Gateway settings.  Both APIs
        # expose a settings/all singleton, but they are different services.
        with self._controller_settings_lock:
            if not self._controller_settings:
                self._controller_settings = {
                    "AWX_REQUEST_PROFILE": False,
                    "DEFAULT_JOB_TIMEOUT": 0,
                    "SESSION_COOKIE_AGE": 1800,
                    "REMOTE_HOST_HEADERS": ["REMOTE_ADDR", "REMOTE_HOST"],
                }

        # Seed hosts for Controller group association tests
        host_store = self._resources.get(("controller", "hosts"))
        if host_store and not host_store._items:
            host_store.seed(
                "2",
                [
                    {"id": 6001, "name": "web1.example.com", "inventory": 1},
                    {"id": 6002, "name": "web2.example.com", "inventory": 1},
                    {"id": 6003, "name": "db1.example.com", "inventory": 1},
                ],
            )

        # Seed completed jobs for job_wait mock tests
        _job_seed = {"status": "successful", "elapsed": 1.25, "started": "2026-01-01T00:00:00Z", "finished": "2026-01-01T00:00:01Z"}
        for ep, seed_id in (("jobs", 5801), ("project_updates", 5901), ("inventory_updates", 6001), ("workflow_jobs", 6101)):
            store = self._resources.get(("controller", ep))
            if store and seed_id not in store._items:
                store.seed("2", [{"id": seed_id, **_job_seed}])
        # Seed a failed and a running job for job_wait tests
        fail_store = self._resources.get(("controller", "jobs"))
        if fail_store and 5802 not in fail_store._items:
            fail_store.seed(
                "2",
                [
                    {"id": 5802, "status": "failed", "elapsed": 0.5, "started": "2026-01-01T00:00:00Z", "finished": "2026-01-01T00:00:00Z"},
                    {"id": 5803, "status": "running", "elapsed": 0.0, "started": "2026-01-01T00:00:00Z", "finished": None},
                ],
            )

        # Seed instances for Controller association tests
        inst_store = self._resources.get(("controller", "instances"))
        if inst_store and not inst_store._items:
            inst_store.seed(
                "2",
                [
                    {"id": 5901, "hostname": "node1.example.com", "node_type": "execution"},
                    {"id": 5902, "hostname": "node2.example.com", "node_type": "execution"},
                ],
            )

        # Seed feature flags with runtime-toggleable flags
        ff_store = self._resources.get(("gateway", "feature_flags"))
        if ff_store and not ff_store._items:
            flags = [
                {
                    "id": 3401,
                    "name": "FEATURE_EXAMPLE_ENABLED",
                    "value": "False",
                    "toggle_type": "run-time",
                    "condition": "boolean",
                    "description": "Example runtime feature flag",
                    "required": False,
                    "support_level": "DEVELOPER_PREVIEW",
                    "visibility": True,
                    "labels": [],
                },
                {
                    "id": 3402,
                    "name": "FEATURE_EXPERIMENTAL_UI",
                    "value": "False",
                    "toggle_type": "run-time",
                    "condition": "boolean",
                    "description": "Experimental UI features",
                    "required": False,
                    "support_level": "DEVELOPER_PREVIEW",
                    "visibility": True,
                    "labels": [],
                },
            ]
            ff_store.seed("1", flags)

        controller_fixtures = {
            "inventories": [{"id": 5101, "name": "Mock Inventory", "organization": 1}],
            "projects": [{"id": 5201, "name": "Mock Project", "organization": 1}],
            "execution_environments": [{"id": 5301, "name": "Mock EE", "organization": 1}],
            "credentials": [{"id": 5401, "name": "Mock Credential"}, {"id": 5402, "name": "Mock Vault Credential"}],
            "labels": [{"id": 5501, "name": "Mock Label 1"}, {"id": 5502, "name": "Mock Label 2"}, {"id": 5503, "name": "Mock Label 3"}],
            "instance_groups": [{"id": 5601, "name": "Mock Instance Group"}],
            "notification_templates": [{"id": 5701, "name": "Mock Notification"}],
        }
        for endpoint, items in controller_fixtures.items():
            resource = self.resource("controller", endpoint)
            if resource and not resource._items:
                resource.seed("2", items)

        # Seed EDA fixtures used by event stream, decision environment, and
        # rulebook activation mock scenarios. The rulebook's "sources" list is
        # served directly by MockGatewayHandler, so it doesn't need its own store.
        eda_fixtures = {
            "projects": [{"id": 9101, "name": "Molecule Mock EDA Project", "organization_id": 1}],
            "rulebooks": [
                {
                    "id": 9201,
                    "name": "hello_controller.yml",
                    "project_id": 9101,
                    "sources": [{"name": "range", "rulebook_hash": "mock-rulebook-hash-range"}],
                }
            ],
            "decision-environments": [{"id": 9301, "name": "Molecule Mock Decision Environment", "organization_id": 1}],
            "eda-credentials": [
                {"id": 9101, "name": "Molecule Mock Event Stream Credential", "organization_id": 1},
                {"id": 9102, "name": "Molecule Mock Decision Environment Credential", "organization_id": 1},
                {"id": 9401, "name": "Molecule Mock EDA Credential", "credential_type_id": 1, "organization_id": 1},
            ],
            "event-streams": [{"id": 9501, "name": "Molecule Mock Event Stream"}],
        }
        for endpoint, items in eda_fixtures.items():
            resource = self.resource("eda", endpoint)
            if resource and not resource._items:
                resource.seed("1", items)

    def job_template_associations(self, template_id: int, field_name: str, page: int = 1) -> Dict[str, Any]:
        """Return a DRF-style paginated association list."""
        lookup_name = "notification_templates" if field_name.startswith("notification_templates_") else field_name
        resource = self.resource("controller", lookup_name)
        if resource is None:
            raise KeyError("unknown association")
        with self._jt_lock:
            ids = sorted(self._jt_associations.get(template_id, {}).get(field_name, set()))
        page_size = 2
        results = [resource.get(item_id) for item_id in ids[(page - 1) * page_size : page * page_size]]
        next_page = f"/api/controller/v2/job_templates/{template_id}/{field_name}/?page={page + 1}" if page * page_size < len(ids) else None
        return {"count": len(ids), "next": next_page, "results": results}

    def set_job_template_association(self, template_id: int, field_name: str, item_id: int, associate: bool) -> None:
        lookup_name = "notification_templates" if field_name.startswith("notification_templates_") else field_name
        resource = self.resource("controller", lookup_name)
        if resource is None:
            raise KeyError("unknown association")
        resource.get(item_id)
        with self._jt_lock:
            ids = self._jt_associations.setdefault(template_id, {}).setdefault(field_name, set())
            (ids.add if associate else ids.discard)(item_id)

    def copy_job_template(self, version: str, template_id: int, name: str, resource_name: str = "job_templates") -> Dict[str, Any]:
        resource = self.resource("controller", resource_name)
        source = resource.get(template_id)
        if any(item["name"] == name for item in resource.list_items()["results"]):
            raise ValueError(f"Resource '{name}' already exists")
        payload = {key: value for key, value in source.items() if key not in ("id", "created", "modified", "url")}
        payload["name"] = name
        copied = resource.create(version, payload)
        with self._jt_lock:
            self._jt_associations[copied["id"]] = {field_name: set(ids) for field_name, ids in self._jt_associations.get(template_id, {}).items()}
            if template_id in self._jt_surveys:
                self._jt_surveys[copied["id"]] = dict(self._jt_surveys[template_id])
        return copied

    # ------------------------------------------------------------------ Users
    def create_user(self, version: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            user_id = self.next_user_id
            self.next_user_id += 1
            username = payload.get("username")
            if not username:
                raise ValueError("username is required")
            user = {
                "id": user_id,
                "username": username,
                "email": payload.get("email"),
                "first_name": payload.get("first_name", ""),
                "last_name": payload.get("last_name", ""),
                "is_superuser": payload.get("is_superuser", False),
                "is_platform_auditor": payload.get("is_platform_auditor", False),
                "created": _now_iso(),
                "modified": _now_iso(),
                "url": f"/api/gateway/v{version}/users/{user_id}/",
                "password": "$encrypted$" if payload.get("password") else None,
            }
            self.users[user_id] = user
            return user

    def list_users(self, username: Optional[str] = None) -> Dict[str, Any]:
        with self.lock:
            items = list(self.users.values())
            if username:
                items = [u for u in items if u.get("username") == username]
            return {"count": len(items), "results": items}

    def get_user(self, user_id: int) -> Dict[str, Any]:
        with self.lock:
            if user_id not in self.users:
                raise KeyError("not found")
            return self.users[user_id]

    def patch_user(self, user_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            if user_id not in self.users:
                raise KeyError("not found")
            user = dict(self.users[user_id])
            for k, v in payload.items():
                if k in {"username", "email", "first_name", "last_name", "password", "is_superuser", "is_platform_auditor"}:
                    user[k] = "$encrypted$" if k == "password" and v else v
            user["modified"] = _now_iso()
            self.users[user_id] = user
            return user

    def delete_user(self, user_id: int) -> None:
        with self.lock:
            if user_id not in self.users:
                raise KeyError("not found")
            del self.users[user_id]

    # ---------------------------------------------------------- Organizations
    def find_orgs_by_name(self, name: str) -> Dict[str, Any]:
        self.seed_defaults()
        with self.lock:
            org_id = self.orgs_by_name.get(name)
            if not org_id:
                return {"count": 0, "results": []}
            return {"count": 1, "results": [self.orgs_by_id[org_id]]}

    def list_orgs(self, name: Optional[str] = None) -> Dict[str, Any]:
        self.seed_defaults()
        with self.lock:
            if name:
                org_id = self.orgs_by_name.get(name)
                if not org_id:
                    return {"count": 0, "results": []}
                return {"count": 1, "results": [self.orgs_by_id[org_id]]}
            return {"count": len(self.orgs_by_id), "results": list(self.orgs_by_id.values())}

    def get_org(self, org_id: int) -> Dict[str, Any]:
        self.seed_defaults()
        with self.lock:
            if org_id not in self.orgs_by_id:
                raise KeyError("not found")
            return self.orgs_by_id[org_id]

    def create_org(self, version: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.seed_defaults()
        with self.lock:
            org_name = payload.get("name")
            if not org_name:
                raise ValueError("name is required")
            if org_name in self.orgs_by_name:
                raise ValueError(f"Organization with name '{org_name}' already exists")
            org_id = self.next_org_id
            self.next_org_id += 1
            org = {
                "id": org_id,
                "name": org_name,
                "description": payload.get("description") or "",
                "created": _now_iso(),
                "modified": _now_iso(),
                "url": f"/api/gateway/v{version}/organizations/{org_id}/",
            }
            self.orgs_by_id[org_id] = org
            self.orgs_by_name[org_name] = org_id
            return org

    def patch_org(self, org_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.seed_defaults()
        with self.lock:
            if org_id not in self.orgs_by_id:
                raise KeyError("not found")
            org = dict(self.orgs_by_id[org_id])
            old_name = org["name"]
            for k in ("name", "description"):
                if k in payload:
                    org[k] = payload[k] if payload[k] is not None else ""
            if org["name"] != old_name:
                del self.orgs_by_name[old_name]
                self.orgs_by_name[org["name"]] = org_id
            org["modified"] = _now_iso()
            self.orgs_by_id[org_id] = org
            return org

    def delete_org(self, org_id: int) -> None:
        self.seed_defaults()
        with self.lock:
            if org_id not in self.orgs_by_id:
                raise KeyError("not found")
            org = self.orgs_by_id[org_id]
            name = org.get("name")
            if name:
                self.orgs_by_name.pop(name, None)
            del self.orgs_by_id[org_id]

    # --------------------------------------------------------------- Teams
    def create_team(self, version: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.seed_defaults()
        with self.lock:
            team_name = payload.get("name")
            org_id = payload.get("organization")
            if not team_name:
                raise ValueError("name is required")
            if org_id is None:
                raise ValueError("organization is required")
            if org_id not in self.orgs_by_id:
                raise ValueError("organization does not exist")
            team_id = self.next_team_id
            self.next_team_id += 1
            team = {
                "id": team_id,
                "name": team_name,
                "description": payload.get("description") or "",
                "organization": org_id,
                "created": _now_iso(),
                "modified": _now_iso(),
                "url": f"/api/gateway/v{version}/teams/{team_id}/",
            }
            self.teams_by_id[team_id] = team
            return team

    def list_teams(self, name: Optional[str] = None, organization: Optional[int] = None) -> Dict[str, Any]:
        with self.lock:
            items = list(self.teams_by_id.values())
            if name is not None:
                items = [t for t in items if t.get("name") == name]
            if organization is not None:
                items = [t for t in items if t.get("organization") == organization]
            return {"count": len(items), "results": items}

    def get_team(self, team_id: int) -> Dict[str, Any]:
        with self.lock:
            if team_id not in self.teams_by_id:
                raise KeyError("not found")
            return self.teams_by_id[team_id]

    def patch_team(self, team_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            if team_id not in self.teams_by_id:
                raise KeyError("not found")
            team = dict(self.teams_by_id[team_id])
            for k in ("name", "description", "organization"):
                if k in payload and payload[k] is not None:
                    team[k] = payload[k]
            team["modified"] = _now_iso()
            self.teams_by_id[team_id] = team
            return team

    def delete_team(self, team_id: int) -> None:
        with self.lock:
            if team_id not in self.teams_by_id:
                raise KeyError("not found")
            del self.teams_by_id[team_id]

    # --------------------------------------------------------------- Settings
    def get_settings_all(self) -> Dict[str, Any]:
        self.seed_defaults()
        with self._settings_lock:
            return dict(self._settings)

    def patch_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.seed_defaults()
        with self._settings_lock:
            self._settings.update(payload)
            return dict(self._settings)

    def get_settings_list(self) -> Dict[str, Any]:
        """Return settings in list form (used by feature_flag runtime check)."""
        self.seed_defaults()
        with self._settings_lock:
            results = [{"key": k, "value": v} for k, v in self._settings.items()]
            return {"count": len(results), "results": results}

    def get_controller_settings_all(self) -> Dict[str, Any]:
        """Return the Controller settings singleton as a flat dictionary."""
        self.seed_defaults()
        with self._controller_settings_lock:
            return dict(self._controller_settings)

    def patch_controller_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Apply a partial update to the Controller settings singleton."""
        self.seed_defaults()
        with self._controller_settings_lock:
            self._controller_settings.update(payload)
            return dict(self._controller_settings)


# ---------------------------------------------------------------------------
# HTTP Request Handler
# ---------------------------------------------------------------------------


class MockGatewayHandler(BaseHTTPRequestHandler):
    server_version = "MockGateway/0.1"

    store: Store
    reported_api_version: str

    def log_message(self, fmt: str, *args) -> None:
        return  # suppress per-request noise

    def _send_json(self, code: int, payload: Any, headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_empty(self, code: int) -> None:
        self.send_response(code)
        self.end_headers()

    def _require_auth(self) -> bool:
        return bool(self.headers.get("Authorization"))

    def _parse_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    # ------------------------------------------------------------------
    # Generic CRUD helper
    # ------------------------------------------------------------------

    def _handle_generic_resource(self, service: str, resource_name: str, parts: list, version: str, qs: Dict[str, list]) -> bool:
        """
        Handle CRUD for any generic resource.
        Returns True if the request was handled, False otherwise.
        """
        self.store.seed_defaults()
        store = self.store.resource(service, resource_name)
        if store is None:
            return False

        # List / Create:  /api/gateway/vX/{resource}/
        if len(parts) == 4:
            if self.command == "GET":
                filters = {k: v[0] for k, v in qs.items() if v}
                # The EDA API exposes the foreign key filter as `organization`,
                # while the credential write payload stores `organization_id`.
                if service == "eda" and resource_name == "eda-credentials" and "organization" in filters:
                    filters["organization_id"] = filters.pop("organization")
                if service == "controller" and resource_name == "job_templates" and "organization" in filters:
                    result = self.store.list_controller_job_templates(filters)
                else:
                    result = store.list_items(filters or None)
                self._send_json(200, result)
                return True
            if self.command == "POST":
                try:
                    payload = self._parse_json_body()
                    created = store.create(version, payload)
                    self._send_json(201, created)
                except ValueError as e:
                    self._send_json(400, {"detail": str(e)})
                return True

        # Association sub-endpoint:  /api/{service}/vX/{resource}/{id}/{assoc_field}/
        if len(parts) == 6:
            try:
                item_id = int(parts[4])
            except ValueError:
                self._send_json(404, {"detail": "Not Found"})
                return True
            assoc_field = parts[5]
            assoc_endpoint = (
                assoc_field.replace("notification_templates_started", "notification_templates")
                .replace("notification_templates_success", "notification_templates")
                .replace("notification_templates_error", "notification_templates")
            )
            assoc_store = self.store.resource(service, assoc_endpoint) or self.store.resource(service, resource_name)
            if assoc_store is None:
                self._send_json(404, {"detail": f"Unknown association endpoint: {assoc_field}"})
                return True
            if self.command == "GET":
                try:
                    self._send_json(200, store.list_associations(item_id, assoc_field, assoc_store))
                except KeyError:
                    self._send_json(404, {"detail": "Not Found"})
                return True
            if self.command == "POST":
                try:
                    payload = self._parse_json_body()
                    store.handle_association(item_id, assoc_field, payload)
                    self._send_empty(204)
                except KeyError:
                    self._send_json(404, {"detail": "Not Found"})
                except ValueError as e:
                    self._send_json(400, {"detail": str(e)})
                return True

        # Get / Patch / Delete:  /api/gateway/vX/{resource}/{id}/
        if len(parts) == 5:
            try:
                item_id = int(parts[4])
            except ValueError:
                self._send_json(404, {"detail": "Not Found"})
                return True
            if self.command == "GET":
                try:
                    self._send_json(200, store.get(item_id))
                except KeyError:
                    self._send_json(404, {"detail": "Not Found"})
                return True
            if self.command == "PATCH":
                try:
                    payload = self._parse_json_body()
                    self._send_json(200, store.patch(item_id, payload))
                except KeyError:
                    self._send_json(404, {"detail": "Not Found"})
                return True
            if self.command == "DELETE":
                try:
                    store.delete(item_id)
                    self._send_empty(204)
                except KeyError:
                    self._send_json(404, {"detail": "Not Found"})
                return True

        return False

    # ------------------------------------------------------------------
    # Main router
    # ------------------------------------------------------------------

    def _route(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query or "")

        # Health check (no auth)
        if path in ("/health", "/health/") and self.command == "GET":
            self._send_json(200, {"status": "ok"})
            return

        # API version discovery (no auth) — AAPModule.authenticate() probes this first
        # without an Authorization header to discover API versions before adding credentials.
        if self.command == "GET":
            _vparts = [p for p in path.split("/") if p]
            _is_service_root = len(_vparts) == 2 and _vparts[0] == "api" and _vparts[1] in SUPPORTED_SERVICES
            _is_versioned_root = len(_vparts) == 3 and _vparts[0] == "api" and _vparts[1] in SUPPORTED_SERVICES and _vparts[2].startswith("v")
            if _is_service_root or _is_versioned_root:
                _service = _vparts[1]
                v = self.reported_api_version
                self._send_json(
                    200,
                    {
                        "current_version": f"/api/{_service}/v{v}/",
                        "available_versions": {"v1": f"/api/{_service}/v1/", "v2": f"/api/{_service}/v2/"},
                    },
                )
                return

        if not self._require_auth():
            self._send_json(401, {"detail": "Missing Authorization header"})
            return

        parts = [p for p in path.split("/") if p]

        if len(parts) < 3 or parts[0] != "api" or parts[1] not in SUPPORTED_SERVICES:
            self._send_json(404, {"detail": "Not Found"})
            return

        service = parts[1]
        version_part = parts[2]
        if not version_part.startswith("v"):
            self._send_json(404, {"detail": "Not Found"})
            return
        version = version_part[1:]

        # /api/{service}/vX/ping/
        if len(parts) == 4 and parts[3] == "ping" and self.command == "GET":
            headers = {"X-API-Version": self.reported_api_version}
            self._send_json(200, {"version": self.reported_api_version}, headers=headers)
            return

        resource = parts[3] if len(parts) >= 4 else None

        # ---- Workflow node wait fixtures ----
        if service == "controller" and resource == "workflow_jobs" and len(parts) == 6 and parts[5] == "workflow_nodes" and self.command == "GET":
            try:
                workflow_id = int(parts[4])
            except ValueError:
                self._send_json(404, {"detail": "Not Found"})
                return
            name = (qs.get("job__name") or [None])[0]
            self._send_json(200, self.store.workflow_node_wait_nodes(workflow_id, name))
            return

        if service == "controller" and resource == "jobs" and len(parts) == 5 and self.command == "GET":
            try:
                job = self.store.workflow_node_wait_job(int(parts[4]))
                self._send_json(200, job)
                return
            except (KeyError, ValueError):
                pass  # fall through to generic resource handler

        if service == "controller" and resource in ("job_templates", "workflow_job_templates") and len(parts) >= 5:
            try:
                template_id = int(parts[4])
                self.store.resource("controller", resource).get(template_id)
            except (ValueError, KeyError):
                self._send_json(404, {"detail": "Not Found"})
                return

            if len(parts) == 5 and self.command == "DELETE":
                self.store.resource("controller", resource).delete(template_id)
                with self.store._jt_lock:
                    self.store._jt_associations.pop(template_id, None)
                    self.store._jt_surveys.pop(template_id, None)
                self._send_empty(204)
                return

            if len(parts) == 6:
                subresource = parts[5]
                if resource == "workflow_job_templates" and subresource == "workflow_nodes" and self.command == "GET":
                    nodes = self.store.resource("controller", "workflow_job_template_nodes")
                    self._send_json(200, nodes.list_items({"workflow_job_template": str(template_id)}))
                    return
                association_names = {
                    "credentials",
                    "labels",
                    "instance_groups",
                    "notification_templates_started",
                    "notification_templates_success",
                    "notification_templates_error",
                    "notification_templates_approvals",
                }
                if subresource in association_names:
                    if self.command == "GET":
                        page = int((qs.get("page") or ["1"])[0])
                        self._send_json(200, self.store.job_template_associations(template_id, subresource, page))
                        return
                    if self.command == "POST":
                        try:
                            payload = self._parse_json_body()
                            self.store.set_job_template_association(template_id, subresource, int(payload["id"]), not bool(payload.get("disassociate", False)))
                            self._send_empty(204)
                        except (KeyError, ValueError, TypeError):
                            self._send_json(400, {"detail": "Invalid association"})
                        return
                if subresource == "survey_spec":
                    if self.command == "GET":
                        with self.store._jt_lock:
                            survey = dict(self.store._jt_surveys.get(template_id, {"name": "", "description": "", "spec": []}))
                        self._send_json(200, survey)
                        return
                    if self.command == "POST":
                        survey = self._parse_json_body()
                        with self.store._jt_lock:
                            self.store._jt_surveys[template_id] = survey
                        self._send_json(200, survey)
                        return
                    if self.command == "DELETE":
                        with self.store._jt_lock:
                            existed = self.store._jt_surveys.pop(template_id, None) is not None
                        self._send_empty(204 if existed else 404)
                        return
                if subresource == "copy" and self.command == "POST":
                    try:
                        copied = self.store.copy_job_template(version, template_id, self._parse_json_body()["name"], resource_name=resource)
                        self._send_json(201, copied)
                    except (KeyError, ValueError) as error:
                        self._send_json(400, {"detail": str(error)})
                    return

        # ---- Controller settings (singleton, no id-based CRUD) ----
        if service == "controller" and resource == "settings":
            # /api/controller/vX/settings/all/ — GET or partial update of flat dict
            if len(parts) == 5 and parts[4] == "all":
                if self.command == "GET":
                    self._send_json(200, self.store.get_controller_settings_all())
                    return
                if self.command in ("PUT", "PATCH"):
                    payload = self._parse_json_body()
                    self._send_json(200, self.store.patch_controller_settings(payload))
                    return
            self._send_json(404, {"detail": "Not Found"})
            return

        # ---- Settings (special: singleton, no id-based CRUD; Gateway-only) ----
        if service == "gateway" and resource == "settings":
            # /api/gateway/vX/settings/all/  — GET (flat dict) or PUT (full replace)
            if len(parts) == 5 and parts[4] == "all":
                if self.command == "GET":
                    self._send_json(200, self.store.get_settings_all())
                    return
                if self.command in ("PUT", "PATCH"):
                    # settings module uses PUT settings/all to update
                    payload = self._parse_json_body()
                    self._send_json(200, self.store.patch_settings(payload))
                    return
            # /api/gateway/vX/settings/
            if len(parts) == 4:
                if self.command == "GET":
                    self._send_json(200, self.store.get_settings_list())
                    return
                if self.command == "PATCH":
                    payload = self._parse_json_body()
                    self._send_json(200, self.store.patch_settings(payload))
                    return
            self._send_json(404, {"detail": "Not Found"})
            return

        # ---- Users (Gateway-only) ----
        if service == "gateway" and resource == "users":
            if len(parts) == 4:
                if self.command == "GET":
                    username = (qs.get("username") or [None])[0]
                    self._send_json(200, self.store.list_users(username=username))
                    return
                if self.command == "POST":
                    try:
                        payload = self._parse_json_body()
                        created = self.store.create_user(version=version, payload=payload)
                        self._send_json(201, created)
                    except ValueError as e:
                        self._send_json(400, {"detail": str(e)})
                    return
            if len(parts) == 5:
                try:
                    user_id = int(parts[4])
                except ValueError:
                    self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "GET":
                    try:
                        self._send_json(200, self.store.get_user(user_id))
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "PATCH":
                    try:
                        payload = self._parse_json_body()
                        self._send_json(200, self.store.patch_user(user_id, payload))
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "DELETE":
                    try:
                        self.store.delete_user(user_id)
                        self._send_empty(204)
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return

        # ---- Organizations (Gateway-only) ----
        if service == "gateway" and resource == "organizations":
            if len(parts) == 4:
                if self.command == "GET":
                    name = (qs.get("name") or [None])[0]
                    self._send_json(200, self.store.list_orgs(name=name))
                    return
                if self.command == "POST":
                    try:
                        payload = self._parse_json_body()
                        created = self.store.create_org(version=version, payload=payload)
                        self._send_json(201, created)
                    except ValueError as e:
                        self._send_json(400, {"detail": str(e)})
                    return
            if len(parts) == 5:
                try:
                    org_id = int(parts[4])
                except ValueError:
                    self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "GET":
                    try:
                        self._send_json(200, self.store.get_org(org_id))
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "PATCH":
                    try:
                        payload = self._parse_json_body()
                        self._send_json(200, self.store.patch_org(org_id, payload))
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "DELETE":
                    try:
                        self.store.delete_org(org_id)
                        self._send_empty(204)
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return

        # ---- Teams (Gateway-only) ----
        if service == "gateway" and resource == "teams":
            if len(parts) == 4:
                if self.command == "GET":
                    name = (qs.get("name") or [None])[0]
                    org_q = (qs.get("organization") or [None])[0]
                    org_id = int(org_q) if org_q and str(org_q).isdigit() else None
                    self._send_json(200, self.store.list_teams(name=name, organization=org_id))
                    return
                if self.command == "POST":
                    try:
                        payload = self._parse_json_body()
                        created = self.store.create_team(version=version, payload=payload)
                        self._send_json(201, created)
                    except ValueError as e:
                        self._send_json(400, {"detail": str(e)})
                    return
            if len(parts) == 5:
                try:
                    team_id = int(parts[4])
                except ValueError:
                    self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "GET":
                    try:
                        self._send_json(200, self.store.get_team(team_id))
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "PATCH":
                    try:
                        payload = self._parse_json_body()
                        self._send_json(200, self.store.patch_team(team_id, payload))
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return
                if self.command == "DELETE":
                    try:
                        self.store.delete_team(team_id)
                        self._send_empty(204)
                    except KeyError:
                        self._send_json(404, {"detail": "Not Found"})
                    return

        # ---- Controller config (license) ----
        if service == "controller" and resource == "config":
            if path == "/api/controller/v2/config/subscriptions/" and self.command == "POST":
                try:
                    payload = self._parse_json_body()
                except ValueError as e:
                    self._send_json(400, {"detail": str(e)})
                    return
                if not isinstance(payload, dict):
                    self._send_json(400, {"detail": "Expected a JSON object"})
                    return
                username_credentials = (
                    payload.get("subscriptions_username") == "mock-subscription-user"
                    and isinstance(payload.get("subscriptions_password"), str)
                    and bool(payload["subscriptions_password"])
                    and set(payload) == {"subscriptions_username", "subscriptions_password"}
                )
                is_client_credentials = (
                    payload.get("subscriptions_client_id") == "mock-subscription-client"
                    and isinstance(payload.get("subscriptions_client_secret"), str)
                    and bool(payload["subscriptions_client_secret"])
                    and set(payload) == {"subscriptions_client_id", "subscriptions_client_secret"}
                )
                if not username_credentials and not is_client_credentials:
                    self._send_json(400, {"detail": "Unexpected mock subscription credentials"})
                    return
                self._send_json(
                    200,
                    [
                        {"id": 8001, "product_name": "Ansible Automation Platform", "support_level": "Premium"},
                        {"id": 8002, "product_name": "Other Product", "support_level": "Self-Support"},
                    ],
                )
                return
            if self.command == "GET":
                self._send_json(200, self.server._license_config)
                return
            if self.command == "POST":
                payload = self._parse_json_body()
                if len(parts) >= 5 and parts[4] == "attach":
                    self.server._license_config["license_info"] = {
                        "license_type": "enterprise",
                        "valid_key": True,
                        "subscription_name": "Mock Subscription",
                        "instance_count": 100,
                        "trial": False,
                    }
                else:
                    if "manifest" not in payload:
                        self._send_json(400, {"detail": "manifest is required"})
                        return
                    self.server._license_config["license_info"] = {
                        "license_type": "enterprise",
                        "valid_key": True,
                        "subscription_name": "Mock Manifest License",
                        "instance_count": 100,
                        "trial": False,
                    }
                self._send_json(200, self.server._license_config)
                return
            if self.command == "DELETE":
                self.server._license_config["license_info"] = {}
                self._send_empty(204)
                return

        # ---- Controller bulk/host_create ----
        if service == "controller" and resource == "bulk" and len(parts) >= 5 and parts[4] == "host_create" and self.command == "POST":
            try:
                payload = self._parse_json_body()
                inv_id = payload.get("inventory")
                hosts = payload.get("hosts", [])
                if not inv_id or not hosts:
                    self._send_json(400, {"detail": "inventory and hosts are required"})
                    return
                self._send_json(201, {"inventory": inv_id, "hosts": hosts})
            except ValueError as e:
                self._send_json(400, {"detail": str(e)})
            return

        # ---- EDA: /api/eda/vX/users/me/awx-tokens/ ----
        if service == "eda" and len(parts) >= 6 and parts[3] == "users" and parts[4] == "me" and parts[5] == "awx-tokens":
            remapped_parts = ["api", service, version_part, "awx-tokens"] + parts[6:]
            if self._handle_generic_resource("eda", "awx-tokens", remapped_parts, version, qs):
                return

        # ---- EDA: /api/eda/vX/credential-types/{id}/test/ ----
        if service == "eda" and resource == "credential-types" and len(parts) == 6 and parts[5] == "test" and self.command == "POST":
            self.store.seed_defaults()
            credential_type_store = self.store.resource("eda", "credential-types")
            try:
                credential_type_store.get(int(parts[4]))
            except (ValueError, KeyError):
                self._send_json(404, {"detail": "Not Found"})
                return
            self._parse_json_body()
            self._send_json(200, {"success": True, "message": "Credential type test accepted"})
            return

        # ---- EDA: /api/eda/vX/rulebooks/{id}/sources/ (read-only, seeded on the rulebook fixture) ----
        if service == "eda" and resource == "rulebooks" and len(parts) == 6 and parts[5] == "sources" and self.command == "GET":
            self.store.seed_defaults()
            rulebook_store = self.store.resource("eda", "rulebooks")
            try:
                rulebook = rulebook_store.get(int(parts[4]))
            except (ValueError, KeyError):
                self._send_json(404, {"detail": "Not Found"})
                return
            sources = rulebook.get("sources", [])
            self._send_json(200, {"count": len(sources), "results": sources})
            return

        # ---- EDA: /api/eda/vX/activations/{id}/{enable,disable,restart,copy}/ ----
        activation_sub_actions = ("enable", "disable", "restart", "copy")
        if service == "eda" and resource == "activations" and len(parts) == 6 and parts[5] in activation_sub_actions and self.command == "POST":
            self.store.seed_defaults()
            activation_store = self.store.resource("eda", "activations")
            try:
                activation_id = int(parts[4])
                activation_store.get(activation_id)
            except (ValueError, KeyError):
                self._send_json(404, {"detail": "Not Found"})
                return
            sub_action = parts[5]
            if sub_action == "enable":
                self._send_json(200, activation_store.patch(activation_id, {"is_enabled": True}))
                return
            if sub_action == "disable":
                self._send_json(200, activation_store.patch(activation_id, {"is_enabled": False}))
                return
            if sub_action == "restart":
                self._send_json(200, activation_store.get(activation_id))
                return
            # copy: clone the source activation under the new name from the request body
            try:
                new_name = self._parse_json_body()["name"]
            except (KeyError, ValueError):
                self._send_json(400, {"detail": "'name' is required"})
                return
            source = activation_store.get(activation_id)
            clone_payload = {k: v for k, v in source.items() if k not in ("id", "created", "modified", "url")}
            clone_payload["name"] = new_name
            try:
                self._send_json(201, activation_store.create(version, clone_payload))
            except ValueError as e:
                self._send_json(400, {"detail": str(e)})
            return

        # ---- EDA credential actions ----
        if service == "eda" and resource == "eda-credentials" and len(parts) == 6:
            credential_store = self.store.resource("eda", "eda-credentials")
            try:
                credential_id = int(parts[4])
            except ValueError:
                self._send_json(404, {"detail": "Not Found"})
                return

            if parts[5] == "copy" and self.command == "POST":
                try:
                    payload = self._parse_json_body()
                    source = credential_store.get(credential_id)
                    copy_data = {k: v for k, v in source.items() if k not in {"id", "created", "modified", "url"}}
                    copy_data["name"] = payload["name"]
                    self._send_json(201, credential_store.create(version, copy_data))
                except (KeyError, ValueError) as error:
                    self._send_json(400, {"detail": str(error)})
                return

            if parts[5] == "test" and self.command == "POST":
                try:
                    credential_store.get(credential_id)
                except KeyError:
                    self._send_json(404, {"detail": "Not Found"})
                else:
                    self._parse_json_body()
                    self._send_json(200, {"success": True, "message": "Credential test successful"})
                return

        # ---- All other resources — generic handler ----
        if (service, resource) in self.store._resources:
            if self._handle_generic_resource(service, resource, parts, version, qs):
                return

        self._send_json(404, {"detail": "Not Found"})

    def do_GET(self) -> None:  # noqa: N802
        self._route()

    def do_POST(self) -> None:  # noqa: N802
        self._route()

    def do_PATCH(self) -> None:  # noqa: N802
        self._route()

    def do_PUT(self) -> None:  # noqa: N802
        self._route()

    def do_DELETE(self) -> None:  # noqa: N802
        self._route()


# ---------------------------------------------------------------------------
# Server bootstrap
# ---------------------------------------------------------------------------


class MockGatewayServer(ThreadingHTTPServer):
    def __init__(self, server_address, RequestHandlerClass, *, store: Store, reported_api_version: str):
        super().__init__(server_address, RequestHandlerClass)
        self.store = store
        self.reported_api_version = reported_api_version
        self._license_config = {"license_info": {}}


def main() -> int:
    parser = argparse.ArgumentParser(description="Mock AAP Gateway API server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reported-api-version", default="1")
    parser.add_argument("--daemon", action="store_true", help="Fork and print child PID (for Molecule create/destroy).")
    args = parser.parse_args()

    store = Store()
    store._init_resources()
    store.seed_defaults()

    MockGatewayHandler.store = store
    MockGatewayHandler.reported_api_version = str(args.reported_api_version)

    httpd = MockGatewayServer(
        (args.host, args.port),
        MockGatewayHandler,
        store=store,
        reported_api_version=str(args.reported_api_version),
    )

    if args.daemon:
        import os

        pid = os.fork()
        if pid:
            print(str(pid))
            return 0
        httpd.serve_forever()
        return 0

    resources = ", ".join(f"{service}:{name}" for service, name in sorted(store._resources.keys()))
    print(f"Mock Gateway on http://{args.host}:{args.port} (api_version={args.reported_api_version})")
    print(f"Generic resources: {resources}")
    print("Legacy (Gateway-only): users, organizations, teams | Special: settings, settings/all")
    print(f"Services: {', '.join(SUPPORTED_SERVICES)} (e.g. /api/controller/v{{1,2}}/ping/)")
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
