"""Immutable launch settings for one MCP connection (never tool arguments)."""

from dataclasses import dataclass, field
import os
import re
from urllib.parse import urlsplit

from embedding import Profile


DEFAULTS = {
    "REDIS_URL": "redis://localhost:6379/0",
    "EMBED_URL": "http://localhost:8082",
    "EMBED_SOCKET": "",
    "INDEX_NAME": "idx:memories",
    "NAMESPACE": "",
    "CHUNK_MAX_TOKENS": "256",
    "EMBED_DIMENSION": "256",
}


def environment():
    return {name: os.environ.get(name, default) for name, default in DEFAULTS.items()}


def validate_url(value, name, schemes):
    try:
        parts = urlsplit(value)
        # redis-py accepts redis:///db (localhost) as well as unix:///path.
        address = parts.path if parts.scheme == "unix" else parts.hostname or parts.scheme in {"redis", "rediss"}
        if parts.scheme in schemes and address:
            # Accessing port also validates its syntax and range.
            _ = parts.port
            return
    except ValueError:
        pass
    raise ValueError(f"Invalid {name}")


@dataclass(frozen=True)
class SessionSettings:
    redis_url: str = field(repr=False)
    embed_url: str = field(repr=False)
    embed_socket: str = field(repr=False)
    index: str
    namespace: str
    profile: Profile

    @classmethod
    def parse(cls, values):
        if not isinstance(values, dict) or values.keys() != DEFAULTS.keys():
            raise ValueError("Invalid Redis Memory session fields")
        if any(not isinstance(value, str) or "\0" in value for value in values.values()):
            raise ValueError("Invalid Redis Memory session value")
        validate_url(values["REDIS_URL"], "REDIS_URL", {"redis", "rediss", "unix"})
        validate_url(values["EMBED_URL"], "EMBED_URL", {"http", "https"})
        index = values["INDEX_NAME"]
        if not index or any(ord(char) < 32 or ord(char) == 127 for char in index):
            raise ValueError("Invalid INDEX_NAME")
        return cls(values["REDIS_URL"], values["EMBED_URL"], values["EMBED_SOCKET"], index,
                   re.sub(r"[^a-zA-Z0-9_-]", "", values["NAMESPACE"].strip()),
                   Profile.from_env(values))
