# -*- coding: utf-8 -*-

# Copyright: (c) 2026, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type


class ModuleDocFragment(object):
    # Ansible Galaxy documentation fragment
    DOCUMENTATION = r"""
options:
    state:
      description:
        - Desired state of the resource.
        - On update, C(present) preserves omitted options.
      choices: ["present", "absent", "exists"]
      default: "present"
      type: str
"""
