# -*- coding: utf-8 -*-

# Copyright: (c) 2024, Martin Slemr <@slemrmartin>
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type


class ModuleDocFragment(object):
    # Ansible Galaxy documentation fragment
    DOCUMENTATION = r"""
options:
    state:
      description:
        - Desired state of a Gateway resource with an explicit enforced-state capability.
        - On update, C(present) preserves omitted options.
        - C(enforced) applies the defaults and reset rules supported by the resource.
      choices: ["present", "absent", "exists", "enforced"]
      default: "present"
      type: str
"""
