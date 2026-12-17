# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for collection packaging exclusions."""

from pathlib import Path

import yaml


def test_secret_bearing_development_files_are_ignored():
    galaxy = yaml.safe_load((Path(__file__).parents[2] / "galaxy.yml").read_text())
    ignored = set(galaxy["build_ignore"])
    assert "tests/integration/integration_config.yml" in ignored
    assert ".env" in ignored
    assert ".venv*" in ignored
