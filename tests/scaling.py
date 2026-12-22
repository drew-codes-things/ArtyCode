import time

ALLOWED_GROWTH = 6
SMALLEST_MEASURABLE_SECONDS = 0.005
REPEATS = 5


def fastest_run(work) -> float:
    best = float("inf")
    for _ in range(REPEATS):
        started = time.process_time()
        work()
        best = min(best, time.process_time() - started)
    return best


def assert_grows_linearly(work_for_size, size: int) -> None:
    small = fastest_run(lambda: work_for_size(size))
    large = fastest_run(lambda: work_for_size(size * 4))
    assert large < ALLOWED_GROWTH * max(small, SMALLEST_MEASURABLE_SECONDS)


def assert_costs_like(work, reference) -> None:
    expected = fastest_run(reference)
    actual = fastest_run(work)
    assert actual < ALLOWED_GROWTH * max(expected, SMALLEST_MEASURABLE_SECONDS)
