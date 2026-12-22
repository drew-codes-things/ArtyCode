from collections import Counter

from arty_cli import codesearch


class CountedPattern:
    def __init__(self, pattern, alternatives: int, meter: "IgnoreWork"):
        self.pattern, self.alternatives, self.meter = pattern, alternatives, meter

    def fullmatch(self, text):
        self.meter.alternatives_tried[self.meter.judging] += self.alternatives
        return self.pattern.fullmatch(text)


class IgnoreWork:
    def __init__(self, monkeypatch):
        self.judging = None
        self.path_steps = Counter()
        self.segment_matches = Counter()
        self.alternatives_tried = Counter()
        self.verdicts = Counter()
        self.count_path_steps(monkeypatch)
        self.count_segment_matches(monkeypatch)
        self.count_verdicts(monkeypatch)
        self.count_alternatives(monkeypatch)

    def count_path_steps(self, monkeypatch) -> None:
        original = codesearch.path_matches

        def counted(pattern, parts, spend):
            def counted_spend(steps):
                allowed = spend(steps)
                if allowed:
                    self.path_steps[self.judging] += steps
                return allowed

            return original(pattern, parts, counted_spend)

        monkeypatch.setattr(codesearch, "path_matches", counted)

    def count_segment_matches(self, monkeypatch) -> None:
        original = codesearch.segment_matches

        def counted(name, expression):
            self.segment_matches[self.judging] += 1
            return original(name, expression)

        monkeypatch.setattr(codesearch, "segment_matches", counted)

    def count_verdicts(self, monkeypatch) -> None:
        original = codesearch.RuleSet.last_negation

        def counted(rules, inside, is_folder, ignores):
            self.judging = ignores
            self.verdicts[(ignores, rules, inside, is_folder)] += 1
            return original(rules, inside, is_folder, ignores)

        monkeypatch.setattr(codesearch.RuleSet, "last_negation", counted)

    def count_alternatives(self, monkeypatch) -> None:
        original = codesearch.PlainMatcher.alternation

        def counted(matcher, bodies):
            built = original(matcher, bodies)
            if built is None or isinstance(built[0], CountedPattern):
                return built
            return CountedPattern(built[0], built[1], self), built[1]

        monkeypatch.setattr(codesearch.PlainMatcher, "alternation", counted)

    def most_path_steps_in_one_pass(self) -> int:
        return max(self.path_steps.values(), default=0)

    def most_segment_matches_in_one_pass(self) -> int:
        return max(self.segment_matches.values(), default=0)

    def most_alternatives_in_one_pass(self) -> int:
        return max(self.alternatives_tried.values(), default=0)

    def most_verdicts_on_one_path(self) -> int:
        return max(self.verdicts.values(), default=0)
