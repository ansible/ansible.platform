#!/usr/bin/python
# coding: utf-8 -*-

# Copyright: (c) 2020, John Westcott IV <john.westcott.iv@redhat.com>
# Copyright: (c) 2024, Red Hat
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

# This module is implemented as an action plugin.
# See plugins/action/workflow_job_template.py for the implementation.

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: workflow_job_template
author: Red Hat (@RedHatOfficial)
short_description: Manage Controller workflow job templates
description:
  - Create, update, or delete workflow job templates on Ansible Automation Platform Controller.
  - Supports associating labels, notification templates, and managing survey specifications.
  - Supports copying an existing workflow job template via C(copy_from).
version_added: "2.8.0"

options:
  name:
    description:
      - Name of this workflow job template.
    required: true
    type: str

  new_name:
    description:
      - Setting this option will change the existing name (looked up via the name field).
    type: str

  description:
    description:
      - Optional description of this workflow job template.
    type: str

  organization:
    description:
      - Organization name or ID the workflow job template belongs to.
    type: str

  extra_vars:
    description:
      - Variables which will be made available to jobs ran inside the workflow.
      - Accepts a YAML/JSON dictionary which will be serialized as a JSON string.
    type: dict

  survey_enabled:
    description:
      - Enable or disable the survey for this workflow job template.
    type: bool

  allow_simultaneous:
    description:
      - Allow simultaneous runs of the workflow job template.
    type: bool

  ask_variables_on_launch:
    description:
      - Prompt user for extra_vars on launch.
    type: bool

  ask_inventory_on_launch:
    description:
      - Prompt user for inventory on launch.
    type: bool

  ask_scm_branch_on_launch:
    description:
      - Prompt user for SCM branch on launch.
    type: bool

  ask_limit_on_launch:
    description:
      - Prompt user for limit on launch.
    type: bool

  ask_labels_on_launch:
    description:
      - Prompt user for labels on launch.
    type: bool
    aliases:
      - ask_labels

  ask_tags_on_launch:
    description:
      - Prompt user for job tags on launch.
    type: bool
    aliases:
      - ask_tags

  ask_skip_tags_on_launch:
    description:
      - Prompt user for skip tags on launch.
    type: bool
    aliases:
      - ask_skip_tags

  inventory:
    description:
      - Inventory name or ID applied as a prompt, assuming the workflow prompts for inventory.
    type: str

  limit:
    description:
      - Limit applied as a prompt.
    type: str

  scm_branch:
    description:
      - SCM branch applied as a prompt.
    type: str

  job_tags:
    description:
      - Comma separated list of the tags to use for the workflow.
    type: str

  skip_tags:
    description:
      - Comma separated list of the tags to skip for the workflow.
    type: str

  webhook_service:
    description:
      - Service that webhook requests will be accepted from.
    choices: ['github', 'gitlab', 'bitbucket_dc']
    type: str

  webhook_credential:
    description:
      - Credential name or ID for the webhook service.
    type: str

  copy_from:
    description:
      - Name or ID of an existing workflow job template to copy.
      - This will copy the source and apply any other supplied parameters.
      - The new workflow job template name will be the one provided in the C(name) parameter.
    type: str

  survey_spec:
    description:
      - JSON/YAML dict formatted survey definition.
      - Pass an empty dict C({}) to delete an existing survey.
    type: dict
    aliases:
      - survey

  labels:
    description:
      - List of label names or IDs to associate with this workflow job template.
      - The association is synced — labels not in the list will be disassociated.
    type: list
    elements: str

  notification_templates_started:
    description:
      - List of notification template names to trigger on workflow start.
    type: list
    elements: str

  notification_templates_success:
    description:
      - List of notification template names to trigger on workflow success.
    type: list
    elements: str

  notification_templates_error:
    description:
      - List of notification template names to trigger on workflow error.
    type: list
    elements: str

  notification_templates_approvals:
    description:
      - List of notification template names to trigger on workflow approval steps.
    type: list
    elements: str

  workflow_nodes:
    description:
      - A list of workflow nodes and their properties defining the workflow graph.
      - Each node is a dictionary with an C(identifier), a C(unified_job_template), and optional prompt fields and C(related) associations.
      - Provides a declarative, single-task interface for defining the entire workflow graph.
      - Use instead of separate C(workflow_job_template_node) tasks when declaring the full graph inline.
    type: list
    elements: dict
    aliases:
      - schema
    suboptions:
      identifier:
        description:
          - An identifier for this node that is unique within its workflow.
          - It is copied to workflow job nodes corresponding to this node.
        required: true
        type: str
      unified_job_template:
        description:
          - Dictionary describing the unified job template to run.
          - Keys include C(name) (required), C(type) (job_template, project, inventory_source,
            system_job_template, workflow_approval, workflow_job_template),
            and C(organization) (dict with C(name) key for scoping).
          - For inventory sources, provide C(inventory) with C(name) and C(organization) to scope the lookup to that inventory.
          - For approval nodes, set C(type=workflow_approval) with C(name), optional C(description), and C(timeout).
        type: dict
      extra_data:
        description:
          - Variables to apply at launch time.
          - Will only be accepted if the job template prompts for vars or has a survey asking for those vars.
        type: dict
        default: {}
      inventory:
        description:
          - Inventory applied as a prompt, if the job template prompts for inventory.
          - May be a string name or a dict with C(name) and optional C(organization) (dict with C(name) key).
          - An explicit null C(organization) in the dict selects an inventory without an organization.
        type: raw
      scm_branch:
        description:
          - SCM branch applied as a prompt, if the job template prompts for SCM branch.
        type: str
      job_type:
        description:
          - Job type applied as a prompt, if the job template prompts for job type.
        type: str
        choices: ['run', 'check']
      job_tags:
        description:
          - Job tags applied as a prompt, if the job template prompts for job tags.
        type: str
      skip_tags:
        description:
          - Tags to skip, applied as a prompt, if the job template prompts for job tags.
        type: str
      limit:
        description:
          - Limit to act on, applied as a prompt, if the job template prompts for limit.
        type: str
      forks:
        description:
          - Number of parallel or simultaneous processes to use while executing the playbook.
        type: int
      job_slice_count:
        description:
          - Number of jobs to slice into at runtime.
        type: int
      timeout:
        description:
          - Maximum time in seconds to wait for a job to finish (server-side).
        type: int
      execution_environment:
        description:
          - Execution environment for this node.
          - May be a string name or a dict with C(name) and optional C(organization) (dict with C(name) key).
          - An explicit null C(organization) in the dict selects an execution environment without an organization.
        type: raw
      diff_mode:
        description:
          - Run diff mode, applied as a prompt.
        type: bool
      verbosity:
        description:
          - Verbosity applied as a prompt.
        type: int
        choices: [0, 1, 2, 3, 4, 5]
      all_parents_must_converge:
        description:
          - If enabled, the node will only run if all parent nodes have met the criteria to reach this node.
        type: bool
      state:
        description:
          - Desired state of this workflow node within the graph.
        type: str
        choices: ['present', 'absent']
        default: present
      related:
        description:
          - Dictionary of related node and resource associations.
          - Supported keys are C(success_nodes), C(failure_nodes), C(always_nodes) (lists of dicts with C(identifier) key),
            and C(credentials), C(labels), C(instance_groups) (lists of dicts with C(name) and optionally C(organization) keys).
        type: dict

  destroy_current_nodes:
    description:
      - Set in order to destroy current workflow_nodes on the workflow.
      - This option is used for full workflow update; if not used, nodes not described in C(workflow_nodes)
        will persist and keep their current associations and links.
    type: bool
    default: false
    aliases:
      - destroy_current_schema

seealso:
  - module: ansible.controller.workflow_job_template
  - module: awx.awx.workflow_job_template

extends_documentation_fragment:
  - ansible.platform.state
  - ansible.platform.auth
...
"""

EXAMPLES = """
- name: Create a workflow job template
  ansible.platform.workflow_job_template:
    name: "My Workflow"
    description: "Production deployment workflow"
    organization: "Default"
    state: present

- name: Create workflow with launch prompts enabled
  ansible.platform.workflow_job_template:
    name: "Prompted Workflow"
    organization: "Default"
    ask_variables_on_launch: true
    ask_inventory_on_launch: true
    survey_enabled: false

- name: Rename a workflow job template
  ansible.platform.workflow_job_template:
    name: "My Workflow"
    new_name: "Production Workflow"
    organization: "Default"

- name: Set a survey on a workflow job template
  ansible.platform.workflow_job_template:
    name: "My Workflow"
    survey_enabled: true
    survey_spec: "{{ lookup('file', 'my_survey.json') }}"

- name: Add labels to a workflow job template
  ansible.platform.workflow_job_template:
    name: "My Workflow"
    labels:
      - production
      - deploy

- name: Add start notification to a workflow job template
  ansible.platform.workflow_job_template:
    name: "My Workflow"
    notification_templates_started:
      - Notification1
      - Notification2

- name: Copy a workflow job template
  ansible.platform.workflow_job_template:
    name: "Copy of My Workflow"
    copy_from: "My Workflow"
    state: present

- name: Create workflow with inline nodes
  ansible.platform.workflow_job_template:
    name: "example-workflow"
    organization: "Default"
    workflow_nodes:
      - identifier: node101
        unified_job_template:
          name: example-project
          type: project
          organization:
            name: Default
        related:
          success_nodes:
            - identifier: node201
      - identifier: node201
        unified_job_template:
          name: example-job-template
          type: job_template
          organization:
            name: Default

- name: Replace workflow graph entirely
  ansible.platform.workflow_job_template:
    name: "example-workflow"
    organization: "Default"
    destroy_current_nodes: true
    workflow_nodes:
      - identifier: node101
        unified_job_template:
          name: new-job-template
          type: job_template
          organization:
            name: Default

- name: Delete a workflow job template
  ansible.platform.workflow_job_template:
    name: "Production Workflow"
    organization: "Default"
    state: absent
...
"""

RETURN = """
copied:
  description: Whether this invocation copied a source template into a new destination.
  returned: when copy_from is supplied
  type: bool

changed:
  description: Whether the workflow job template was created, updated, or deleted.
  returned: always
  type: bool

workflow_job_template:
  description: >
    The workflow job template resource as it exists after the operation.

    Flat top-level aliases for this resource are deprecated in collection
    version 2026.12. Use the nested resource fields instead. Flat aliases
    will be removed in the next major collection series.
  returned: when state is present, exists, or enforced
  type: dict
  contains:
    id:
      description: Numeric database ID.
      type: int
    name:
      description: Name of the workflow job template.
      type: str
    description:
      description: Description.
      type: str
    organization:
      description: Organization ID.
      type: int
    extra_vars:
      description: Extra variables as a JSON string.
      type: str
    survey_enabled:
      description: Whether the survey is enabled.
      type: bool
    allow_simultaneous:
      description: Whether simultaneous runs are allowed.
      type: bool
...
"""
