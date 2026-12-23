import threading


class TickingClock:
    def __init__(self, step: float):
        self.step = step
        self.readings: dict[threading.Thread, int] = {}

    def monotonic(self) -> float:
        reader = threading.current_thread()
        self.readings[reader] = self.readings.get(reader, 0) + 1
        return self.read_up_to(reader)

    def read_up_to(self, reader: threading.Thread) -> float:
        return self.readings.get(reader, 0) * self.step
