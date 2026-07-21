"""Tests for the standalone communication simulator runner."""

import os

from communication_simulator_test import CommunicationSimulator
from simulator_tests.base_test import BaseSimulatorTest


def test_get_python_path_uses_platform_virtualenv_layout(monkeypatch, tmp_path):
    """The runner must not fall back to system Python when a local venv exists."""
    executable_parts = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")
    expected = tmp_path.joinpath(".pal_venv", *executable_parts)
    expected.parent.mkdir(parents=True)
    expected.touch()
    monkeypatch.chdir(tmp_path)

    simulator = object.__new__(CommunicationSimulator)
    base_test = object.__new__(BaseSimulatorTest)

    assert simulator._get_python_path() == str(expected)
    assert base_test._get_python_path() == str(expected)


def test_mcp_transport_uses_utf8_and_project_server():
    """The official MCP client must launch the local server over UTF-8 stdio."""
    base_test = object.__new__(BaseSimulatorTest)
    base_test.python_path = "python"
    server_params = base_test._get_stdio_server_parameters()

    assert server_params.command == "python"
    assert server_params.args == ["server.py"]
    assert server_params.cwd == os.getcwd()
    assert server_params.encoding == "utf-8"
