"""Paired sweep of ideal brightness, keeping all acceptance bounds fixed."""
from collections import defaultdict
from statistics import mean
from negotiation_study import HERE, inputs, requests, distributed, save

OUT = HERE / 'results/lighting_targets'
METHODS = ('priority', 'fixed', 'dynamic', 'protected')
TARGETS = (80, 60, 65, 70, 75, 85, 90)


def sweep():
    for c in inputs():
        for mode in METHODS:
            for target in TARGETS:
                group = requests(c, 60, 70)
                d, p, e = group
                d['value'] = target
                if mode == 'priority':
                    x, agreed, reason = target, None, '固定优先级'
                else:
                    x, agreed, reason = distributed(c, group, mode == 'fixed', retry=True,
                                                     protect=mode == 'protected')
                if target == 80:
                    reference = x
                lower = 70 if c['level'] == 'asleep' or c['final_fan'] < 4 else 60
                driver = lower <= x <= 90
                joint = driver and p['concession'][0] <= x <= p['concession'][1] and 0 <= x <= 80
                assert not agreed or joint
                yield dict(**c, mode=mode, target=target, passenger=p['value'], env=e['value'],
                           output=x, reason=reason, agreed=agreed, joint=joint, driver_breach=not driver,
                           changed=x != reference, driver_error=abs(x-target),
                           passenger_error=abs(x-p['value']), env_error=abs(x-e['value']))


def summary(rows, keys):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in keys)].append(row)
    for key, samples in sorted(groups.items()):
        result = dict(zip(keys, key), n=len(samples))
        for metric in ('agreed', 'joint', 'driver_breach', 'changed', 'output',
                       'driver_error', 'passenger_error', 'env_error'):
            values = [r[metric] for r in samples if r[metric] is not None]
            result[metric] = round(mean(values), 6) if values else None
        yield result


if __name__ == '__main__':
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=OUT)
    out = parser.parse_args().out
    rows = list(sweep())
    out.mkdir(exist_ok=True, parents=True)
    save(out, 'raw', rows)
    save(out, 'summary', summary(rows, ('mode', 'target')))
    save(out, 'scenes', summary(rows, ('mode', 'target', 'scene')))
