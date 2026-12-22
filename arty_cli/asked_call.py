import contextlib
import contextvars
from dataclasses import dataclass


@dataclass
class AskedCall:
    workspace: object
    name: str
    arguments: dict
    folder: object = None
    folder_problem: str = ""
    shown_change: tuple | None = None


CURRENT = contextvars.ContextVar("asked_call", default=None)


def current() -> AskedCall | None:
    return CURRENT.get()


@contextlib.contextmanager
def about(call: AskedCall | None):
    before = CURRENT.get()
    try:
        CURRENT.set(call)
        yield
    finally:
        CURRENT.set(before)
