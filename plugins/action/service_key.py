#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.service_key import AnsibleServiceKey


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "service_key"
    MODEL_CLASS = AnsibleServiceKey
    _DEPRECATED_FIELDS = {
        "secret": ("The 'secret' option is deprecated and ignored. It will be removed in ansible.platform 4.0.0.", "4.0.0"),
        "service_cluster": (
            "The 'service_cluster' option is deprecated and ignored. It will be removed in ansible.platform 4.0.0.",
            "4.0.0",
        ),
        "algorithm": ("The 'algorithm' option is deprecated and ignored. It will be removed in ansible.platform 4.0.0.", "4.0.0"),
        "secret_length": (
            "The 'secret_length' option is deprecated and ignored. It will be removed in ansible.platform 4.0.0.",
            "4.0.0",
        ),
        "mark_previous_inactive": (
            "The 'mark_previous_inactive' option is deprecated and ignored. It will be removed in ansible.platform 4.0.0.",
            "4.0.0",
        ),
    }

    # The earlier module implementation copied this response field to its flat result when the
    # Gateway API returned it; it is not a round-trip-safe resource input.
    _EXTRA_RETURN_FIELDS = frozenset({"secret"})
