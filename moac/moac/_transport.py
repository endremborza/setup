"""One `send` per backend kind, plus provider model listing and the cli launcher.

`system` and `user` are separate roles on openai/api transports; the cli
transport concatenates them into the single `-p` prompt, unless the backend is
isolated, where `system` replaces Claude Code's own system prompt. A `Reply`
carries the parsed object under a schema (each backend using its own mechanism:
response_format, --json-schema), the reply text without one, and the call's usage.

`launch` is the other cli shape: a session with inherited stdio (interactive, or
`-p` streaming to the terminal / a stream-json log) — what a shell shortcut or an
unattended queue starts, as opposed to the captured call `send` makes.

`supervise` is the one child-process runner under both: a timeout that kills the
whole process group, and a launcher signal (SIGTERM, SIGHUP, Ctrl-C) that takes the
child down before the launcher exits.
"""

import base64
import contextlib
import dataclasses
import datetime
import mimetypes
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import IO, Any

from . import _account, _ledger, _stream
from . import usage as _usage
from ._backend import GEMINI_BUDGETS, LOGIN, Api, Backend, Cli, Openai, Speech

# the outcome subtype of a run `supervise` had to kill
TIMEOUT = "timeout"

# thinking tokens count against max_tokens, so a caller's reply budget is only a floor
_THINKING_FLOOR = 16000
_LIST_TIMEOUT = 30


@dataclass(frozen=True)
class Usage:
    """What one call consumed. `model` is the id that answered, as the backend reports it;
    `usd` is the CLI's notional cost on a subscription login, None where nothing prices it."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    usd: float | None = None
    seconds: float = 0.0


@dataclass(frozen=True)
class Reply:
    value: str | dict
    usage: Usage


@dataclass(frozen=True)
class Segment:
    """A stretch of speech, in seconds from the start of the audio sent; `speaker` only from a
    diarized call."""

    start: float
    end: float
    text: str
    speaker: str = ""


@dataclass(frozen=True)
class Transcript:
    segments: tuple[Segment, ...]
    language: str
    usage: Usage


def _ledgered(
    backend: Backend, start: float, usage: Usage, error: str = "", **fields: Any
) -> Usage:
    """`usage` with the call's seconds since `start`, after writing its ledger row."""
    usage = dataclasses.replace(usage, seconds=round(time.monotonic() - start, 3))
    _ledger.record(
        {
            "at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "tool": backend.tool,
            "profile": backend.profile,
            "kind": type(backend).__name__.lower(),
            **dataclasses.asdict(usage),
            **fields,
            **({"error": error[:200]} if error else {}),
        }
    )
    return usage


def send(
    backend: Backend,
    system: str,
    user: str,
    *,
    schema: dict | None = None,
    max_tokens: int = 1024,
    temperature: float = 1.0,
    cwd: str | None = None,
    images: Sequence[str | os.PathLike[str]] = (),
) -> Reply:
    """One captured call, written to the ledger whether it answered or failed. `images` are
    picture files sent with the prompt, which an openai endpoint and the claude CLI take."""
    if isinstance(backend, Speech):
        raise SystemExit(
            f"profile '{backend.profile}' is a speech profile: moac.transcribe"
        )
    if isinstance(backend, Cli) and backend.account == _account.ANY:
        return _send_any(
            backend,
            system,
            user,
            schema=schema,
            max_tokens=max_tokens,
            temperature=temperature,
            cwd=cwd,
            images=images,
        )
    start = time.monotonic()

    def ledger(usage: Usage, error: str = "") -> Usage:
        return _ledgered(
            backend,
            start,
            usage,
            error,
            schema=schema is not None,
            images=len(images),
            cwd=cwd or os.getcwd(),
        )

    try:
        if isinstance(backend, Openai):
            value, usage = _send_openai(
                backend, system, user, schema, max_tokens, temperature, images
            )
        elif isinstance(backend, Api):
            if images:
                raise SystemExit("image input not implemented for api backends")
            if schema is not None:
                raise SystemExit("schema output not implemented for api backends")
            value, usage = _send_api(backend, system, user, max_tokens, temperature)
        else:
            value, usage = _send_cli(backend, system, user, schema, cwd, images)
    except SystemExit as e:
        ledger(Usage(model=backend.model), str(e))
        raise
    return Reply(value, ledger(usage))


# how long an account stays skipped when the cli said it hit a limit but no window reads full
_RECHECK = datetime.timedelta(minutes=10)


def _send_any(backend: Cli, system: str, user: str, **options: Any) -> Reply:
    """`send` on the first account in `_account.order()` that has usage left for the model. A
    call a usage limit stops marks its account for the model until the latest full window
    applying to it resets, else for `_RECHECK`, and the next account is tried; each attempt has
    its ledger row."""
    stopped: list[str] = []
    for name in _account.order():
        until = _account.limited(name, backend.model)
        if until is None:
            try:
                return send(
                    dataclasses.replace(backend, account=name), system, user, **options
                )
            except SystemExit as e:
                if not _usage.LIMIT_HINT.search(str(e)):
                    raise
            until = _reset(name, backend.model)
            _account.limit(name, backend.model, until)
        stopped.append(f"{name} until {until.astimezone():%a %H:%M}")
    raise SystemExit("every account is at a usage limit: " + ", ".join(stopped))


def _reset(account: str, model: str) -> datetime.datetime:
    """When the latest full window applying to `model` resets; `_RECHECK` from now when none
    reads full or the account's usage cannot be read."""
    import requests

    try:
        windows = _usage.windows(_account.get(account).credentials)
    except (requests.RequestException, OSError, SystemExit) as e:
        print(f"moac: usage of '{account}' unread ({e})", file=sys.stderr)
        windows = []
    full = [
        w.resets_at
        for w in windows
        if w.resets_at and w.percent >= 100 and _usage.applies(w, model)
    ]
    return max(full, default=datetime.datetime.now(datetime.UTC) + _RECHECK)


def transcribe(
    backend: Speech,
    audio: bytes,
    *,
    filename: str = "audio.wav",
    language: str = "",
    prompt: str = "",
    diarize: bool = False,
    speakers: Sequence[tuple[str, str | os.PathLike[str]]] = (),
) -> Transcript:
    """One captured speech-to-text call over `audio` (a whole file's bytes, any format the
    endpoint decodes), ledgered like `send` with the audio's length; `language` empty lets the
    model detect it, `prompt` biases its spelling of names and rare words. `diarize` asks who
    spoke each segment (OpenAI's `diarized_json`): a voice matching one of `speakers`, pairs of
    a name and a short clip file of that voice (a name may come with several), is given that
    name, any other a letter."""
    if speakers and not diarize:
        raise ValueError("speakers name the voices of a diarized call")
    start = time.monotonic()
    fields = [
        ("model", backend.model),
        ("language", language),
        ("prompt", prompt),
        ("response_format", "diarized_json" if diarize else "verbose_json"),
        ("chunking_strategy", "auto" if diarize else ""),
    ]
    for name, clip in speakers:
        kind, data = _inline(clip)
        fields += [
            ("known_speaker_names[]", name),
            ("known_speaker_references[]", f"data:{kind};base64,{data}"),
        ]
    try:
        r = _post(
            backend.url,
            backend.timeout,
            files={"file": (filename, audio)},
            data=[(k, v) for k, v in fields if v],
        )
    except SystemExit as e:
        _ledgered(backend, start, Usage(model=backend.model), str(e))
        raise
    out = r.json()
    usage = Usage(model=out.get("model") or backend.model)
    segments = tuple(
        Segment(
            float(s["start"]), float(s["end"]), s["text"].strip(), s.get("speaker", "")
        )
        for s in out.get("segments") or ()
    )
    return Transcript(
        segments,
        out.get("language", language),
        _ledgered(backend, start, usage, audio_seconds=out.get("duration")),
    )


def _inline(path: str | os.PathLike[str]) -> tuple[str, str]:
    """A file's media type and its bytes in base64; a file without a known extension is taken
    for a PNG."""
    kind = mimetypes.guess_type(os.fspath(path))[0] or "image/png"
    with open(path, "rb") as f:
        return kind, base64.b64encode(f.read()).decode()


def _picture(path: str | os.PathLike[str]) -> dict[str, Any]:
    """A picture file as an OpenAI content part."""
    kind, data = _inline(path)
    return {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{data}"}}


def _image_block(path: str | os.PathLike[str]) -> dict[str, Any]:
    """A picture file as an Anthropic image content block."""
    kind, data = _inline(path)
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": kind, "data": data},
    }


def fetch_models(provider: str) -> list[str]:
    if provider == "anthropic":
        import anthropic

        _require("ANTHROPIC_API_KEY")
        client = anthropic.Anthropic(timeout=_LIST_TIMEOUT)
        return sorted(m.id for m in client.models.list())
    if provider == "google":
        # the client closes its transport when collected, so it outlives the pager
        client = _google_client(_LIST_TIMEOUT)
        return sorted(
            m.name.removeprefix("models/")
            for m in client.models.list()
            if "generateContent" in (m.supported_actions or [])
        )
    raise SystemExit(f"unknown provider '{provider}'")


def _require(var: str) -> None:
    if not os.environ.get(var):
        raise SystemExit(f"{var} is not set.")


def _send_openai(
    backend: Openai,
    system: str,
    user: str,
    schema: dict | None,
    max_tokens: int,
    temperature: float,
    images: Sequence[str | os.PathLike[str]] = (),
) -> tuple[str | dict, Usage]:
    messages: list[dict[str, Any]] = (
        [{"role": "system", "content": system}] if system else []
    )
    content: Any = user
    if images:
        content = [*map(_picture, images), {"type": "text", "text": user}]
    messages.append({"role": "user", "content": content})
    body: dict[str, Any] = {
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if backend.model:
        body["model"] = backend.model
    if schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "out", "schema": schema, "strict": True},
        }
    out = _post(backend.url, backend.timeout, json=body).json()
    content = (out["choices"][0]["message"].get("content") or "").strip()
    if not content:
        raise SystemExit("empty reply from endpoint")
    tokens = out.get("usage") or {}
    usage = Usage(
        model=out.get("model") or backend.model,
        input_tokens=tokens.get("prompt_tokens", 0),
        output_tokens=tokens.get("completion_tokens", 0),
        cache_read_tokens=(tokens.get("prompt_tokens_details") or {}).get(
            "cached_tokens", 0
        ),
    )
    if schema is None:
        return content, usage
    try:
        return json.loads(content), usage
    except json.JSONDecodeError:
        raise SystemExit(f"endpoint returned non-JSON despite schema: {content[:400]}")


def _post(url: str, timeout: int, **body: Any) -> Any:
    """An OpenAI-compatible endpoint's answer; unreachable or an error status is a SystemExit."""
    import requests

    try:
        r = requests.post(url, timeout=timeout, **body)
    except requests.RequestException as e:
        raise SystemExit(f"endpoint {url} unreachable: {e}")
    if not r.ok:
        raise SystemExit(f"endpoint error {r.status_code}: {_openai_error(r)}")
    return r


def _openai_error(r) -> str:
    try:
        detail = r.json().get("error", {})
        if isinstance(detail, str):
            return detail
        return detail.get("message") or str(detail)
    except Exception:
        return r.text[:400]


def _send_api(
    backend: Api, system: str, user: str, max_tokens: int, temperature: float
) -> tuple[str, Usage]:
    if backend.model.startswith("claude"):
        return _send_anthropic(backend, system, user, max_tokens)
    if backend.model.startswith("gemini"):
        budget = GEMINI_BUDGETS[backend.effort] if backend.effort else None
        return _send_google(backend, system, user, max_tokens, budget, temperature)
    raise SystemExit(
        f"cannot infer provider for model '{backend.model}' (expected claude-* or gemini-*)"
    )


def _send_anthropic(
    backend: Api, system: str, user: str, max_tokens: int
) -> tuple[str, Usage]:
    """Adaptive thinking throughout, effort steering its depth; current models refuse
    sampling knobs next to thinking, so temperature never reaches this transport."""
    import anthropic

    _require("ANTHROPIC_API_KEY")
    kwargs: dict[str, Any] = {
        "model": backend.model,
        "max_tokens": max(max_tokens, _THINKING_FLOOR),
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "thinking": {"type": "adaptive"},
    }
    if backend.effort:
        kwargs["output_config"] = {"effort": backend.effort}
    msg = anthropic.Anthropic(timeout=backend.timeout).messages.create(**kwargs)
    if msg.stop_reason == "refusal":
        raise SystemExit("model refused the request")
    if msg.stop_reason == "max_tokens":
        raise SystemExit(f"reply truncated at {kwargs['max_tokens']} tokens")
    usage = Usage(
        model=msg.model,
        input_tokens=msg.usage.input_tokens,
        output_tokens=msg.usage.output_tokens,
        cache_read_tokens=msg.usage.cache_read_input_tokens or 0,
        cache_write_tokens=msg.usage.cache_creation_input_tokens or 0,
    )
    for block in msg.content:
        if block.type == "text":
            return block.text.strip(), usage
    raise SystemExit("No text content in model response.")


def _google_client(timeout: int):
    from google import genai
    from google.genai import types

    options = types.HttpOptions(timeout=timeout * 1000)
    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key:
        return genai.Client(api_key=api_key, http_options=options)
    try:
        return genai.Client(http_options=options)
    except Exception:
        raise SystemExit(
            "Google auth not configured. Set GEMINI_API_KEY or run: "
            "gcloud auth application-default login"
        )


def _send_google(
    backend: Api,
    system: str,
    user: str,
    max_tokens: int,
    budget: int | None,
    temperature: float,
) -> tuple[str, Usage]:
    from google.genai import types

    config = types.GenerateContentConfig(
        system_instruction=system,
        max_output_tokens=max_tokens,
        temperature=temperature,
        thinking_config=types.ThinkingConfig(thinking_budget=budget)
        if budget
        else None,
    )
    response = _google_client(backend.timeout).models.generate_content(
        model=backend.model, contents=user, config=config
    )

    def count(field: str) -> int:
        return getattr(response.usage_metadata, field, None) or 0

    usage = Usage(
        model=response.model_version or backend.model,
        input_tokens=count("prompt_token_count"),
        # thinking is billed as output
        output_tokens=count("candidates_token_count") + count("thoughts_token_count"),
        cache_read_tokens=count("cached_content_token_count"),
    )
    return (response.text or "").strip(), usage


def cli_argv(backend: Cli) -> list[str]:
    cmd = ["claude", "--model", backend.model]
    if backend.effort:
        cmd += ["--effort", backend.effort]
    if backend.permission_mode:
        cmd += ["--permission-mode", backend.permission_mode]
    return cmd


def account_env(account: str = "", auth: str = LOGIN) -> dict[str, str]:
    env = os.environ.copy()
    if auth == LOGIN:
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("ANTHROPIC_AUTH_TOKEN", None)
    return _account.get(account).env(env)


def cli_env(backend: Cli) -> dict[str, str]:
    return account_env(backend.account, backend.auth)


@contextlib.contextmanager
def _terminating() -> Iterator[None]:
    """SIGTERM/SIGHUP raise in the launcher, so the child is taken down on the way out."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def raise_exit(signum: int, frame: object) -> None:
        raise SystemExit(128 + signum)

    previous = {
        s: signal.signal(s, raise_exit) for s in (signal.SIGTERM, signal.SIGHUP)
    }
    try:
        yield
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def supervise(
    cmd: list[str] | str,
    timeout: float | None,
    consume: Callable[[subprocess.Popen], _stream.Outcome],
    *,
    group: bool = True,
    **popen: Any,
) -> _stream.Outcome:
    """Run `cmd` to completion; `consume` reads the child while it runs.

    The child leads its own process group so a timeout or a dying launcher kills
    everything it spawned. `group=False` leaves it in the terminal's session: an
    interactive claude must stay in the foreground group to own the tty (and inherits
    the terminal's own Ctrl-C and hangup). Pipes decode with replacement, so stray
    bytes never abort a run.
    """
    proc = subprocess.Popen(cmd, start_new_session=group, errors="replace", **popen)
    timed_out = threading.Event()

    def kill() -> None:
        try:
            if group:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except ProcessLookupError:
            pass

    def expire() -> None:
        # flag before kill, so wait() cannot return with the flag still unset
        timed_out.set()
        kill()

    timer = threading.Timer(timeout, expire) if timeout else None
    with _terminating():
        if timer:
            timer.start()
        try:
            outcome = consume(proc)
            rc = proc.wait()
        except BaseException:
            kill()
            proc.wait()
            raise
        finally:
            if timer:
                timer.cancel()
    if timed_out.is_set():
        return dataclasses.replace(
            outcome,
            returncode=rc,
            is_error=True,
            subtype=TIMEOUT,
            result=f"timed out after {timeout:.0f}s",
        )
    return dataclasses.replace(outcome, returncode=rc)


def _supervise_cli(
    backend: Cli,
    cmd: list[str],
    timeout: float | None,
    consume: Callable[[subprocess.Popen], _stream.Outcome],
    **popen: Any,
) -> _stream.Outcome:
    try:
        return supervise(cmd, timeout, consume, env=cli_env(backend), **popen)
    except FileNotFoundError:
        raise SystemExit("claude CLI not found on PATH")


def launch(
    backend: Cli,
    prompt: str | None,
    *,
    interactive: bool = False,
    safe: bool = False,
    system: str = "",
    resume: str = "",
    log: IO[str] | None = None,
    cwd: str | None = None,
) -> _stream.Outcome:
    """Start a claude session and wait for it.

    Interactive sessions inherit the terminal and open with the prompt, if any, as their
    first message (claude's positional prompt). Non-interactive ones run `-p` with the
    prompt on stdin and the permission mode forced to auto unless the profile set one;
    with `log`, the session streams stream-json into it while progress lines go to
    stdout, and the outcome carries the session id and final result — otherwise the
    reply prints as text.
    """
    if not interactive and not prompt:
        raise SystemExit("a non-interactive session needs a prompt")
    if interactive and (log or resume):
        raise SystemExit("log/resume apply to non-interactive sessions")
    if not interactive and not backend.permission_mode:
        backend = dataclasses.replace(backend, permission_mode="auto")
    cmd = cli_argv(backend)
    if safe:
        cmd.append("--safe-mode")
    if system:
        cmd += ["--append-system-prompt", system]
    if interactive:
        if prompt:
            # after `--` a prompt that starts with a dash stays a prompt
            cmd += ["--", prompt]
    else:
        cmd.append("-p")
        if resume:
            cmd += ["--resume", resume]
        if log is not None:
            cmd += ["--output-format", "stream-json", "--verbose"]
    unread = False

    def consume(proc: subprocess.Popen) -> _stream.Outcome:
        nonlocal unread
        if proc.stdin is not None:
            try:
                proc.stdin.write(prompt or "")
                proc.stdin.close()
            except BrokenPipeError:
                unread = True
        if proc.stdout is None:
            return _stream.Outcome()
        return _stream.follow(proc.stdout, log)

    outcome = _supervise_cli(
        backend,
        cmd,
        None if interactive else backend.timeout,
        consume,
        group=not interactive,
        stdin=None if interactive else subprocess.PIPE,
        stdout=subprocess.PIPE if log is not None else None,
        cwd=cwd,
    )
    if unread and outcome.ok:
        return dataclasses.replace(
            outcome, is_error=True, result="claude exited before reading the prompt"
        )
    return outcome


def _send_cli(
    backend: Cli,
    system: str,
    user: str,
    schema: dict | None,
    cwd: str | None,
    images: Sequence[str | os.PathLike[str]] = (),
) -> tuple[str | dict, Usage]:
    """With `images`, the prompt goes in as one stream-json user message whose image blocks
    precede its text, and the reply is the stream's `result` event, which carries what the
    json output format does."""
    if backend.isolated and cwd is None:
        # an empty cwd: no project of the caller's is discovered around the call
        with tempfile.TemporaryDirectory(prefix="moac-") as empty:
            return _send_cli(backend, system, user, schema, empty, images)
    streamed = ["--input-format", "stream-json", "--output-format", "stream-json"]
    cmd = cli_argv(backend) + [
        "-p",
        *([*streamed, "--verbose"] if images else ["--output-format", "json"]),
        "--tools",
        ",".join(backend.tools),
    ]
    if backend.isolated:
        prompt = user
        cmd += ["--safe-mode", "--no-session-persistence", "--system-prompt", system]
    else:
        prompt = f"{system}\n\n{user}" if system else user
    if images:
        content = [*map(_image_block, images), {"type": "text", "text": prompt}]
        message = {"type": "user", "message": {"role": "user", "content": content}}
        prompt = json.dumps(message) + "\n"
    if schema is not None:
        cmd += ["--json-schema", json.dumps(schema)]
    stderr: list[str] = []

    def consume(proc: subprocess.Popen) -> _stream.Outcome:
        out, err = proc.communicate(prompt)
        stderr.append(err)
        return _stream.Outcome(result=out)

    res = _supervise_cli(
        backend,
        cmd,
        backend.timeout,
        consume,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
    )
    if res.subtype == TIMEOUT:
        raise SystemExit(f"claude {res.result}")
    if res.returncode != 0:
        raise SystemExit("claude failed: " + _cli_failure(res, stderr[0]))
    try:
        outer = _result_event(res.result) if images else json.loads(res.result)
    except json.JSONDecodeError:
        raise SystemExit(
            f"claude returned non-JSON output: {res.result.strip()[-400:]}"
        )
    if outer.get("is_error"):
        raise SystemExit(f"claude error: {outer.get('result')}")
    usage = _cli_usage(outer, backend.model)
    if schema is None:
        result = outer.get("result")
        if not isinstance(result, str):
            raise SystemExit("no text result in claude output")
        return result.strip(), usage
    payload = outer.get("structured_output")
    if payload is None and isinstance(outer.get("result"), str):
        try:
            payload = json.loads(outer["result"])
        except json.JSONDecodeError:
            payload = None
    if not isinstance(payload, dict):
        raise SystemExit("no structured output in claude output")
    return payload, usage


def _result_event(stream: str) -> dict:
    """The last `result` event of a stream-json output."""
    events = (json.loads(line) for line in stream.splitlines() if line.strip())
    results = [e for e in events if e.get("type") == "result"]
    if not results:
        raise SystemExit("claude stream ended without a result event")
    return results[-1]


def _cli_usage(outer: dict, fallback: str) -> Usage:
    """Tokens summed over every model the call touched; the answering model is the one
    that wrote the most."""
    per_model: dict[str, dict] = outer.get("modelUsage") or {}

    def total(field: str) -> int:
        return sum(m.get(field, 0) for m in per_model.values())

    return Usage(
        model=max(per_model, key=lambda k: per_model[k].get("outputTokens", 0))
        if per_model
        else fallback,
        input_tokens=total("inputTokens"),
        output_tokens=total("outputTokens"),
        cache_read_tokens=total("cacheReadInputTokens"),
        cache_write_tokens=total("cacheCreationInputTokens"),
        usd=outer.get("total_cost_usd"),
    )


def _cli_failure(res: _stream.Outcome, stderr: str) -> str:
    """What a failed call says: its result's subtype, message and errors (the last result
    event of a stream-json output), else the tail of its output; then its stderr."""
    parts = []
    outer = _last_result(res.result or "")
    if outer is not None:
        parts += [
            str(outer[k]) for k in ("subtype", "result", "errors") if outer.get(k)
        ]
    elif res.result and res.result.strip():
        parts.append(res.result.strip()[-400:])
    if stderr and stderr.strip():
        parts.append(stderr.strip()[-400:])
    return "\n".join(parts) or f"exit code {res.returncode}"


def _last_result(output: str) -> dict | None:
    """The result object of a json output, or the last result event of a stream-json one."""
    found = None
    for chunk in (output, *output.splitlines()):
        try:
            event = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type", "result") == "result":
            found = event
    return found
