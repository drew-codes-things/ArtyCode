import gc
import time
from contextlib import contextmanager

ALLOWED_GROWTH = 6
SMALLEST_MEASURABLE_SECONDS = 0.005
REPEATS = 5
MOST_REPEATS = 30
BEYOND_NOISE = 2


@contextmanager
def without_garbage_collection():
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def run_seconds(work) -> float:
    with without_garbage_collection():
        started = time.process_time()
        work()
        return time.process_time() - started


def assert_within_growth(reference, work) -> None:
    expected = actual = float("inf")
    for repeat in range(1, MOST_REPEATS + 1):
        expected = min(expected, run_seconds(reference))
        actual = min(actual, run_seconds(work))
        limit = ALLOWED_GROWTH * max(expected, SMALLEST_MEASURABLE_SECONDS)
        if repeat >= REPEATS and actual < limit:
            return
        if repeat >= REPEATS and actual > limit * BEYOND_NOISE:
            break
    raise AssertionError(f"{actual:.4f} s against {expected:.4f} s, more than {ALLOWED_GROWTH} times as long")


def assert_grows_linearly(work_for_size, size: int) -> None:
    assert_within_growth(lambda: work_for_size(size), lambda: work_for_size(size * 4))


def assert_costs_like(work, reference) -> None:
    assert_within_growth(reference, work)
