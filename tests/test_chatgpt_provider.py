"""Tests for the ChatGPT provider. None of them starts the Codex CLI or touches the network."""

import json
import os
import subprocess
import sys
import time

import pytest

import providers.chatgpt as chatgpt
from providers.chatgpt import ChatGPTCLIError, ChatGPTModelProvider
from providers.registry import ModelProviderRegistry
from providers.shared import ProviderType
from tools.models import ToolModelCategory


def _events(*events) -> bytes:
    return "\n".join(json.dumps(event) for event in events).encode("utf-8")


def _item(item_type, **fields):
    return {"type": "item.completed", "item": {"type": item_type, **fields}}


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(chatgpt, "resolve_codex_executable", lambda: "codex.exe")
    monkeypatch.setattr("providers.base.time.sleep", lambda _seconds: None)
    return ChatGPTModelProvider()


@pytest.fixture
def codex(monkeypatch):
    """Replace the process start. Returns the list of calls; fill ``results`` with (stdout, stderr, code)."""

    class Fake:
        results = []
        calls = []

        def __call__(self, command, stdin, cwd, timeout):
            self.calls.append({"command": command, "stdin": stdin, "cwd_entries": os.listdir(cwd)})
            stdout, stderr, code = self.results.pop(0)
            return subprocess.CompletedProcess(command, code, stdout, stderr)

    fake = Fake()
    fake.results, fake.calls = [], []
    monkeypatch.setattr(chatgpt, "run_codex", fake)
    return fake


def test_reply_and_usage(provider, codex):
    usage = {"input_tokens": 120, "output_tokens": 5}
    codex.results = [(_events(_item("agent_message", text="OK"), {"type": "turn.completed", "usage": usage}), b"", 0)]

    response = provider.generate_content("привет", "chatgpt/luna", system_prompt="Be brief", thinking_mode="high")

    assert response.content == "OK"
    assert response.model_name == "chatgpt/gpt-6-luna"
    assert response.provider == ProviderType.CHATGPT
    assert response.usage["total_tokens"] == 125
    call = codex.calls[0]
    assert call["stdin"] == "привет".encode()
    assert call["cwd_entries"] == []
    assert "привет" not in " ".join(call["command"])
    assert 'model_reasoning_effort="high"' in call["command"]


def test_command_switches_the_agent_off():
    command = chatgpt.build_command(
        executable="codex.exe", slug="gpt-6-luna", workspace="ws", effort=None, system_prompt='a "b"', image_paths=["x"]
    )

    disabled = {command[i + 1] for i, arg in enumerate(command) if arg == "--disable"}
    assert {"shell_tool", "unified_exec", "view_image", "apps", "plugins"} <= disabled
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert {"--ignore-user-config", "--ignore-rules", "--ephemeral"} <= set(command)
    assert 'forced_login_method="chatgpt"' in command
    assert command[command.index("--image") + 2] != "-"
    assert command[-1] == "-"
    assert not any("dangerously" in arg for arg in command)


def test_reply_is_refused_when_a_tool_ran(provider, codex):
    codex.results = [(_events(_item("command_execution", command="dir"), _item("agent_message", text="x")), b"", 0)]

    with pytest.raises(ChatGPTCLIError, match="command_execution"):
        provider.generate_content("q", "chatgpt/luna")


@pytest.mark.parametrize(
    "message, expected, calls",
    [
        ("You hit your usage limit", "usage limit", 1),
        ("401 Unauthorized", "codex login", 1),
        ("stream disconnected", "stream disconnected", 2),
    ],
)
def test_failures(provider, codex, message, expected, calls):
    codex.results = [(_events({"type": "error", "message": message}), b"", 1)] * 2

    with pytest.raises(ChatGPTCLIError, match=expected):
        provider.generate_content("q", "chatgpt/luna")
    assert len(codex.calls) == calls


def test_child_environment_has_no_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("SOME_TOKEN", "secret")

    child = chatgpt.child_environment()

    assert "secret" not in child.values()
    assert "PATH" in {name.upper() for name in child}


@pytest.mark.skipif(os.name != "nt", reason="Windows launchers")
@pytest.mark.parametrize("name, refused", [("codex.cmd", True), ("codex.bat", True), ("codex.exe", False)])
def test_script_launcher_is_refused(monkeypatch, tmp_path, name, refused):
    launcher = tmp_path / name
    launcher.write_text("")
    monkeypatch.setenv("CHATGPT_CODEX_COMMAND", str(launcher))

    if refused:
        with pytest.raises(ChatGPTCLIError, match="script launcher"):
            chatgpt.resolve_codex_executable()
    else:
        assert chatgpt.resolve_codex_executable().lower() == str(launcher).lower()


def test_timeout_kills_the_child_processes_too(tmp_path):
    beat = tmp_path / "beat"
    grandchild = f"import time\nwhile True:\n open({str(beat)!r}, 'a').write('x'); time.sleep(0.05)"
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {grandchild!r}])"

    with pytest.raises(subprocess.TimeoutExpired):
        chatgpt.run_codex([sys.executable, "-c", parent], None, str(tmp_path), 3)

    time.sleep(0.5)
    size = beat.stat().st_size
    time.sleep(0.5)
    assert size > 0
    assert beat.stat().st_size == size


def test_children_end_when_the_parent_is_killed(tmp_path):
    beat = tmp_path / "beat"
    child = f"import time\nwhile True:\n open({str(beat)!r}, 'a').write('x'); time.sleep(0.05)"
    parent = (
        "import sys; from providers.chatgpt import run_codex; "
        f"run_codex([sys.executable, '-c', {child!r}], None, None, 60)"
    )
    process = subprocess.Popen([sys.executable, "-c", parent], cwd=os.getcwd())
    try:
        deadline = time.monotonic() + 20
        while not beat.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert beat.exists()
    finally:
        process.kill()
        process.wait()

    time.sleep(0.5)
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size


@pytest.mark.skipif(os.name != "nt", reason="Windows searches the current folder")
def test_codex_from_the_current_folder_is_refused(monkeypatch, tmp_path):
    (tmp_path / "codex.exe").write_text("")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CHATGPT_CODEX_COMMAND", r".\codex.exe")

    with pytest.raises(ChatGPTCLIError, match="current folder"):
        chatgpt.resolve_codex_executable()


def test_line_separator_inside_a_reply_does_not_break_the_events():
    tool = json.dumps(_item("command_execution", command="a\u2028b"), ensure_ascii=False)
    reply = json.dumps(_item("agent_message", text="a\u2028b"), ensure_ascii=False)

    result = chatgpt.parse_codex_events(f"{tool}\n{reply}")

    assert result["tool_items"] == ["command_execution"]
    assert result["message"] == "a\u2028b"


@pytest.mark.parametrize("exit_code", [0, 1])
def test_partial_reply_of_a_failed_turn_is_an_error(provider, codex, exit_code):
    failed = {"type": "turn.failed", "error": {"message": "You hit your usage limit"}}
    codex.results = [(_events(_item("agent_message", text="Let me look"), failed), b"", exit_code)]

    with pytest.raises(ChatGPTCLIError, match="usage limit"):
        provider.generate_content("q", "chatgpt/luna")


def test_reply_without_the_end_of_the_turn_is_an_error(provider, codex):
    codex.results = [(_events(_item("agent_message", text="Let me look")), b"", 0)]

    with pytest.raises(ChatGPTCLIError):
        provider.generate_content("q", "chatgpt/luna")


def test_empty_answer_does_not_expose_an_earlier_message(provider, codex):
    items = [_item("agent_message", text="Let me check"), _item("agent_message", text="")]
    codex.results = [(_events(*items, {"type": "turn.completed"}), b"", 0)]

    with pytest.raises(ChatGPTCLIError, match="no reply"):
        provider.generate_content("q", "chatgpt/luna")


def test_bad_image_is_an_error(provider, codex):
    with pytest.raises(ValueError):
        provider.generate_content("q", "chatgpt/luna", images=["no-such-file.png"])
    assert codex.calls == []


def test_catalogue_and_model_choice(provider):
    models = provider.get_all_model_capabilities()

    assert set(models) == {
        "chatgpt/gpt-6.3-astra",
        "chatgpt/gpt-6.2-sol",
        "chatgpt/gpt-6.1-terra",
        "chatgpt/gpt-6-luna",
    }
    assert provider.get_preferred_model(ToolModelCategory.EXTENDED_REASONING, list(models)) == "chatgpt/gpt-6.3-astra"
    assert provider.get_preferred_model(ToolModelCategory.FAST_RESPONSE, list(models)) == "chatgpt/gpt-6-luna"
    assert provider.validate_model_name("gpt-6.2-sol") is False


@pytest.mark.parametrize("mode, effort", [("minimal", "low"), ("max", "max"), (None, "medium"), ("odd", "medium")])
def test_effort(mode, effort):
    assert chatgpt.resolve_effort(mode, ["low", "medium", "high", "xhigh", "max"]) == effort


def test_registry_creates_the_provider_without_a_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    ModelProviderRegistry.register_provider(ProviderType.CHATGPT, ChatGPTModelProvider)
    try:
        assert isinstance(ModelProviderRegistry.get_provider_for_model("chatgpt/astra"), ChatGPTModelProvider)
    finally:
        ModelProviderRegistry.unregister_provider(ProviderType.CHATGPT)
