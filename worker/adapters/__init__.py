from .adzuna import Adzuna
from .base import Adapter, Job
from .jooble import Jooble
from .jsearch import JSearch
from .remote_boards import FEED_ADAPTERS, Arbeitnow, RemoteOK, Remotive


def all_adapters() -> list[Adapter]:
    return [JSearch(), Adzuna(), Jooble(), Remotive(), Arbeitnow(), RemoteOK()]


__all__ = ["Adapter", "Job", "all_adapters", "FEED_ADAPTERS"]
