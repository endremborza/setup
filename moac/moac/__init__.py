"""Models, options, accounts and capabilities: my opinionated AI config."""

__version__ = "0.1.0"

from protocli import Dispatcher

from ._account import ANY as ANY_ACCOUNT
from ._account import Account, AccountName
from ._backend import EFFORTS, Api, Backend, Cli, Effort, Need, Openai, Speech, resolve
from ._profiles import ProfileName
from ._profiles import bindings as profile_bindings
from ._profiles import for_tool as profile_for_tool
from ._profiles import names as profile_names
from ._serve import serving
from ._stream import Outcome
from ._transport import (
    TIMEOUT,
    Reply,
    Segment,
    Transcript,
    Usage,
    launch,
    send,
    supervise,
    transcribe,
)

__all__ = [
    "ANY_ACCOUNT",
    "EFFORTS",
    "Account",
    "AccountName",
    "Api",
    "Backend",
    "Cli",
    "Effort",
    "Need",
    "Openai",
    "Outcome",
    "Reply",
    "TIMEOUT",
    "Usage",
    "launch",
    "profile_bindings",
    "profile_for_tool",
    "ProfileName",
    "profile_names",
    "resolve",
    "Segment",
    "send",
    "serving",
    "Speech",
    "supervise",
    "transcribe",
    "Transcript",
]

_dispatcher = Dispatcher.from_package("moac")
