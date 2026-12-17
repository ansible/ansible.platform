# coding: utf-8 -*-

# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = """
---
module: feature_flag
author: Fabricio Aguiar (@fao89)
short_description: Configure feature flags in Automation Platform Gateway
description:
    - Manage feature flags in the Automation Platform Gateway.
    - Allows viewing and updating runtime feature flags.
    - Install-time feature flags cannot be modified at runtime.
options:
    name:
      description:
        - The name of the feature flag to manage.
        - Must follow the format FEATURE_<flag-name>_ENABLED.
      required: True
      type: str
    value:
      description:
        - The value to set for the feature flag.
        - For boolean conditions, use 'True' or 'False'.
        - Only applicable when state is 'present' or 'enforced'.
        - Required when modifying feature flags.
      type: str
    state:
      description:
        - The desired state of the feature flag.
        - Use 'present' to update the value of an existing runtime feature flag.
        - Use 'exists' to check if the feature flag exists without modifying it.
        - A missing flag returns C(exists=false).
        - C(absent) succeeds when the flag already does not exist. Gateway does not support deleting an existing flag.
        - Use 'enforced' to ensure the feature flag value matches exactly.
      choices: ["present", "absent", "exists", "enforced"]
      default: "exists"
      type: str

extends_documentation_fragment:
- ansible.platform.auth
"""

EXAMPLES = """
- name: Check if a feature flag exists
  ansible.platform.feature_flag:
    name: FEATURE_EXAMPLE_ENABLED
    state: exists

- name: Enable a runtime feature flag
  ansible.platform.feature_flag:
    name: FEATURE_EXAMPLE_ENABLED
    value: "True"
    state: present

- name: Disable a runtime feature flag
  ansible.platform.feature_flag:
    name: FEATURE_EXAMPLE_ENABLED
    value: "False"
    state: present

- name: Ensure a feature flag has a specific value
  ansible.platform.feature_flag:
    name: FEATURE_CUSTOM_SETTING_ENABLED
    value: "custom_value"
    state: enforced
...
"""

RETURN = """
feature_flag:
  description:
    - The feature flag's values and read-only metadata from Gateway.
    - Flat top-level aliases for C(id), C(name), and C(value) on successful updates
      are deprecated in collection version 2026.12 and will be removed in the
      next major collection series. Use C(result.feature_flag) to read these values.
  returned: when a feature flag is found or updated
  type: dict
  contains:
    id:
      description: The unique ID of the feature flag.
      type: int
      sample: 1
    name:
      description: The name of the feature flag.
      type: str
      sample: FEATURE_EXAMPLE_ENABLED
    value:
      description: The configured value of the feature flag.
      type: str
      sample: 'True'
    ui_name:
      description: The display name for the feature flag.
      type: str
      sample: Example Feature
    condition:
      description: The condition type for evaluating the flag.
      type: str
      sample: boolean
    required:
      description: Whether this flag is required.
      type: bool
      sample: false
    support_level:
      description: The support level of the feature flag.
      type: str
      sample: DEVELOPER_PREVIEW
    visibility:
      description: Whether the flag is visible in the UI.
      type: bool
      sample: true
    toggle_type:
      description: Whether the flag can be toggled at runtime or only at install time.
      type: str
      sample: run-time
    description:
      description: Detailed description of the feature flag.
      type: str
      sample: Enables example functionality
    support_url:
      description: URL for documentation about this feature.
      type: str
      sample: https://docs.example.com/feature
    labels:
      description: List of labels associated with the feature flag.
      type: list
      elements: str
      sample: ["experimental", "ui"]
    state:
      description: The flag's computed state reported by Gateway.
      returned: when supplied by Gateway
      type: bool
      sample: true

id:
  description: The unique ID of the feature flag.
  returned: on successful updates
  type: int
  sample: 1

name:
  description: The name of the feature flag.
  returned: on successful updates
  type: str
  sample: FEATURE_EXAMPLE_ENABLED

value:
  description: The configured value of the feature flag.
  returned: on successful updates
  type: str
  sample: 'True'
"""
