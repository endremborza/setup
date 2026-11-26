"""Stop what serves a profile (the `serve` unit in moac.toml), freeing its memory."""

from . import _profiles, _serve
from ._profiles import ProfileName


def main(profile: ProfileName) -> None:
    _serve.stop(profile, _serve.unit(profile, _profiles.get(profile)))
