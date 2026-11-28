"""RTSP without a login is reported (rtsp.py: rtsp_without_login).

rtsp.py needs a Home Assistant installation to import, so the function is taken
from its source and run on its own: it uses nothing but its arguments.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus"


@pytest.fixture(scope="module")
def without_login():
    tree = ast.parse((_BASE / "rtsp.py").read_text(encoding="utf-8"))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "rtsp_without_login")
    scope: dict = {}
    exec(compile(ast.Module(body=[func], type_ignores=[]), "rtsp.py", "exec"), scope)  # noqa: S102
    return scope["rtsp_without_login"]


@pytest.mark.parametrize(
    ("mode", "username", "expected"),
    [
        ("off", "", False),          # no server, nothing to protect
        ("off", None, False),
        ("trigger", "", True),
        ("always", "", True),
        ("trigger", None, True),
        ("trigger", "   ", True),    # blanks are not a user name
        ("trigger", "nvr", False),
        ("always", "nvr", False),
    ],
)
def test_rtsp_without_login(without_login, mode, username, expected):
    assert without_login(mode, username) is expected


def test_checked_at_setup_and_on_mode_change():
    source = (_BASE / "rtsp.py").read_text(encoding="utf-8")
    assert source.count("self._check_login()") == 2
    assert 'translation_key="rtsp_no_login"' in source


@pytest.mark.parametrize("name", ["strings.json", "translations/en.json"])
def test_issue_text_exists(name):
    data = json.loads((_BASE / name).read_text(encoding="utf-8"))
    issue = data["issues"]["rtsp_no_login"]
    assert issue["title"] and "{port}" in issue["description"]
    assert "any device on your network" in data["options"]["step"]["rtsp"]["data_description"]["rtsp_username"]
