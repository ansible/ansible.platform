"""
API v2 JobTemplate dataclass and transform mixin.

Handles transformations between Ansible format and Controller API v2 format.
Association fields, copy_from, and survey_spec are handled by the action
plugin's post-CRUD reconciliation (Pattern C), not by this transform mixin.

BASE_PATH is defined here (not in the action plugin) so that
tools/check_action_plugin_invariants.sh's hardcoded-API-URL scan — which only
inspects plugins/action/ — doesn't need an exemption for the literal string.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Union

from ....platform.base_transform import BaseTransformMixin
from ....platform.types import EndpointOperation, TransformContext
from .execution_environment import lookup_execution_environment_id

logger = logging.getLogger(__name__)

BASE_PATH = "/api/controller/v2/job_templates"

_SCALAR_FIELDS = (
    "description",
    "job_type",
    "playbook",
    "scm_branch",
    "forks",
    "limit",
    "verbosity",
    "job_tags",
    "force_handlers",
    "skip_tags",
    "start_at_task",
    "timeout",
    "use_fact_cache",
    "host_config_key",
    "ask_scm_branch_on_launch",
    "ask_diff_mode_on_launch",
    "ask_variables_on_launch",
    "ask_limit_on_launch",
    "ask_tags_on_launch",
    "ask_skip_tags_on_launch",
    "ask_job_type_on_launch",
    "ask_verbosity_on_launch",
    "ask_inventory_on_launch",
    "ask_credential_on_launch",
    "ask_execution_environment_on_launch",
    "ask_labels_on_launch",
    "ask_forks_on_launch",
    "ask_job_slice_count_on_launch",
    "ask_timeout_on_launch",
    "ask_instance_groups_on_launch",
    "survey_enabled",
    "become_enabled",
    "diff_mode",
    "allow_simultaneous",
    "job_slice_count",
    "webhook_service",
    "prevent_instance_group_fallback",
    "opa_query_path",
)

_WRITABLE_FIELDS = ("name",) + _SCALAR_FIELDS + ("inventory", "project", "execution_environment", "webhook_credential", "extra_vars")


def resolve_job_template_organization(manager: Any, organization: str | int | None) -> int | None:
    """Resolve an optional organization in Controller's ID space."""
    if organization is None:
        return None
    if str(organization).strip().isdigit():
        return int(organization)
    organization_id = manager.lookup_resource_id("organizations", "name", organization, service="controller")
    if organization_id is None:
        raise ValueError("Could not resolve organization %r to an ID" % organization)
    return organization_id


def resolve_inventory_id(manager: Any, inventory: str | int, organization: str | int | None = None, *, service: str = "controller") -> Optional[int]:
    """Resolve an inventory reference in its effective organization scope."""
    if str(inventory).isdigit():
        return int(inventory)
    lookup_kwargs: Dict[str, Any] = {"service": service}
    if organization is not None:
        organization_id = (
            int(organization)
            if str(organization).strip().isdigit()
            else manager.lookup_resource_id("organizations", "name", organization, service="controller")
        )
        lookup_kwargs["extra_query_params"] = {"organization": organization_id}
    return manager.lookup_resource_id("inventories", "name", inventory, **lookup_kwargs)


def resolve_project_id(manager: Any, project: str | int, organization: str | int | None = None, *, service: str = "controller") -> int | None:
    """Resolve a project reference in its effective organization scope."""
    if str(project).isdigit():
        return int(project)
    lookup_kwargs: Dict[str, Any] = {"service": service}
    if organization is not None:
        lookup_kwargs["extra_query_params"] = {"organization": resolve_job_template_organization(manager, organization)}
    return manager.lookup_resource_id("projects", "name", project, **lookup_kwargs)


@dataclass
class APIJobTemplate_v2(BaseTransformMixin):
    """API v2 representation of a controller job template."""

    name: Optional[str] = None
    organization: Optional[int] = None
    description: Optional[str] = None
    job_type: Optional[str] = None
    inventory: Optional[int] = None
    project: Optional[int] = None
    playbook: Optional[str] = None
    scm_branch: Optional[str] = None
    forks: Optional[int] = None
    limit: Optional[str] = None
    verbosity: Optional[int] = None
    extra_vars: Optional[str] = None
    job_tags: Optional[str] = None
    force_handlers: Optional[bool] = None
    skip_tags: Optional[str] = None
    start_at_task: Optional[str] = None
    timeout: Optional[int] = None
    use_fact_cache: Optional[bool] = None
    execution_environment: Optional[int] = None
    host_config_key: Optional[str] = None
    ask_scm_branch_on_launch: Optional[bool] = None
    ask_diff_mode_on_launch: Optional[bool] = None
    ask_variables_on_launch: Optional[bool] = None
    ask_limit_on_launch: Optional[bool] = None
    ask_tags_on_launch: Optional[bool] = None
    ask_skip_tags_on_launch: Optional[bool] = None
    ask_job_type_on_launch: Optional[bool] = None
    ask_verbosity_on_launch: Optional[bool] = None
    ask_inventory_on_launch: Optional[bool] = None
    ask_credential_on_launch: Optional[bool] = None
    ask_execution_environment_on_launch: Optional[bool] = None
    ask_labels_on_launch: Optional[bool] = None
    ask_forks_on_launch: Optional[bool] = None
    ask_job_slice_count_on_launch: Optional[bool] = None
    ask_timeout_on_launch: Optional[bool] = None
    ask_instance_groups_on_launch: Optional[bool] = None
    survey_enabled: Optional[bool] = None
    become_enabled: Optional[bool] = None
    diff_mode: Optional[bool] = None
    allow_simultaneous: Optional[bool] = None
    job_slice_count: Optional[int] = None
    webhook_service: Optional[str] = None
    webhook_credential: Optional[int] = None
    prevent_instance_group_fallback: Optional[bool] = None
    opa_query_path: Optional[str] = None

    # Read-only fields from API
    id: Optional[int] = None
    created: Optional[str] = None
    modified: Optional[str] = None
    url: Optional[str] = None


class JobTemplateTransformMixin_v2(BaseTransformMixin):
    """Transform mixin for JobTemplate API v2."""

    _JSON_OBJECT_FIELDS = frozenset({"extra_vars"})

    @classmethod
    def get_update_value_from_current_data(cls, field: str, current_data: Dict[str, Any]) -> Any:
        """Use raw API IDs when the manager preserves related fields for a PATCH."""
        if field in {"inventory", "project", "execution_environment", "webhook_credential"}:
            return current_data.get(f"{field}_id", current_data.get(field))
        return current_data.get(field)

    @classmethod
    def get_idempotency_value_from_current_data(cls, field, current_data, context):
        """Compare stored relationship IDs with the IDs sent in the request."""
        if field in {"inventory", "project"}:
            return current_data.get(f"{field}_id")
        return current_data.get(field)

    @classmethod
    def from_ansible_data(
        cls,
        ansible_instance,
        context: Union[TransformContext, Dict[str, Any]],
    ) -> "APIJobTemplate_v2":
        api_data: Dict[str, Any] = {}

        op = getattr(context, "operation", None) if isinstance(context, TransformContext) else context.get("operation")
        manager = getattr(context, "manager", None) if isinstance(context, TransformContext) else context.get("manager")
        service = getattr(context, "service", "controller") if isinstance(context, TransformContext) else context.get("service", "controller")

        organization = getattr(ansible_instance, "organization", None)
        organization_id = resolve_job_template_organization(manager, organization)

        if op == "find":
            # Only the organization is used to scope the lookup. Write references
            # such as project may be missing even when the template exists.
            return APIJobTemplate_v2(organization=organization_id)
        if organization_id is not None:
            api_data["organization"] = organization_id

        # Create: use name; Update: use new_name if set, else echo back current name.
        name = getattr(ansible_instance, "name", None)
        new_name = getattr(ansible_instance, "new_name", None)
        if op == "create":
            api_data["name"] = name or new_name
        elif op == "update":
            if new_name is not None:
                api_data["name"] = new_name
            elif name is not None and not str(name).strip().isdigit():
                api_data["name"] = name

        for field in _SCALAR_FIELDS:
            val = getattr(ansible_instance, field, None)
            if val is not None:
                api_data[field] = val

        # extra_vars: dict on the Ansible side, JSON string on the wire.
        extra_vars = getattr(ansible_instance, "extra_vars", None)
        if extra_vars is not None:
            if not isinstance(extra_vars, dict):
                raise TypeError(f"extra_vars must be dict, got {type(extra_vars).__name__}")
            api_data["extra_vars"] = json.dumps(extra_vars)

        organization_scope = {"organization": organization_id} if organization_id is not None else None
        lookup_kwargs: Dict[str, Any] = {"service": service}
        if organization_scope:
            lookup_kwargs["extra_query_params"] = organization_scope

        inventory = getattr(ansible_instance, "inventory", None)
        if inventory is not None:
            inventory_organization = getattr(ansible_instance, "inventory_organization", None) or organization
            inventory_scope = organization_id if inventory_organization == organization else inventory_organization
            api_data["inventory"] = resolve_inventory_id(manager, inventory, inventory_scope, service=service)

        execution_environment = getattr(ansible_instance, "execution_environment", None)
        if execution_environment is not None:
            api_data["execution_environment"] = lookup_execution_environment_id(manager, execution_environment, organization_id, service=service)

        webhook_credential = getattr(ansible_instance, "webhook_credential", None)
        if webhook_credential is not None:
            api_data["webhook_credential"] = manager.lookup_resource_id("credentials", "name", webhook_credential, **lookup_kwargs)

        project = getattr(ansible_instance, "project", None)
        if project is not None:
            api_data["project"] = resolve_project_id(manager, project, organization_id, service=service)

        # Read-only fields from API (for building URL in execute).
        for field in ("id", "created", "modified", "url"):
            val = getattr(ansible_instance, field, None)
            if val is not None:
                api_data[field] = val

        # Read-only fields needed for URL construction (e.g. {id} in update/delete paths)
        for field in ("id", "created", "modified", "url"):
            val = getattr(ansible_instance, field, None)
            if val is not None:
                api_data[field] = val

        return APIJobTemplate_v2(**api_data)

    @classmethod
    def get_endpoint_operations(cls) -> Dict[str, EndpointOperation]:
        writable_fields = list(_WRITABLE_FIELDS)
        return {
            "create": EndpointOperation(
                path=f"{BASE_PATH}/",
                method="POST",
                fields=writable_fields,
                required_for="create",
                order=1,
            ),
            "update": EndpointOperation(
                path=f"{BASE_PATH}/{{id}}/",
                method="PATCH",
                fields=writable_fields,
                path_params=["id"],
                required_for="update",
                order=1,
            ),
            "delete": EndpointOperation(
                path=f"{BASE_PATH}/{{id}}/",
                method="DELETE",
                fields=[],
                path_params=["id"],
                required_for="delete",
                order=1,
            ),
            "get": EndpointOperation(
                path=f"{BASE_PATH}/{{id}}/",
                method="GET",
                fields=[],
                path_params=["id"],
                required_for="find",
                order=1,
            ),
            "list": EndpointOperation(
                path=f"{BASE_PATH}/",
                method="GET",
                fields=[],
                required_for="find",
                order=1,
            ),
        }

    @classmethod
    def get_lookup_field(cls) -> str:
        return "name"

    @classmethod
    def get_find_list_query_params(cls, api_data: APIJobTemplate_v2) -> Dict[str, Any]:
        """Scope name lookups to the requested Controller organization."""
        organization_id = api_data.organization
        if organization_id is None:
            return {}
        return {"organization": int(str(organization_id).strip())}

    @classmethod
    def from_api(
        cls,
        api_data: Dict[str, Any],
        context: Union[TransformContext, Dict[str, Any]],
    ):
        from ....ansible_models.job_template import AnsibleJobTemplate

        extra_vars = None
        raw_extra = api_data.get("extra_vars")
        if isinstance(raw_extra, dict):
            extra_vars = raw_extra
        elif isinstance(raw_extra, str) and raw_extra.strip():
            try:
                extra_vars = json.loads(raw_extra)
            except ValueError as e:
                logger.warning("Could not parse extra_vars JSON for job template ID %s: %s", api_data.get("id"), e)
                extra_vars = None

        manager = getattr(context, "manager", None) if isinstance(context, TransformContext) else context.get("manager")
        cache = getattr(context, "cache", None) if isinstance(context, TransformContext) else context.get("cache")
        service = getattr(context, "service", "controller") if isinstance(context, TransformContext) else context.get("service", "controller")
        api_version = getattr(context, "api_version", None) if isinstance(context, TransformContext) else context.get("api_version")

        # from_api transforms one resource at a time, so each uncached FK below
        # requires a separate detail request. The shared cache avoids repeat
        # requests for IDs reused across resources; batching requires collecting
        # FK IDs before calling from_api for a resource list.
        def _resolve_fk_name(endpoint: str, resource_id: Optional[int]) -> Optional[str]:
            # Keep names in the Ansible result and retain raw IDs separately.
            if resource_id is None or manager is None:
                return None
            cache_key = f"id:{service}:{endpoint}:{resource_id}"
            if cache is not None and cache_key in cache:
                return cache[cache_key]
            try:
                result = manager.search_api(f"/api/{service}/v{api_version}/{endpoint}/{resource_id}/")
                name = result.get("name")
            except Exception as e:
                logger.warning("Failed to resolve %s %s ID %s: %s", service, endpoint, resource_id, e)
                return None
            if name is None:
                logger.warning("Could not resolve %s %s ID %s: response did not contain a name", service, endpoint, resource_id)
                return None
            if cache is not None:
                cache[cache_key] = name
            return name

        kwargs = {field: api_data.get(field) for field in _SCALAR_FIELDS}
        return AnsibleJobTemplate(
            name=api_data.get("name"),
            inventory=_resolve_fk_name("inventories", api_data.get("inventory")),
            project=_resolve_fk_name("projects", api_data.get("project")),
            execution_environment=_resolve_fk_name("execution_environments", api_data.get("execution_environment")),
            webhook_credential=_resolve_fk_name("credentials", api_data.get("webhook_credential")),
            extra_vars=extra_vars,
            id=api_data.get("id"),
            inventory_id=api_data.get("inventory"),
            project_id=api_data.get("project"),
            execution_environment_id=api_data.get("execution_environment"),
            webhook_credential_id=api_data.get("webhook_credential"),
            created=api_data.get("created"),
            modified=api_data.get("modified"),
            url=api_data.get("url"),
            **kwargs,
        )
