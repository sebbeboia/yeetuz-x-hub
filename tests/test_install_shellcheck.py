"""Task 10: dev-host provisioning checks.

These run on the *development* host (the Raspberry Pi is not available yet):
they lint/parse the shell scripts and assert the static invariants of the
systemd unit and the DSI snippet. On-Pi behaviour (Plymouth splash, DSI touch,
device hot-plug, kiosk) is a manual checklist in ``README.md`` run after deploy.

Shell linting prefers ``shellcheck``; if it is not installed on this host we
fall back to ``bash -n`` (a syntax parse) so a missing tool never hard-fails the
suite, and the shellcheck-specific coverage is reported as skipped.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PROVISION = REPO / "provision"
SCRIPTS = [
    PROVISION / "install.sh",
    PROVISION / "kiosk.sh",
    REPO / "deploy.sh",
    REPO / "sd-deploy.sh",
]


def test_shell_scripts_exist():
    for script in SCRIPTS:
        assert script.is_file(), f"missing provisioning script: {script}"


@pytest.mark.skipif(
    shutil.which("shellcheck") is None,
    reason="shellcheck not installed on this host; see test_shell_scripts_parse "
    "for the bash -n fallback",
)
def test_shell_scripts_shellcheck_clean():
    """shellcheck must exit 0 on both scripts when the tool is available."""
    result = subprocess.run(
        ["shellcheck", *[str(s) for s in SCRIPTS]],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "shellcheck reported issues:\n" + result.stdout + result.stderr
    )


def test_shell_scripts_parse():
    """Fallback (always runs): both scripts must parse under ``bash -n``.

    This is weaker than shellcheck but guarantees the scripts are at least
    syntactically valid even on a host without shellcheck installed.
    """
    bash = shutil.which("bash")
    assert bash is not None, "bash is required to parse the provisioning scripts"
    for script in SCRIPTS:
        result = subprocess.run(
            [bash, "-n", str(script)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"bash -n failed for {script}:\n{result.stdout}{result.stderr}"
        )


def test_service_unit_invariants():
    unit = PROVISION / "yeetuz-x-hub.service"
    assert unit.is_file(), f"missing systemd unit: {unit}"
    text = unit.read_text(encoding="utf-8")

    exec_lines = [ln for ln in text.splitlines() if ln.strip().startswith("ExecStart=")]
    assert exec_lines, "systemd unit has no ExecStart="
    assert any(
        "serve.py" in ln for ln in exec_lines
    ), "ExecStart= must run backend/serve.py"
    assert "WantedBy=graphical.target" in text, (
        "unit must be WantedBy=graphical.target"
    )


def test_config_dsi_snippet():
    snippet = PROVISION / "config-dsi.snippet"
    assert snippet.is_file(), f"missing DSI snippet: {snippet}"
    text = snippet.read_text(encoding="utf-8").lower()
    assert "confirm" in text and "model" in text, (
        "config-dsi.snippet must prominently tell the user to confirm the "
        "overlay for their panel model"
    )
