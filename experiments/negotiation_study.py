"""Paired lighting sensitivity and negotiation ablations. No connection to a live broker."""
import argparse
import csv
import math
import random
import statistics as st
import sys
from collections import defaultdict, deque
from pathlib import Path
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'backend'))
from cockpit import arbiter, coordination, coordinator, negotiation, protocol as P, simulator
from cockpit.agents.environment import EnvironmentPolicy, proposals

OUT = HERE / 'results/negotiation'
LIGHT = 'cabin_light.brightness'
GRID = (40, 50, 60, 70, 80)
SCENES = ('stable', 'low_fan', 'asleep', 'fan_drop', 'too_dark', 'exact')
METHODS = ('M1', 'M2', 'M3', 'M4', 'M4_fixed_weights')
SEED = 20261221


def inputs():
    rng = random.Random(SEED)
    for scene in SCENES:
        for i in range(100):
            fan = rng.randint(1, 3) if scene == 'low_fan' else rng.randint(4, 7)
            yield dict(scene=scene, trial=i, lux=rng.randint(0, 99),
                       current=rng.randrange(0, 101, 10), fan=fan,
                       final_fan=rng.randint(1, 3) if scene == 'fan_drop' else fan,
                       level='asleep' if scene == 'asleep' else 'tired')


def requests(c, lower, upper):
    policy = EnvironmentPolicy()
    policy.driver_level = c['level']
    policy.sensors['ambient_light'] = {'value': c['lux']}
    d, e = proposals(policy)[LIGHT]
    d.update(source='driver_monitor', acceptable=[lower, 90])
    # Mirror the local parser's fuzzy light requests and one exact manual request.
    value, normal, wide = {
        'too_dark': (70, [50, 90], [40, 90]),
        'exact': (30, [30, 30], [30, 30]),
    }.get(c['scene'], (10, [10, 40], [10, upper]))
    p = arbiter.make_request('passenger', 'passenger_explicit', 'cabin_light', 'brightness', value, 'experiment')
    p.update(acceptable=normal, concession=wide)
    return [d, p, e]


class Bus:
    """FIFO delivery to real callbacks. Advance the batch window without sleeping."""
    def __init__(self):
        self.handlers = defaultdict(list)
        self.events = []
        self.queue = deque()
        self.timers = {}

    def on(self, topic):
        def add(fn):
            self.handlers[topic].append(fn)
            return fn
        return add

    def every(self, interval, fn):
        self.timers[interval] = fn

    def publish(self, topic, msg, **kwargs):
        self.queue.append((topic, msg))

    def send(self, topic, msg):
        self.events.append((topic, msg))
        for fn in self.handlers[topic]:
            fn(topic, msg)
        if topic == P.CMD_EXEC.format(device='cabin_light'):
            for fn in self.handlers[P.CMD_EXEC_ALL]:
                fn(topic, msg)


def distributed(c, group, fixed, *, retry=False, protect=False):
    bus = Bus()
    arb = arbiter.register_handlers(bus, distributed=True)
    coordinator.register_handlers(bus, protect=protect)
    for req in group:
        negotiation.participate(bus, req['source'])
    cabin = simulator.Cabin()
    simulator.register_actuator(bus, cabin)
    arb.state[LIGHT] = cabin.device[LIGHT] = c['current']

    def fan(value):
        arb.state['hvac.fan'] = cabin.device['hvac.fan'] = value
        bus.send(P.DEVICE_STATE, {'state': arb.state.copy()})

    fan(c['fan'])
    bus.send(P.DRIVER_STATE, {'level': c['level']})
    if 'co2' in c:
        bus.send(P.SENSOR.format(name='co2'), {'value': c['co2']})
        bus.send(P.PASSENGER_STATE, {'resting': c['resting']})
    # Registered timer is Coordinator.tick. Only this instance's collection clock is virtual.
    batch = bus.timers[coordination.WINDOW/4].__self__
    batch.retry_enabled = retry  # original benchmark has no refresh
    batch.clock = lambda: 100.
    for req in group:
        bus.send(P.CMD_REQUEST_ALL, req)
    batch.clock = lambda: 100.101
    batch.tick()
    while bus.queue:
        topic, msg = bus.queue.popleft()
        if topic == P.NEG_START and 'expected_scene' in c:
            assert msg['scene'] == c['expected_scene']
        if topic == P.NEG_START and fixed:
            msg = dict(msg, scene='normal')  # change optimization weights only
        if topic == P.NEG_CANDIDATE:
            fan(c['final_fan'])
        bus.send(topic, msg)
    trace = [m for t, m in bus.events if t == P.NEG_TRACE]
    terminal, = [m for m in trace if m['type'] in ('SUBMIT', 'FALLBACK')]
    primary, = [m for t, m in bus.events if t == P.DECISION and m.get('stage')]
    assert primary['outcome'] in ('executed', 'unchanged')
    assert terminal['value'] == primary['value'] == cabin.device[LIGHT]
    attempts = [m for t, m in bus.events if t == P.NEG_START]
    limit = coordination.MAX_ATTEMPTS if retry else 1
    assert 1 <= len(attempts) <= limit
    reason, = [m['detail'] for m in trace if m['type'] == 'INFORM'
               and m['negotiation_id'] == terminal['negotiation_id']]
    assert reason in ('全部参与方确认', '各方没有共同范围', '参与方拒绝候选值'), reason
    return terminal['value'], terminal['type'] == 'SUBMIT', ('重协商/' if len(attempts) > 1 else '') + reason


def select(c, group, mode):
    if mode == 'M1':
        return group[0]['value'], None, '固定优先级'
    if mode in ('M2', 'M3'):
        if mode == 'M2':
            group = [dict(r, concession=r['acceptable']) for r in group]
        v, stage = coordination.negotiate(group, coordination.WEIGHTS['fatigue'], None, c['current'])
        return v, stage != '固定优先级', stage
    return distributed(c, group, mode == 'M4_fixed_weights')


def trial(c, mode, lower=60, upper=70):
    group = requests(c, lower, upper)
    start = perf_counter_ns()
    v, success, reason = select(c, group, mode)
    us = (perf_counter_ns()-start)/1000
    d, p, e = group
    tight = c['final_fan'] < 4 or c['level'] == 'asleep'
    floor = max(lower, 70 if tight else 0)
    p_lo, p_hi = p['concession']
    joint = floor <= v <= 90 and p_lo <= v <= p_hi and 0 <= v <= 80
    # Keep the reference envelope fixed across the parameter sweep.
    ref_floor = 70 if tight else 60
    ref_hi = 70 if c['scene'] not in ('too_dark', 'exact') else p_hi
    errors = [abs(r['value']-v) for r in group]
    return dict(**c, mode=mode, lower=lower, upper=upper, env=e['value'], driver=d['value'],
                passenger=p['value'], chosen=v, reason=reason, agreed=None if success is None else int(success),
                fallback=None if success is None else int(not success), joint=int(joint),
                reference=int(ref_floor <= v <= 80 and p_lo <= v <= ref_hi),
                driver_breach=int(not floor <= v <= 90), passenger_miss=int(not p_lo <= v <= p_hi),
                driver_error=errors[0], passenger_error=errors[1], env_error=errors[2],
                mae=round(st.mean(errors), 6), changed=int(c['current'] != v),
                movement=abs(c['current']-v), local_us=round(us, 3))


def summarize(rows, fields):
    buckets = defaultdict(list)
    for r in rows:
        buckets[tuple(r[k] for k in fields)].append(r)
    for key, items in buckets.items():
        result = dict(zip(fields, key), n=len(items))
        for metric in ('agreed', 'fallback', 'joint', 'reference', 'driver_breach', 'passenger_miss',
                       'driver_error', 'passenger_error', 'env_error', 'mae', 'changed', 'movement', 'local_us'):
            vals = [r[metric] for r in items if r[metric] is not None]
            result[metric] = round(st.mean(vals), 5) if vals else None
        result['sd_mae'] = round(st.stdev(r['mae'] for r in items), 5)
        result['p95_local_us'] = sorted(r['local_us'] for r in items)[math.ceil(.95*len(items))-1]
        yield result


def save(out, name, records):
    rows = list(records)
    with (out / (name+'.csv')).open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=OUT)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    cases = list(inputs())
    sample = [c for c in cases if c['scene'] in SCENES[:4] and c['trial'] < 25]
    grid = [trial(c, 'M4', d, p) for d in GRID for p in GRID for c in sample]
    paired = [trial(c, m) for c in cases for m in METHODS]
    assert len(grid) == 2500 and len(paired) == 3000
    assert all(r['joint'] == r['agreed'] for r in grid if r['upper'] < 80)
    assert all(not r['driver_breach'] for r in grid+paired if r['mode'].startswith('M4'))
    save(out, 'grid_trials', grid)
    save(out, 'grid', summarize(grid, ['lower', 'upper']))
    save(out, 'ablation_trials', paired)
    save(out, 'ablation', summarize(paired, ['mode']))
    save(out, 'by_scene', summarize(paired, ['scene', 'mode']))
    print('grid:', len(grid), 'paired:', len(paired), 'seed:', SEED)


if __name__ == '__main__':
    main()
