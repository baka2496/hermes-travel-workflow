"""Zero-dependency property-based testing micro-engine for stdlib unittest.

Runs seeded randomized trials plus curated boundary cases, and shrinks any failing
counterexample so every bug-regression property is reproducible and CI-friendly
without external pip dependencies.

Environment overrides:
  PROP_TRIALS=<int>  override per-property trial count (default: 150)
  PROP_SEED=<int>    force a specific RNG seed for every property
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import os
import random
import unittest


class Strategy:
    """Composable random value generator with optional shrinking."""

    def draw(self, rng: random.Random):
        raise NotImplementedError

    def shrink(self, value):
        return []


class _Integers(Strategy):
    def __init__(self, lo: int, hi: int):
        self.lo = lo
        self.hi = hi
        self._edges = [v for v in (lo, lo + 1, 0, 1, hi - 1, hi) if lo <= v <= hi]

    def draw(self, rng: random.Random) -> int:
        if rng.random() < 0.12 and self._edges:
            return rng.choice(self._edges)
        return rng.randint(self.lo, self.hi)

    def shrink(self, value: int):
        out = []
        if self.lo <= 0 <= self.hi and value != 0:
            out.append(0)
        if value > self.lo:
            out.append(self.lo)
            mid = self.lo + (value - self.lo) // 2
            if mid != value and mid != self.lo:
                out.append(mid)
            if value - 1 >= self.lo:
                out.append(value - 1)
        elif value < self.hi:
            out.append(self.hi)
        return out


class _Booleans(Strategy):
    def draw(self, rng: random.Random) -> bool:
        return rng.choice((False, True))

    def shrink(self, value: bool):
        return [False] if value else []


class _SampledFrom(Strategy):
    def __init__(self, items):
        self.items = tuple(items)
        if not self.items:
            raise ValueError("sampled_from requires at least one item")

    def draw(self, rng: random.Random):
        return rng.choice(self.items)

    def shrink(self, value):
        return [self.items[0]] if value != self.items[0] else []


class _Text(Strategy):
    def __init__(self, alphabet: str, min_size: int = 0, max_size: int = 12):
        self.alphabet = alphabet
        self.min_size = min_size
        self.max_size = max_size

    def draw(self, rng: random.Random) -> str:
        n = rng.randint(self.min_size, self.max_size)
        return "".join(rng.choice(self.alphabet) for _ in range(n))

    def shrink(self, value: str):
        if len(value) <= self.min_size:
            return []
        half = max(self.min_size, len(value) // 2)
        cands = [value[:half], value[len(value) - half:]]
        if len(value) - 1 >= self.min_size:
            cands.append(value[:-1])
        return [c for c in cands if c != value]


class _Lists(Strategy):
    def __init__(self, elem: Strategy, min_size: int = 0, max_size: int = 8, unique: bool = False):
        self.elem = elem
        self.min_size = min_size
        self.max_size = max_size
        self.unique = unique

    def draw(self, rng: random.Random) -> list:
        n = rng.randint(self.min_size, self.max_size)
        out = []
        seen = set()
        for _ in range(n * 4 + 4):
            if len(out) >= n:
                break
            v = self.elem.draw(rng)
            if self.unique:
                if v in seen:
                    continue
                seen.add(v)
            out.append(v)
        return out

    def shrink(self, value: list):
        if len(value) <= self.min_size:
            return []
        half = max(self.min_size, len(value) // 2)
        cands = [value[:half], value[len(value) - half:]]
        if len(value) - 1 >= self.min_size:
            cands.append(value[:-1])
        return [c for c in cands if len(c) < len(value)]


class _Dates(Strategy):
    def __init__(self, start: dt.date, end: dt.date):
        self.start = start
        self.span = (end - start).days

    def draw(self, rng: random.Random) -> dt.date:
        return self.start + dt.timedelta(days=rng.randint(0, self.span))

    def shrink(self, value: dt.date):
        return [self.start] if value != self.start else []


class _OneOf(Strategy):
    def __init__(self, *strategies: Strategy):
        self.strategies = strategies

    def draw(self, rng: random.Random):
        return rng.choice(self.strategies).draw(rng)


def integers(lo: int, hi: int) -> Strategy:
    return _Integers(lo, hi)


def booleans() -> Strategy:
    return _Booleans()


def sampled_from(items) -> Strategy:
    return _SampledFrom(items)


def text(alphabet: str, min_size: int = 0, max_size: int = 12) -> Strategy:
    return _Text(alphabet, min_size=min_size, max_size=max_size)


def lists(elem: Strategy, min_size: int = 0, max_size: int = 8, unique: bool = False) -> Strategy:
    return _Lists(elem, min_size=min_size, max_size=max_size, unique=unique)


def dates(start: dt.date, end: dt.date) -> Strategy:
    return _Dates(start, end)


def one_of(*strategies: Strategy) -> Strategy:
    return _OneOf(*strategies)


def _default_seed(name: str) -> int:
    env_seed = os.environ.get("PROP_SEED")
    if env_seed is not None:
        return int(env_seed)
    return int(hashlib.sha256(name.encode("utf-8")).hexdigest()[:8], 16)


def _shrink_kwargs(fn, self_obj, strategies: dict[str, Strategy], failing: dict, exc_type: type[Exception], max_steps: int = 40):
    best = dict(failing)
    for _ in range(max_steps):
        improved = False
        for k, strat in strategies.items():
            for cand in strat.shrink(best[k]):
                trial = {**best, k: cand}
                try:
                    fn(self_obj, **trial)
                except unittest.SkipTest:
                    continue
                except exc_type:
                    best = trial
                    improved = True
                    break
                except Exception:
                    continue
            if improved:
                break
        if not improved:
            break
    return best


def forall(*, trials: int = 150, seed: int | None = None, examples=(), **strategies: Strategy):
    """Decorator turning a unittest method into a seeded property-based test with shrinking."""
    env_trials = os.environ.get("PROP_TRIALS")
    total_trials = int(env_trials) if env_trials is not None else trials

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(self):
            used_seed = seed if seed is not None else _default_seed(fn.__qualname__)
            rng = random.Random(used_seed)

            for ex in examples:
                try:
                    fn(self, **ex)
                except unittest.SkipTest:
                    raise
                except Exception as exc:
                    raise AssertionError(
                        f"Property {fn.__name__} failed on curated example {ex!r} "
                        f"({type(exc).__name__}): {exc}"
                    ) from exc

            for i in range(total_trials):
                kwargs = {k: strat.draw(rng) for k, strat in strategies.items()}
                try:
                    fn(self, **kwargs)
                except unittest.SkipTest:
                    raise
                except Exception as exc:
                    shrunk = _shrink_kwargs(fn, self, strategies, kwargs, type(exc))
                    raise AssertionError(
                        f"Property {fn.__name__} falsified on trial {i + 1}/{total_trials} "
                        f"(seed={used_seed}). Minimal counterexample: {shrunk!r}. "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc

        return wrapper

    return decorator
