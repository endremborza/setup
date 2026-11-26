"""Backends as a tagged union; capability-checked resolution from profiles.

A caller declares a Need; `resolve` picks the profile bound to the tool (or an
explicitly named one), builds the backend, and refuses loudly when the backend
cannot serve the need — the mismatch surfaces before any tokens are spent.
"""

from dataclasses import dataclass, field
from typing import Annotated, Any

from protocli import Complete

from . import _account, _profiles

# one vocabulary, interpreted per backend: anthropic takes it as `output_config.effort`
# under adaptive thinking, gemini as a thinking budget (x4 ladder), the claude CLI as
# `--effort`; openai endpoints refuse it.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
GEMINI_BUDGETS = dict(zip(EFFORTS, (1024, 4096, 16384, 24576, 32768)))

# advisory, not enforced: the backend validates and names the valid set itself
Effort = Annotated[str, Complete(EFFORTS)]
LOGIN = "login"
_AUTHS = (LOGIN, "env")
_TIMEOUT = 300
PERMISSION_MODES = (
    "acceptEdits",
    "auto",
    "bypassPermissions",
    "manual",
    "dontAsk",
    "plan",
)


@dataclass(frozen=True)
class Need:
    schema: bool = False
    tools: tuple[str, ...] = ()
    effort: str = ""  # "" = the backend's default, no thinking config passed
    timeout: int = _TIMEOUT
    # "" = MOAC_ACCOUNT, then the configured default; ANY = the first in order with usage left
    account: str = ""
    # cli: customizations off, Claude Code's prompt replaced; openai and api carry nothing else
    isolated: bool = False
    # pictures sent with the prompt
    images: bool = False
    # speech in, text out: only a speech backend serves it, and a speech backend serves nothing else
    audio: bool = False


@dataclass(frozen=True)
class Openai:
    """OpenAI-compatible chat-completions endpoint — llama-server, vLLM, or a tunneled remote."""

    url: str
    model: str = ""
    timeout: int = _TIMEOUT
    # the profile and tool key `resolve` built it for, which the ledger records
    profile: str = field(default="", compare=False)
    tool: str = field(default="", compare=False)


@dataclass(frozen=True)
class Api:
    """Direct SDK call with an API key; provider inferred from the model prefix."""

    model: str
    effort: str = ""
    timeout: int = _TIMEOUT
    # the profile and tool key `resolve` built it for, which the ledger records
    profile: str = field(default="", compare=False)
    tool: str = field(default="", compare=False)


@dataclass(frozen=True)
class Cli:
    """`claude -p` subprocess; login auth is the claude command's own claude.ai credentials."""

    model: str
    # env keeps ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in the environment
    auth: str = LOGIN
    tools: tuple[str, ...] = ()
    effort: str = ""
    timeout: int = _TIMEOUT
    # "" leaves the claude command's own default; launch() forces auto when unattended
    permission_mode: str = ""
    account: str = ""
    # safe mode, no session kept, `system` in place of Claude Code's own prompt
    isolated: bool = False
    # the profile and tool key `resolve` built it for, which the ledger records
    profile: str = field(default="", compare=False)
    tool: str = field(default="", compare=False)


@dataclass(frozen=True)
class Speech:
    """OpenAI-compatible speech-to-text endpoint (`/v1/audio/transcriptions`) that takes no
    key: a whisper server on this machine, or a tunneled remote."""

    url: str
    model: str = ""
    timeout: int = _TIMEOUT
    # the profile and tool key `resolve` built it for, which the ledger records
    profile: str = field(default="", compare=False)
    tool: str = field(default="", compare=False)


Backend = Openai | Api | Cli | Speech
SPEECH = "speech"


def resolve(tool: str, need: Need, profile: str = "") -> Backend:
    name = profile or _profiles.for_tool(tool)
    # an unrecognized name is a bare model for the claude CLI, so ad-hoc model ids keep working
    spec: dict[str, Any] = _profiles.profiles().get(
        name, {"kind": "cli", "model": name}
    )
    kind = spec.get("kind")
    effort = need.effort or str(spec.get("effort", ""))
    if effort and effort not in EFFORTS:
        raise SystemExit(
            f"profile '{name}': invalid effort '{effort}' (one of: {', '.join(EFFORTS)})"
        )
    # profile timeout (deployment knowledge) beats the caller's workload default; an
    # explicit --timeout is applied by the caller on the resolved backend
    timeout = int(spec.get("timeout", need.timeout))

    def refuse(what: str) -> SystemExit:
        return SystemExit(f"profile '{name}' ({kind}) cannot serve '{tool}': {what}")

    if need.audio and kind != SPEECH:
        raise refuse("no audio input (a speech profile transcribes)")
    if kind == SPEECH and not need.audio:
        raise refuse("a speech profile only transcribes audio")
    if need.account and kind != "cli":
        raise refuse(f"no accounts ({need.account} requested)")
    if need.images and kind == "api":
        raise refuse("no image input on an api backend")
    if need.tools and kind != "cli":
        raise refuse(f"no repo tool access ({', '.join(need.tools)} requested)")
    if kind in ("openai", SPEECH):
        if effort:
            raise refuse(f"no effort control on an {kind} endpoint")
        url = spec.get("url")
        if not url:
            raise SystemExit(f"profile '{name}': {kind} backend needs a url")
        return (Speech if kind == SPEECH else Openai)(
            url=url,
            model=spec.get("model", ""),
            timeout=timeout,
            profile=name,
            tool=tool,
        )
    if kind == "api":
        if need.schema:
            raise refuse("schema output not implemented for api backends")
        model = spec.get("model")
        if not model:
            raise SystemExit(f"profile '{name}': api backend needs a model")
        return Api(model=model, effort=effort, timeout=timeout, profile=name, tool=tool)
    if kind == "cli":
        auth = spec.get("auth", LOGIN)
        if auth not in _AUTHS:
            raise SystemExit(
                f"profile '{name}': invalid auth '{auth}' (one of: {', '.join(_AUTHS)})"
            )
        mode = str(spec.get("permission_mode", ""))
        if mode and mode not in PERMISSION_MODES:
            raise SystemExit(
                f"profile '{name}': invalid permission_mode '{mode}' "
                f"(one of: {', '.join(PERMISSION_MODES)})"
            )
        if need.account != _account.ANY:
            _account.get(need.account)
        return Cli(
            model=spec.get("model", name),
            auth=auth,
            tools=need.tools,
            effort=effort,
            timeout=timeout,
            permission_mode=mode,
            account=need.account,
            isolated=need.isolated,
            profile=name,
            tool=tool,
        )
    raise SystemExit(f"profile '{name}': unknown backend kind '{kind}'")
