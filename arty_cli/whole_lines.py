import math
import queue
import threading
import time

LINE_BREAK = b"\n"
NOTHING = b""
STOP = None
INTERRUPT_SEEN_WITHIN_SECONDS = 0.1


class NotTaken(TimeoutError):
    pass


def outcome_within(outcome: queue.SimpleQueue, seconds: float | None) -> BaseException | None:
    deadline = math.inf if seconds is None else time.monotonic() + seconds
    while True:
        left = max(deadline - time.monotonic(), 0)
        try:
            return outcome.get(timeout=min(left, INTERRUPT_SEEN_WITHIN_SECONDS))
        except queue.Empty:
            if time.monotonic() >= deadline:
                raise NotTaken(f"a message was not taken within {seconds:g} s") from None


class LineSender:
    def __init__(self, stream, name: str):
        self.stream = stream
        self.waiting = queue.SimpleQueue()
        self.cut_short = False
        threading.Thread(target=self.send_in_order, name=name, daemon=True).start()

    def send(self, line: bytes, seconds: float | None = None) -> None:
        outcome = queue.SimpleQueue()
        self.waiting.put((line, outcome))
        failure = outcome_within(outcome, seconds)
        if failure is not None:
            raise failure

    def wait_until_sent(self, seconds: float | None) -> None:
        self.send(NOTHING, seconds)

    def stop(self) -> None:
        self.waiting.put(STOP)

    def send_in_order(self) -> None:
        while (item := self.waiting.get()) is not STOP:
            line, outcome = item
            outcome.put(self.failure_of(line))

    def failure_of(self, line: bytes) -> BaseException | None:
        try:
            if line:
                self.put_on_stream(line)
        except BaseException as error:
            return error
        return None

    def put_on_stream(self, line: bytes) -> None:
        lead = LINE_BREAK if self.cut_short else NOTHING
        self.cut_short = True
        self.stream.write(lead + line)
        self.cut_short = False
        self.stream.flush()
