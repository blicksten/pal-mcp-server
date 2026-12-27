"""ChatGPT-plan models used as plain single-turn models through the Codex CLI.

The Codex CLI signs in with a ChatGPT plan (``codex login``), so no API key is needed. This provider runs
``codex exec`` once per request with everything that makes Codex an agent switched off: the user's Codex
config (MCP servers) is not loaded, the tools are disabled, the sandbox is read-only, the working directory
is an empty temp dir and no session is saved.

Adapted from https://github.com/rpeck/pal-mcp-server (Apache 2.0), with a stricter process start.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:
    from tools.models import ToolModelCategory

from utils.env import get_env
from utils.image_utils import validate_image

from .base import ModelProvider
from .registries.chatgpt import ChatGPTModelRegistry
from .registry_provider_mixin import RegistryBackedProviderMixin
from .shared import ModelCapabilities, ModelResponse, ProviderType

logger = logging.getLogger(__name__)

MODEL_PREFIX = "chatgpt/"
# The maximum of PAL's expert analysis limit. A call that PAL gives up on earlier runs on until this limit.
DEFAULT_TIMEOUT_SECONDS = 600

_MODEL_ONLY_NOTE = (
    "You are being called as a plain language model by another application. Everything you need is in "
    "the user message. Answer it directly in one reply. Do not run commands, read files or use tools."
)

# The read-only sandbox does not stop reads, so a prompt injection in reviewed code could make the model
# open local files. Switch the tools off instead of only asking the model not to use them.
_DISABLED_FEATURES = (
    "shell_tool",
    "unified_exec",
    "view_image",
    "apps",
    "plugins",
    "remote_plugin",
    "multi_agent",
    "browser_use",
    "computer_use",
    "image_generation",
)
# Harmless items (todo_list is the model's own plan). Any other item means that a tool ran: refuse the reply.
_MODEL_ONLY_ITEMS = {"agent_message", "reasoning", "error", "todo_list"}

# Codex gets only these variables, so no API key or other secret of the PAL process reaches it.
_CHILD_ENV_NAMES = {
    "APPDATA",
    "CODEX_HOME",
    "COMSPEC",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "LANG",
    "LOCALAPPDATA",
    "NO_PROXY",
    "PATH",
    "PATHEXT",
    "PROGRAMDATA",
    "SSL_CERT_FILE",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USERPROFILE",
    "WINDIR",
}

_TRANSIENT_ERROR_MARKERS = ("stream disconnected", "connection", "network", "temporarily unavailable", "502", "503")
_AUTH_ERROR_MARKERS = ("401", "unauthorized", "not logged in", "codex login", "please log in")

_IMAGE_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


class ChatGPTCLIError(RuntimeError):
    """A ``codex`` run that failed, with whether trying again could help."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class ChatGPTModelProvider(RegistryBackedProviderMixin, ModelProvider):
    """Single-turn calls to ChatGPT-plan models through ``codex exec``."""

    FRIENDLY_NAME = "ChatGPT"
    REGISTRY_CLASS = ChatGPTModelRegistry
    MODEL_CAPABILITIES: ClassVar[dict[str, ModelCapabilities]] = {}

    def __init__(self, api_key: str = "", **kwargs):
        """Initialize the provider. ``api_key`` is unused: Codex authenticates with its own login."""
        self._ensure_registry()
        super().__init__(api_key, **kwargs)
        self._timeout_seconds = _timeout_seconds()
        self._invalidate_capability_cache()

    def get_provider_type(self) -> ProviderType:
        return ProviderType.CHATGPT

    def generate_content(
        self,
        prompt: str,
        model_name: str,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_output_tokens: int | None = None,
        thinking_mode: str | None = None,
        images: list[str] | None = None,
        **kwargs,
    ) -> ModelResponse:
        """Run one ``codex exec`` turn and return its final message.

        ``temperature`` and ``max_output_tokens`` cannot be set through the Codex CLI and are ignored.
        """
        capabilities = self.get_capabilities(model_name)
        resolved_model_name = self._resolve_model_name(model_name)
        effort = resolve_effort(thinking_mode, capabilities.effort_levels)
        executable = resolve_codex_executable()

        with tempfile.TemporaryDirectory(prefix="pal-chatgpt-", ignore_cleanup_errors=True) as workdir:
            # Codex treats --cd as its workspace. Keep it empty: images live in a sibling folder.
            workspace = Path(workdir) / "workspace"
            workspace.mkdir()
            command = build_command(
                executable=executable,
                slug=resolved_model_name.removeprefix(MODEL_PREFIX),
                workspace=str(workspace),
                effort=effort,
                system_prompt=system_prompt,
                image_paths=_write_images(images or [], Path(workdir), capabilities.max_image_size_mb),
            )
            return self._run_with_retries(
                operation=lambda: self._run_once(command, prompt, str(workspace), resolved_model_name, effort),
                max_attempts=2,
                delays=[2],
                log_prefix=f"ChatGPT via Codex CLI ({resolved_model_name})",
            )

    def _run_once(
        self, command: list[str], prompt: str, workspace: str, model_name: str, effort: str | None
    ) -> ModelResponse:
        try:
            completed = run_codex(command, prompt.encode("utf-8"), workspace, self._timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            raise ChatGPTCLIError(
                f"Codex CLI did not answer within {self._timeout_seconds}s (set CHATGPT_TIMEOUT_SECONDS to change it)"
            ) from exc
        except OSError as exc:
            raise ChatGPTCLIError(f"Could not start the Codex CLI ({command[0]}): {exc}") from exc

        result = parse_codex_events(completed.stdout.decode("utf-8", errors="replace"))
        if result["tool_items"]:
            raise ChatGPTCLIError(f"Codex used tools although they are disabled: {', '.join(result['tool_items'])}")
        if result["message"] is None or not result["turn_completed"] or completed.returncode != 0:
            stderr = completed.stderr.decode("utf-8", errors="replace")
            raise _classify_failure(completed.returncode, result["errors"], stderr)

        return ModelResponse(
            content=result["message"],
            usage=_usage_from_codex(result["usage"]),
            model_name=model_name,
            friendly_name=self.FRIENDLY_NAME,
            provider=ProviderType.CHATGPT,
            metadata={"reasoning_effort": effort, "finish_reason": "stop"},
        )

    def _is_error_retryable(self, error: Exception) -> bool:
        return isinstance(error, ChatGPTCLIError) and error.retryable

    def get_preferred_model(self, category: ToolModelCategory, allowed_models: list[str]) -> str | None:
        """Pick a model for a tool category: the fast tier for quick answers, else the highest scored."""
        from tools.models import ToolModelCategory

        ranked = [name for name, _ in self.get_capabilities_by_rank() if name in allowed_models]
        if not ranked:
            return None
        return ranked[-1] if category == ToolModelCategory.FAST_RESPONSE else ranked[0]


def resolve_effort(thinking_mode: str | None, levels: list[str] | None) -> str | None:
    """Map PAL's thinking mode to an effort level of the model (``levels`` go from least to most)."""
    if not levels:
        return None
    if thinking_mode in levels:
        return thinking_mode
    return levels[0] if thinking_mode == "minimal" else "medium"


def resolve_codex_executable() -> str:
    """Return the Codex binary, or raise. Script launchers are refused on Windows.

    A ``.cmd`` launcher passes the arguments through cmd.exe, which runs text such as ``" & command`` from them.
    """
    command = get_env("CHATGPT_CODEX_COMMAND") or "codex"
    resolved = shutil.which(command)
    if resolved is None:
        raise ChatGPTCLIError(f"The Codex CLI ('{command}') was not found. Set CHATGPT_CODEX_COMMAND to its full path.")
    if not os.path.isabs(resolved):
        # Windows searches the current folder first, so a reviewed repository could supply its own codex.exe
        raise ChatGPTCLIError(f"'{resolved}' is in the current folder. Set CHATGPT_CODEX_COMMAND to a full path.")
    if os.name == "nt" and Path(resolved).suffix.lower() != ".exe":
        raise ChatGPTCLIError(f"'{resolved}' is a script launcher. Set CHATGPT_CODEX_COMMAND to the path of codex.exe.")
    return resolved


def build_command(
    *,
    executable: str,
    slug: str,
    workspace: str,
    effort: str | None,
    system_prompt: str | None,
    image_paths: list[str],
) -> list[str]:
    """Return the ``codex exec`` argument list for one model-only turn (the prompt goes on stdin)."""
    instructions = f"{_MODEL_ONLY_NOTE}\n\n{system_prompt}" if system_prompt else _MODEL_ONLY_NOTE
    command = [executable, "exec", "--json", "--ephemeral", "--skip-git-repo-check"]
    command += ["--ignore-user-config", "--ignore-rules", "--sandbox", "read-only"]
    command += ["--cd", workspace, "--model", slug]
    for feature in _DISABLED_FEATURES:
        command += ["--disable", feature]
    # --image takes several values, so another flag must follow it, not the final "-".
    for path in image_paths:
        command += ["--image", path]
    command += ["--config", 'forced_login_method="chatgpt"', "--config", 'web_search="disabled"']
    command += ["--config", f"developer_instructions={_toml_string(instructions)}"]
    if effort:
        command += ["--config", f"model_reasoning_effort={_toml_string(effort)}"]
    command.append("-")
    return command


def run_codex(
    command: list[str], stdin: bytes | None, cwd: str | None, timeout: float
) -> subprocess.CompletedProcess[bytes]:
    """Run Codex like ``subprocess.run``, but kill its child processes too when the time is up."""
    options: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    )
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=child_environment(),
        **options,
    ) as process:
        kill_tree = _tree_killer(process)
        try:
            stdout, stderr = process.communicate(stdin, timeout=timeout)
        finally:
            # Before the pipes close: a child process that holds them would block the close forever.
            kill_tree()
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _tree_killer(process: subprocess.Popen) -> Callable[[], None]:
    """Return a function that ends ``process`` and everything it started."""
    if os.name == "nt":
        import win32job  # pywin32 comes with the mcp package on Windows

        job = win32job.CreateJobObject(None, "")
        # Codex ends with PAL too, because Windows closes the job handle of a killed process
        limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
        try:
            win32job.AssignProcessToJobObject(job, int(process._handle))
        except win32job.error:
            if process.poll() is None:  # a process that has already ended needs no job
                process.kill()
                raise
        return lambda: win32job.TerminateJobObject(job, 1)

    def kill_group() -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    return kill_group


def child_environment() -> dict[str, str]:
    """Return the variables that Codex may see."""
    return {name: value for name, value in os.environ.items() if name.upper() in _CHILD_ENV_NAMES}


def codex_login_problem() -> str | None:
    """Return why Codex cannot serve ChatGPT models, or None. Reads the local login, calls no model."""
    try:
        status = run_codex([resolve_codex_executable(), "login", "status"], None, None, 15)
    except Exception as exc:  # noqa: BLE001 - a Codex problem must not stop PAL and its other providers
        return str(exc)
    output = (status.stdout + status.stderr).decode("utf-8", errors="replace").lower()
    if status.returncode != 0 or "logged in using chatgpt" not in output:
        return "the Codex CLI is not signed in with ChatGPT (run `codex login`)"
    return None


def parse_codex_events(stdout: str) -> dict[str, Any]:
    """Pull the final reply, usage, errors and used tools out of ``codex exec --json`` output."""
    message: str | None = None
    usage: dict[str, Any] | None = None
    turn_completed = False
    errors: list[str] = []
    tool_items: list[str] = []
    for line in stdout.split("\n"):  # splitlines() would also split at U+2028 inside a JSON string
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type in ("item.started", "item.completed"):
            item = event.get("item") or {}
            item_type = str(item.get("type"))
            if item_type not in _MODEL_ONLY_ITEMS:
                tool_items.append(item_type)
            elif item_type == "agent_message" and event_type == "item.completed":
                message = (item.get("text") or "").strip() or None  # the last message is the answer
        elif event_type == "turn.completed":
            turn_completed = True
            usage = event.get("usage")
        elif event_type == "error":
            errors.append(str(event.get("message")))
        elif event_type == "turn.failed":
            errors.append(str((event.get("error") or {}).get("message")))
    return {
        "message": message,
        "usage": usage,
        "turn_completed": turn_completed,
        "errors": errors,
        "tool_items": tool_items,
    }


def _classify_failure(returncode: int, errors: list[str], stderr: str) -> ChatGPTCLIError:
    detail = "; ".join(errors) or " | ".join(stderr.strip().splitlines()[-3:]) or "no reply and no error message"
    lowered = detail.lower()
    if any(marker in lowered for marker in ("usage limit", "rate limit", "429")):
        return ChatGPTCLIError(f"ChatGPT plan usage limit reached: {detail}")
    if any(marker in lowered for marker in _AUTH_ERROR_MARKERS):
        return ChatGPTCLIError(f"Codex CLI is not signed in to ChatGPT (run `codex login`): {detail}")
    retryable = any(marker in lowered for marker in _TRANSIENT_ERROR_MARKERS)
    return ChatGPTCLIError(f"Codex CLI failed (exit status {returncode}): {detail}", retryable=retryable)


def _usage_from_codex(usage: dict[str, Any] | None) -> dict[str, int]:
    if not usage:
        return {}
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
    }


def _write_images(images: list[str], directory: Path, max_size_mb: float) -> list[str]:
    """Validate each image (path or data URL) and copy it to a temp file that Codex can attach."""
    paths: list[str] = []
    for index, image in enumerate(images, start=1):
        data, mime_type = validate_image(image, max_size_mb)
        path = directory / f"image-{index}{_IMAGE_EXTENSIONS.get(mime_type, '.png')}"
        path.write_bytes(data)
        paths.append(str(path))
    return paths


def _toml_string(value: str) -> str:
    """Quote ``value`` as a TOML basic string. JSON escapes are valid TOML; non-ASCII stays literal."""
    return json.dumps(value, ensure_ascii=False)


def _timeout_seconds() -> int:
    raw = get_env("CHATGPT_TIMEOUT_SECONDS") or ""
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    if raw:
        logger.warning("CHATGPT_TIMEOUT_SECONDS=%r is not valid; using %ss", raw, DEFAULT_TIMEOUT_SECONDS)
    return DEFAULT_TIMEOUT_SECONDS
