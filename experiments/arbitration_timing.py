"""Deterministic, single-process delay injection into the production callbacks.

Timers use virtual milliseconds. No sleeping, network, MQTT broker or device writes.
"""
import argparse
import csv
import heapq
import math
from pathlib import Path
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, replace
from itertools import count, groupby
from random import Random
from statistics import mean
from unittest.mock import patch

from negotiation_study import (Bus, HERE, LIGHT, P, arbiter, coordination, coordinator,
                               inputs, negotiation, requests, simulator)

SEED = 20261223
OUT = HERE / "runs" / "arbitration_evidence"


@dataclass(frozen=True)
class Config:
    window: int = 100
    phase: int = 150
    budget: int = 500
    rounds: int = 3
    collect_limit: int = 300
    reserve: int = 50


@contextmanager
def parameters(config):
    """Only override process-local constants. Always restore, even after a failed trial."""
    with ExitStack() as stack:
        for module, key, value in [
            (coordination, "WINDOW", config.window / 1000),
            (coordination, "BUDGET", config.collect_limit / 1000),
            (coordination, "MAX_ATTEMPTS", config.rounds),
            (coordination, "RETRY_RESERVE_MS", config.reserve),
            (coordinator, "ROUND_MS", config.phase),
            (P, "NEGOTIATION_BUDGET_MS", config.budget),
        ]:
            stack.enter_context(patch.object(module, key, value))
        yield


def save(out, name, records):
    rows = iter(records)
    first = next(rows)
    with (out / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(first), lineterminator="\n")
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(rows)


class VirtualBus(Bus):
    def __init__(self, case, profile, seed, early=True, drop_before=False):
        super().__init__()
        self.case, self.early, self.drop_before = case, early, drop_before
        self.ms = 0
        self.heap = []
        self.serial = count()
        self.attempt = 0
        self.terminal = None
        self.replies = 0
        self.completed = 0
        self.delays = {}
        rng = Random(seed)
        low, high = {"fast": (1, 4), "jitter": (8, 24), "slow": (4, 12)}[profile]
        for attempt in range(1, max(5, coordination.MAX_ATTEMPTS) + 1):
            for topic in (P.NEG_START, P.NEG_CFP, P.NEG_COUNTER, P.NEG_CANDIDATE,
                          P.NEG_VOTE, P.NEG_RESULT):
                for actor in ("", "driver_monitor", "passenger", "environment"):
                    delay = rng.randint(low, high)
                    if profile == "slow" and actor == "passenger":
                        delay += rng.randint(55, 120)
                    self.delays[attempt, topic, actor] = delay

    def schedule(self, when, fn, *args):
        heapq.heappush(self.heap, (when, next(self.serial), fn, args))

    def every(self, interval, fn):
        # Keep all periodic callbacks, including both timers at 50 ms.
        period = interval * 1000

        def tick():
            fn()
            self.schedule(self.ms + period, tick)

        self.schedule(period, tick)
        if isinstance(getattr(fn, "__self__", None), coordination.Coordinator):
            fn.__self__.clock = lambda: self.ms / 1000

    def publish(self, topic, msg, **kwargs):
        if topic == P.JOINT_PLAN and self.attempt == 0:
            action, = msg["actions"]
            self.terminal = dict(type="FALLBACK", value=action["value"],
                                 fallback_reason=action["stage"], elapsed_ms=msg["elapsed_ms"])
        if topic == P.NEG_TRACE:
            self.events.append((topic, msg))
            if msg["type"] in ("SUBMIT", "FALLBACK"):
                assert self.terminal is None
                self.terminal = msg
            return
        if topic == P.NEG_START:
            self.attempt = msg["attempt"]
            if not self.early:
                msg = dict(msg, full_range=False)
        if topic == P.NEG_RESULT and msg["reason"] != "协商超时":
            self.completed += 1
        delay = self.delays.get((self.attempt, topic, msg.get("sender", "")), 0)
        self.schedule(self.ms + delay, self.deliver, topic, msg)

    def fan(self, value):
        self.arb.state["hvac.fan"] = self.cabin.device["hvac.fan"] = value
        self.send(P.DEVICE_STATE, {"state": self.arb.state.copy()})

    def deliver(self, topic, msg):
        if self.drop_before and topic == P.NEG_START and msg["attempt"] == 2:
            self.fan(self.case["final_fan"])
        if not self.drop_before and topic == P.NEG_CANDIDATE:
            self.fan(self.case["final_fan"])
        self.send(topic, msg)
        if topic == P.DECISION and msg.get("stage"):
            assert msg["outcome"] in ("unchanged", "executed")
            self.replies += 1

    def run(self, group, arrivals, stall=0):
        c = self.case
        self.arb = arbiter.register_handlers(self, distributed=True)
        coordinator.register_handlers(self)
        for req in group:
            negotiation.participate(self, req["source"])
        self.cabin = simulator.Cabin()
        simulator.register_actuator(self, self.cabin)
        self.arb.state[LIGHT] = self.cabin.device[LIGHT] = c["current"]
        self.fan(c["fan"])
        self.send(P.DRIVER_STATE, {"level": c["level"]})
        for req, at in zip(group, arrivals):
            self.schedule(at, self.send, P.CMD_REQUEST_ALL, dict(req, ts=at))
        while not self.replies:
            at, _, fn, args = heapq.heappop(self.heap)
            # Stall only timer service after all three simultaneous arrivals.
            self.ms = max(at, stall) if at else at
            if self.ms > 2500:
                raise RuntimeError("Missing primary decision")
            fn(*args)
        end = self.terminal
        assert end and self.replies == 1 and end["value"] == self.cabin.device[LIGHT]
        reason = end.get("fallback_reason") or ""
        value = end["value"]
        lo, hi = group[1]["concession"]
        floor = 70 if c["level"] == "asleep" or c["final_fan"] < 4 else 60
        return dict(started=self.attempt, completed=self.completed,
                    submit=int(end["type"] == "SUBMIT"), timeout=int(reason in
                    ("超过协商总时限", "协商超时", "超时回退")), reason=reason, ms=end["elapsed_ms"],
                    value=value, joint=int(floor <= value <= 80 and lo <= value <= hi))


def replay(case, profile, seed, *, upper=70, early=True, drop_before=False,
           arrivals=(0, 0, 0), stall=0):
    bus = VirtualBus(case, profile, seed, early, drop_before)
    with ExitStack() as stack:
        for module in (arbiter, coordination, coordinator, negotiation, simulator):
            stack.enter_context(patch.object(module, "now_ms", lambda: int(bus.ms)))
        return bus.run(requests(case, 60, upper), arrivals, stall)


def configs():
    base = Config()
    yield "default", base
    for name, options in {
        "window": (20, 50, 150, 200),
        "phase": (75, 100, 200, 250),
        "budget": (300, 700, 1000),
        "rounds": (1, 2, 4, 5),
        "collect_limit": (200, 400),
        "reserve": (0, 25, 100),
    }.items():
        for v in options:
            yield name, replace(base, **{name: v})


def trials():
    cases = list(inputs())
    for axis, cfg in configs():
        with parameters(cfg):
            if axis == "collect_limit":
                continue  # Tested separately with actual timer stalls.
            for profile in ("fast", "jitter", "slow"):
                for i, c in enumerate(cases):
                    result = replay(c, profile, SEED + i)
                    yield dict(axis=axis, **asdict(cfg), profile=profile, scene=c["scene"],
                               trial=c["trial"], spread_ms=0, **result)
            if axis in ("default", "window"):
                for i, c in enumerate(cases):
                    rng = Random(SEED + i)
                    gap = rng.randint(0, 120)
                    times = [0, rng.randint(0, gap), gap]
                    rng.shuffle(times)
                    # Count split batches explicitly. Do not score a partial group as a 3-way vote.
                    result = (replay(c, "fast", SEED + i, arrivals=times)
                              if gap < cfg.window else dict(reason="split"))
                    yield dict(axis=axis, **asdict(cfg), profile="spread", scene=c["scene"],
                               trial=c["trial"], spread_ms=gap, **result)


def summarize(rows):
    keys = ["axis", *asdict(Config()), "profile"]
    for key, items in groupby(rows, key=lambda x: tuple(x[k] for k in keys)):
        data = list(items)
        full = [x for x in data if x["reason"] != "split"]
        ms = sorted(x["ms"] for x in full)
        metrics = ("submit", "timeout", "joint")
        counts = {k: sum(x[k] for x in full) for k in metrics}
        yield dict(zip(keys, key), n=len(data), collected=len(full),
                   **counts, collection_rate=round(len(full)/len(data), 6),
                   **{k+"_rate": round(counts[k]/len(full), 6) for k in metrics},
                   **{k: round(mean(x[k] for x in full), 3) for k in ("started", "completed", "ms")},
                   p95_ms=ms[math.ceil(.95 * len(ms))-1])


def stalls():
    # A collection stall bypasses distributed negotiation. Record the actual plan stage.
    c = next(inputs())
    for limit in (200, 300, 400):
        for lag in (100, 199, 200, 250, 299, 300, 350, 399, 400):
            with parameters(Config(collect_limit=limit)):
                row = replay(c, "fast", SEED, stall=lag)
                yield dict(limit=limit, lag=lag, **row)


def main(out):
    out.mkdir(exist_ok=True, parents=True)
    rows = list(trials())
    save(out, "timing_raw", rows)
    save(out, "timing", summarize(rows))
    save(out, "collection_stall", stalls())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=OUT)
    main(parser.parse_args().out)
