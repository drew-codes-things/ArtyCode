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
    unshown_reason: str = ""

    def is_about(self, workspace, name: str) -> bool:
        return self.workspace is workspace and self.name == name

    def could_not_show(self, error: Exception) -> None:
        self.unshown_reason = str(error) or type(error).__name__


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
