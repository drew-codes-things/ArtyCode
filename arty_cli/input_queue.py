import queue
import threading
import time
from dataclasses import dataclass


@dataclass
class Entry:
    text: str
    steers: bool


class InputQueue:
    def __init__(self, is_steering):
        self.is_steering = is_steering
        self.entries: list[Entry] = []
        self.held = False
        self.changed = threading.Condition()

    def put(self, text: str, busy: bool = False) -> None:
        with self.changed:
            self.held = False
            self.entries.append(Entry(text, busy and self.is_steering(text)))
            self.changed.notify_all()

    def get(self, timeout: float | None = None) -> str:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self.changed:
            while not self.ready():
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise queue.Empty
                self.changed.wait(remaining)
            return self.entries.pop(0).text

    def get_nowait(self) -> str:
        return self.get(timeout=0)

    def ready(self) -> bool:
        return bool(self.entries) and not self.held

    def empty(self) -> bool:
        with self.changed:
            return not self.entries

    def texts(self) -> list[str]:
        with self.changed:
            return [entry.text for entry in self.entries]

    def take_steers(self, wanted=lambda text: True) -> list[str]:
        with self.changed:
            taken = [entry.text for entry in self.entries if entry.steers and wanted(entry.text)]
            self.entries = [entry for entry in self.entries if not (entry.steers and wanted(entry.text))]
            return taken

    def end_turn(self) -> None:
        with self.changed:
            self.stop_steering()

    def stop_steering(self) -> None:
        for entry in self.entries:
            entry.steers = False

    def hold(self) -> None:
        with self.changed:
            self.stop_steering()
            self.held = bool(self.entries)

    def release(self) -> bool:
        with self.changed:
            was_held = self.held
            self.held = False
            self.changed.notify_all()
            return was_held

    def restore(self, texts: list[str]) -> None:
        with self.changed:
            self.entries[:0] = [Entry(text, False) for text in texts]
            self.held = bool(self.entries)

    def pop_last(self) -> str | None:
        with self.changed:
            if not self.entries:
                return None
            text = self.entries.pop().text
            self.held = self.held and bool(self.entries)
            return text
