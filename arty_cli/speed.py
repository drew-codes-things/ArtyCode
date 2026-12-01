from dataclasses import dataclass

from arty_cli import waiting

NANOSECONDS = 1_000_000_000
SLOW_NEW_TOKENS = 2_000
SLOW_PREFILL_SECONDS = 5.0
ROUNDS_KEY = "rounds"
DETAILS_KEY = "prompt_tokens_details"
LOAD_FIELD = "load_duration"
PROMPT_FIELD = "prompt_eval_duration"
GENERATION_FIELD = "eval_duration"
SLOW_NOTE = "slow: {tokens} new tokens read"


@dataclass
class Request:
    started_at: float
    first_token_seconds: float | None = None
    total_seconds: float | None = None
    usage: dict | None = None


@dataclass(frozen=True)
class TurnReport:
    requests: int
    prompt_tokens: int | None
    cached_tokens: int | None
    new_tokens: int | None
    completion_tokens: int | None
    load_seconds: float | None
    prompt_seconds: float | None
    generation_seconds: float | None
    first_token_seconds: float | None
    total_seconds: float | None
    slow_new_tokens: int | None = None


def is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_seconds(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0


def usage_count(usage: dict | None, name: str) -> int | None:
    found = usage.get(name) if isinstance(usage, dict) else None
    return found if is_count(found) else None


def cached_count(usage: dict | None) -> int | None:
    details = usage.get(DETAILS_KEY) if isinstance(usage, dict) else None
    return usage_count(details, "cached_tokens")


def round_seconds(usage: dict | None, name: str) -> float | None:
    rounds = usage.get(ROUNDS_KEY) if isinstance(usage, dict) else None
    if not isinstance(rounds, list) or not rounds:
        return None
    durations = [entry.get(name) if isinstance(entry, dict) else None for entry in rounds]
    return sum(durations) / NANOSECONDS if all(is_count(duration) for duration in durations) else None


def total_of(numbers: list):
    return None if not numbers or any(number is None for number in numbers) else sum(numbers)


def new_token_count(prompt: int | None, cached: int | None) -> int | None:
    return None if prompt is None or cached is None else max(prompt - cached, 0)


def slow_request_tokens(request: Request) -> int | None:
    usage = request.usage
    new = new_token_count(usage_count(usage, "prompt_tokens"), cached_count(usage))
    prompt_seconds = round_seconds(usage, PROMPT_FIELD)
    if new is None or prompt_seconds is None:
        return None
    generation = round_seconds(usage, GENERATION_FIELD) or 0.0
    is_slow = new >= SLOW_NEW_TOKENS and prompt_seconds >= SLOW_PREFILL_SECONDS and prompt_seconds >= generation
    return new if is_slow else None


def worst_slow_tokens(requests: list[Request]) -> int | None:
    return max((found for found in map(slow_request_tokens, requests) if found is not None), default=None)


def summarised(requests: list[Request]) -> TurnReport | None:
    if not requests:
        return None
    usages = [request.usage for request in requests]
    prompt = total_of([usage_count(usage, "prompt_tokens") for usage in usages])
    cached = total_of([cached_count(usage) for usage in usages])
    first = requests[0].first_token_seconds
    return TurnReport(
        requests=len(requests), prompt_tokens=prompt, cached_tokens=cached, new_tokens=new_token_count(prompt, cached),
        completion_tokens=total_of([usage_count(usage, "completion_tokens") for usage in usages]),
        load_seconds=total_of([round_seconds(usage, LOAD_FIELD) for usage in usages]),
        prompt_seconds=total_of([round_seconds(usage, PROMPT_FIELD) for usage in usages]),
        generation_seconds=total_of([round_seconds(usage, GENERATION_FIELD) for usage in usages]),
        first_token_seconds=first if is_seconds(first) else None,
        total_seconds=total_of([request.total_seconds if is_seconds(request.total_seconds) else None
                                for request in requests]),
        slow_new_tokens=worst_slow_tokens(requests))


def is_slow_from_prefill(report: TurnReport | None) -> bool:
    return report is not None and report.slow_new_tokens is not None


def slow_note(report: TurnReport | None) -> str:
    return SLOW_NOTE.format(tokens=waiting.tokens_text(report.slow_new_tokens)) if is_slow_from_prefill(report) else ""


def begin_turn(client) -> None:
    starting = getattr(client, "start_turn", None)
    if callable(starting):
        starting()


def last_report(client) -> TurnReport | None:
    requests = getattr(client, "requests", None)
    return summarised(requests) if isinstance(requests, list) else None
