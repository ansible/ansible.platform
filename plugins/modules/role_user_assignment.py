#!/usr/bin/python
# coding: utf-8 -*-

# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type


ANSIBLE_METADATA = {'metadata_version': '1.1', 'status': ['preview'], 'supported_by': 'community'}


DOCUMENTATION = '''
---
module: role_user_assignment
author: "Seth Foster (@fosterseth)"
short_description: Gives a user permission to a resource or an organization.
description:
    - Use this endpoint to give a user permission to a resource or an organization.
    - After creation, the assignment cannot be edited, but can be deleted to remove those permissions.
options:
    role_definition:
        description:
            - The name or id of the role definition to assign to the user.
        required: True
        type: str
    object_ids:
        description:
            - List of object IDs(Primary Key ) or names this assignment applies to.
            - This option is mutually exclusive with I(object_ansible_id).
        required: False
        type: list
        elements: str
    user:
        description:
            - The name or id of the user to assign to the object.
            - This option is mutually exclusive with I(user_ansible_id).
        required: False
        type: str
    object_ansible_id:
        description:
            - UUID of the object(team/organization) this role applies to. Alternative to the object_ids field.
            - This option is mutually exclusive with I(object_ids).
        required: False
        type: str
    user_ansible_id:
        description:
            - Resource id of the user who will receive permissions from this assignment. Alternative to user field.
            - This option is mutually exclusive with I(user).
        required: False
        type: str
    state:
      description:
        - Desired state of the resource.
      choices: ["present", "absent", "exists"]
      default: "present"
      type: str
extends_documentation_fragment:
- ansible.platform.auth
'''


EXAMPLES = '''
- name: Give Bob organization admin role for org 1
  ansible.platform.role_user_assignment:
    role_definition: Organization Admin
    object_ids:
      - "1"
    user: bob
    state: present

- name: Give Bob Team admin role for teams with id 1 and name "team2"
  ansible.platform.role_user_assignment:
    role_definition: Team Admin
    object_ids: ['1', 'team2']
    user: bob
    state: present

- name: Give Bob team admin role for org 1 using object_ansible_id
  ansible.platform.role_user_assignment:
    role_definition: Team Admin
    object_ansible_id: c891b9f7-cc08-4b62-9843-c9ebfda262a9
    user: bob
    state: present

- name: Custom organization-scoped role (content_type shared.organization; name can be anything)
  ansible.platform.role_user_assignment:
    role_definition: MyCustomOrgViewRole
    object_ids:
      - "Default Organization"
    user: bob
    state: present

- name: Custom team-scoped role (content_type shared.team)
  ansible.platform.role_user_assignment:
    role_definition: MyCustomTeamViewRole
    object_ids:
      - "42"
    user: anna
    state: present

- name: Inventory role by primary key (content_type awx.inventory) when the inventories API is available
  ansible.platform.role_user_assignment:
    role_definition: Organization Inventory Admin
    object_ids:
      - "1"
    user: bob
    state: present

...
'''

from ..module_utils.aap_module import AAPModule
from ..module_utils.resource_type_map import (
    get_expected_assignment_type,
    lookup_path_for,
    service_kind,
)


def _as_object_id(entity):
    """Return the entity when it is already an object id, otherwise None.

    Args:
        entity: (str|int) A value from the object_ids list.

    Returns:
        str|int|None: The object id, or None when the value is a name that
            still needs to be resolved.
    """
    if isinstance(entity, int):
        return entity
    text = str(entity).strip()
    return text if text.isdigit() else None


def _lookup_named_resource(module, endpoint, name):
    """Return exactly one resource from *endpoint* whose name equals *name*.

    Pulp list endpoints return their rows under 'results' or 'data' and may
    paginate, so they do not satisfy the count/results contract that
    module.get_one() enforces.

    Args:
        module: (AAPModule) Ansible module instance.
        endpoint: (str) API path to list.
        name: (str) Exact resource name to match.

    Returns:
        dict: The single matching resource.
    """
    response = module.get_endpoint(endpoint, data={"name": name})
    if response["status_code"] != 200:
        module.fail_json(msg=f"Failed to look up resource '{name}' at {endpoint}: HTTP {response['status_code']}")

    payload = response.get("json", {})
    items = payload.get("results") or payload.get("data") or []
    next_page = payload.get("next")
    while next_page:
        page_payload = module.make_request("GET", next_page).get("json", {})
        items.extend(page_payload.get("results") or page_payload.get("data") or [])
        next_page = page_payload.get("next")

    matches = [item for item in items if item.get("name") == name]
    if len(matches) != 1:
        module.fail_json(msg=f"Expected exactly one resource named '{name}' at {endpoint}, got {len(matches)}.")
    return matches[0]


def _lookup_hub_object_id(module, lookup_path, name):
    """Resolve a Hub (Pulp) resource name to the id the RBAC API expects.

    Pulp objects carry a 'pulp_href' instead of a numeric 'id'; the UUID at
    the end of that href is what the Gateway RBAC API stores as object_id.

    Args:
        module: (AAPModule) Ansible module instance.
        lookup_path: (str) API path owning the resource.
        name: (str) Name of the resource to resolve.

    Returns:
        str: The object id for the resolved resource.
    """
    item = _lookup_named_resource(module, lookup_path, name)
    pulp_href = item.get("pulp_href", "")
    uuid = pulp_href.rstrip("/").rsplit("/", 1)[-1] if pulp_href else ""
    if not uuid:
        module.fail_json(
            msg=(
                f"Hub resource '{name}' at {lookup_path} returned no 'pulp_href' field. "
                "Cannot derive an object_id for role assignment."
            )
        )
    return uuid


def _resolve_object_id(module, assignment_type, lookup_path, name):
    """Resolve a resource name to the object id the RBAC API expects.

    Args:
        module: (AAPModule) Ansible module instance.
        assignment_type: (str) Assignment type derived from the role content_type.
        lookup_path: (str) API path owning the resource.
        name: (str) Name of the resource to resolve.

    Returns:
        str|int: The object id for the resolved resource.
    """
    # Hub types must be resolved before the generic lookup: a Pulp list
    # response does not carry the count/results pair get_one() requires, so
    # calling it first fails with "The endpoint did not provide count and
    # results" and the pulp_href handling below is never reached.
    if service_kind(assignment_type) == "hub":
        return _lookup_hub_object_id(module, lookup_path, name)

    response = module.get_one(lookup_path, allow_none=True, name_or_id=name)
    if response is None:
        module.fail_json(msg=f"Unable to find {assignment_type} with name or id: {name}")

    return response.get('id')


def assign_user_role(module, auto_exit=False, **role_args):
    """
    Assigns a user role to a specific object.
    Args:
        module:(AAPModule) Ansible module instance.
        auto_exit:(bool) If True, the module will exit automatically after the operation.
        role_args:(dict) role assignment parameters.
    """
    if role_args.get('state') == 'exists' and not role_args.get('role_user_assignment'):

        module.fail_json(
            msg=(
                f"User role assignment does not exist: {role_args.get('role_definition_str')}, "
                f"user: {role_args.get('user_param') or role_args.get('user_ansible_id')}, "
                f"object: {role_args.get('object_id') or role_args.get('object_ansible_id')}"
            )
        )

        module.exit_json(**module.json_output)

    elif role_args.get('state') == 'absent':
        module.delete_if_needed(role_args.get('role_user_assignment'))

    elif role_args.get('state') == 'present':
        module.create_if_needed(
            role_args.get('role_user_assignment'),
            role_args.get('kwargs'),
            endpoint='role_user_assignments',
            item_type='role_user_assignment',
            auto_exit=auto_exit
        )
    return


def main():
    # Any additional arguments that are not fields of the item can be added here
    argument_spec = dict(
        user=dict(required=False, type='str'),
        object_ids=dict(required=False, type='list', elements='str'),
        role_definition=dict(required=True, type='str'),
        object_ansible_id=dict(required=False, type='str'),
        user_ansible_id=dict(required=False, type='str'),
        state=dict(default='present', choices=['present', 'absent', 'exists']),
    )

    module = AAPModule(
        argument_spec=argument_spec,
        mutually_exclusive=[
            ('user', 'user_ansible_id'),
            ('object_ids', 'object_ansible_id'),
        ],
    )

    user_param = module.params.get('user')
    object_ids = module.params.get('object_ids')
    role_definition_str = module.params.get('role_definition')
    object_ansible_id = module.params.get('object_ansible_id')
    user_ansible_id = module.params.get('user_ansible_id')
    state = module.params.get('state')

    role_definition = module.get_one('role_definitions', allow_none=False, name_or_id=role_definition_str)
    user = module.get_one('users', allow_none=True, name_or_id=user_param)

    kwargs = {
        'role_definition': role_definition['id'],
    }

    if object_ids is not None:
        kwargs['object_id'] = object_ids
    if user is not None:
        kwargs['user'] = user['id']
    if user_ansible_id is not None:
        kwargs['user_ansible_id'] = user_ansible_id

    # Route the object lookup to the service that actually owns the resource.
    # Deriving an endpoint from the bare content_type suffix sent every type to
    # the Gateway, so anything outside shared.organization/shared.team (for
    # example awx.inventory or awx.jobtemplate) returned HTTP 404.
    raw_content_type = role_definition.get('content_type') or ''
    try:
        assignment_type = get_expected_assignment_type(raw_content_type)
    except ValueError as exc:
        module.fail_json(msg=str(exc))
        return

    lookup_path = lookup_path_for(assignment_type) if assignment_type else None

    object_param = object_ids

    role_args = {
        'role_definition_str': role_definition_str,
        'user_param': user_param,
        'user_ansible_id': user_ansible_id,
        'state': state,
        'kwargs': kwargs,
    }

    if role_definition_str.lower().startswith('platform') and role_definition["id"] == 1:
        role_user_assignment = module.get_one('role_user_assignments', **{'data': kwargs})
        role_args['role_user_assignment'] = role_user_assignment
        assign_user_role(module, **role_args)

    elif lookup_path and object_param:

        for entity in object_param:

            # object_ids is declared ``elements: str`` so ids arrive as strings.
            # Values that are already ids must skip the name lookup: non-Gateway
            # services do not implement the ``or__id`` filter it relies on.
            object_id = _as_object_id(entity)
            if object_id is None:
                object_id = _resolve_object_id(module, assignment_type, lookup_path, entity)

            if object_id:
                kwargs['object_id'] = object_id

            role_user_assignment = module.get_one('role_user_assignments', **{'data': kwargs})
            role_args['role_user_assignment'] = role_user_assignment

            assign_user_role(module, **role_args)

    elif object_ansible_id:
        kwargs["object_ansible_id"] = object_ansible_id
        role_user_assignment = module.get_one('role_user_assignments', **{'data': kwargs})
        role_args['role_user_assignment'] = role_user_assignment
        assign_user_role(module, **role_args)

    module.exit_json(**module.json_output)


if __name__ == '__main__':
    main()
