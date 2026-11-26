"""What serves a profile: the systemd user unit its `serve` field names (a llama-server on
this machine, a tunnel to one elsewhere), which `moac up` starts and `moac down` stops, and
`serving` keeps up while any block that needs it runs."""

import contextlib
import fcntl
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

from . import _profiles
from ._backend import SPEECH

FIELD = "serve"
# a `serving` block holds `<unit>.lock` here shared while it runs; `<unit>.started` says a
# block started the unit, so the last block to end stops it. A reboot clears both with the units.
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "moac"
# the endpoint paths a profile's url ends in, each beside the server's `/models` listing
_ENDPOINTS = ("/chat/completions", "/audio/transcriptions")
# how long a model may take to load before `up` gives up
READY = 300
_POLL = 0.5


def unit(name: str, spec: dict[str, Any]) -> str:
    served = str(spec.get(FIELD, ""))
    if not served:
        raise SystemExit(f"profile '{name}' names no `{FIELD}` unit in moac.toml")
    return served


def active(served: str) -> bool:
    done = subprocess.run(["systemctl", "--user", "is-active", "--quiet", served])
    return done.returncode == 0


def systemctl(verb: str, served: str) -> None:
    done = subprocess.run(
        ["systemctl", "--user", verb, served], capture_output=True, text=True
    )
    if done.returncode:
        raise SystemExit(f"systemctl --user {verb} {served}: {done.stderr.strip()}")


def _base(spec: dict[str, Any]) -> str:
    url = str(spec.get("url", ""))
    for endpoint in _ENDPOINTS:
        url = url.removesuffix(endpoint)
    return url


def models_url(spec: dict[str, Any]) -> str:
    return _base(spec) + "/models"


def reports(spec: dict[str, Any], timeout: float = 1.0) -> dict[str, Any]:
    """What an endpoint says of itself: for a speech server the model it loaded, for an openai
    one, as llama-server's /props does, the context it was started with and whether it takes
    images; empty when it does not answer."""
    import requests

    if spec.get("kind") == SPEECH:
        try:
            r = requests.get(models_url(spec), timeout=timeout)
        except requests.RequestException:
            return {}
        return {"model": r.json()["data"][0]["id"]} if r.ok else {}
    url = _base(spec).removesuffix("/v1") + "/props"
    try:
        r = requests.get(url, timeout=timeout)
    except requests.RequestException:
        return {}
    if not r.ok:
        return {}
    props = r.json()
    settings = props.get("default_generation_settings") or {}
    return {
        "ctx": settings.get("n_ctx"),
        "vision": bool((props.get("modalities") or {}).get("vision")),
    }


def wait_ready(name: str, spec: dict[str, Any], served: str) -> dict[str, Any]:
    """Polls until the endpoint answers; the unit dying or `READY` passing is a failure."""
    import time

    end = time.monotonic() + READY
    while time.monotonic() < end:
        if found := reports(spec):
            return found
        if not active(served):
            raise SystemExit(f"profile '{name}': {served} stopped before it answered")
        time.sleep(_POLL)
    raise SystemExit(f"profile '{name}': {served} did not answer within {READY}s")


def start(name: str, spec: dict[str, Any], served: str) -> dict[str, Any]:
    """Starts the unit and waits until it answers: what the endpoint reports."""
    systemctl("start", served)
    return wait_ready(name, spec, served)


def keep(served: str) -> None:
    """The unit stays up after the `serving` blocks using it end: `moac up` owns it now."""
    _started(served).unlink(missing_ok=True)


def stop(name: str, served: str) -> None:
    systemctl("stop", served)
    keep(served)
    print(f"{name} down ({served})", file=sys.stderr)


def _started(served: str) -> Path:
    return RUNTIME / f"{served}.started"


def _alone(lock: IO[str]) -> bool:
    """Whether no other block holds the lock; trying for it exclusively lets go of the shared
    hold, which is the end of this block's anyway."""
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextlib.contextmanager
def serving(profile: str) -> Iterator[None]:
    """The block runs with the profile served and answering. A `serve` unit that was down is
    started, and stopped when the last block using it ends, however it ends; one `moac up`
    started, or a profile with no unit, is left as it is."""
    spec = _profiles.get(profile)
    served = str(spec.get(FIELD, ""))
    if not served:
        yield
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with (RUNTIME / f"{served}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        try:
            if active(served):
                wait_ready(profile, spec, served)
            else:
                _started(served).touch()
                print(f"{profile}: starting {served}…", file=sys.stderr)
                start(profile, spec, served)
            yield
        finally:
            if _alone(lock) and _started(served).exists():
                stop(profile, served)
