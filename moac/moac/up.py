"""Start what serves a profile (the `serve` unit in moac.toml) and wait until it answers; it
stays up until `moac down`, whatever commands use it meanwhile."""

from . import _profiles, _serve
from ._profiles import ProfileName


def main(profile: ProfileName) -> None:
    spec = _profiles.get(profile)
    served = _serve.unit(profile, spec)
    found = _serve.start(profile, spec, served)
    _serve.keep(served)
    print(f"{profile} up ({served}): " + " ".join(f"{k}={v}" for k, v in found.items()))
