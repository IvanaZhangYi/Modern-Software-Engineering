"""Paired follow-up. All targets and simulated tolerance limits are synthetic."""
import argparse
from collections import defaultdict
from pathlib import Path
from random import Random
from statistics import mean
from negotiation_study import (inputs, requests, distributed, coordination, save, SCENES)

OUT = Path(__file__).parent/'results/negotiation_followup'
SEED = 20261222
WEIGHTS = coordination.WEIGHTS


def summary(rows, keys, metrics):
    buckets = defaultdict(list)
    for r in rows:
        buckets[tuple(r[k] for k in keys)].append(r)
    for values, items in buckets.items():
        out = dict(zip(keys, values), n=len(items))
        for key in metrics:
            vals = [r[key] for r in items if r[key] is not None]
            out[key] = round(mean(vals), 6) if vals else None
        yield out


def ablate():
    for c in inputs():
        group = requests(c, 60, 70)
        for mode in ['M1','M2','M3','M4','M5','M5_retry']:
            if mode == 'M1':
                v, ok, reason = 80, None, '最高优先级'
            elif mode in ('M2','M3'):
                g = [dict(r, concession=r['acceptable']) for r in group] if mode=='M2' else group
                v, reason = coordination.negotiate(g, WEIGHTS['normal'], None, c['current'])
                ok = reason != '固定优先级'
            else:
                v, ok, reason = distributed(c, group, mode=='M4', retry=mode=='M5_retry')
            lo, hi = group[1]['concession']
            floor = 70 if c['level']=='asleep' or c['final_fan']<4 else 60
            yield dict(**c, mode=mode, value=v, reason=reason, agreed=None if ok is None else int(ok),
                       joint=int(floor<=v<=80 and lo<=v<=hi), breach=int(v<floor),
                       mae=mean(abs(r['value']-v) for r in group), movement=abs(v-c['current']))


def limits():
    rng = Random(SEED)
    for trial in range(2000):
        # Same draws reused across limits and retry settings; holdout cap never enters solver.
        d,p,e = rng.randint(70,100),rng.randint(10,40),rng.randint(10,80)
        cap = rng.randint(50,90)
        scene = SCENES[trial%4]
        c = dict(trial=trial, scene=scene, level='asleep' if scene=='asleep' else 'tired',
                 fan=2 if scene=='low_fan' else 5, final_fan=2 if scene in ('low_fan','fan_drop') else 5,
                 current=rng.randrange(101), lux=70)
        for retry in [False,True]:
            pair = []
            for upper in (70,80):
                group = requests(c,60,upper)
                group[0].update(value=d,acceptable=[60,100])
                group[1].update(value=p)
                group[2].update(value=e)
                v, ok, reason = distributed(c,group,False,retry=retry)
                floor = 70 if scene!='stable' else 60
                assert v >= floor
                pair.append(dict(**c,driver=d,passenger=p,environment=e,cap=cap,retry=int(retry),
                                 upper=upper,value=v,agreed=int(ok),reason=reason,
                                 within_cap=int(v<=cap),within_60=int(v<=60),within_70=int(v<=70),
                                 within_80=int(v<=80),driver_error=abs(v-d),passenger_error=abs(v-p),
                                 env_error=abs(v-e),mae=mean(abs(v-x) for x in (d,p,e))))
            for row in pair:
                yield dict(**row, changed=int(pair[0]['value']!=pair[1]['value']))


def contexts():
    """Replay actual proposer templates. Only fatigue produces a driver request."""
    rng = Random(SEED+2)
    states = [('normal','normal',600,False), ('rest','normal',600,True),
              ('air','normal',1200,False), ('fatigue','tired',600,False),
              ('air_rest','normal',1200,True), ('all','tired',1200,True)]
    for i in range(200):
        lux, current, fan = rng.randint(0,99), rng.randrange(101), rng.randint(1,7)
        for name,level,co2,resting in states:
            ctx = {'air_rest':'air','all':'fatigue'}.get(name,name)
            c = dict(trial=i, scene='too_dark' if i%2 else 'stable', level=level,
                     current=current, fan=fan, final_fan=fan, lux=lux, co2=co2,
                     resting=resting, expected_scene=ctx)
            group = requests(dict(c,level='tired'),60,70)
            if level=='normal':
                group = group[1:]
            fixed, ok1, _ = distributed(c,group,True,retry=True)
            dynamic, ok2, _ = distributed(c,group,False,retry=True)
            v = group[0 if ctx in ('fatigue','rest') else -1]['value']
            def err(x):
                return mean(abs(x-r['value']) for r in group) if ctx=='normal' else abs(x-v)
            yield dict(**c, case=name, fixed=fixed, dynamic=dynamic, agreed_fixed=int(ok1),
                       agreed_dynamic=int(ok2),changed=int(fixed!=dynamic),fixed_error=err(fixed),
                       dynamic_error=err(dynamic),gain=err(fixed)-err(dynamic))


def weights():
    # Solver-level counterfactual: identical soft objectives, only context weights change.
    rng = Random(SEED+1)
    for i in range(1000):
        targets = (rng.randint(70,100),rng.randint(10,50),rng.randint(10,80))
        current = rng.randrange(101)
        group = requests(dict(level='tired',lux=70,scene='stable'),60,70)
        for band, lo, hi in [('wide',40,80), ('narrow',60,70), ('point',70,70)]:
            for r,v,bounds in zip(group,targets,([lo,100],[10,hi],[0,80])):
                r.update(value=v, acceptable=bounds, concession=bounds)
            fixed, _ = coordination.negotiate(group,WEIGHTS['normal'],None,current)
            for scene,idx in [('normal',None),('fatigue',0),('rest',1),('air',2)]:
                dynamic,_ = coordination.negotiate(group,WEIGHTS[scene],None,current)
                assert lo<=fixed<=hi and lo<=dynamic<=hi
                def error(x, ids):
                    return mean(abs(x-targets[j]) for j in ids)
                main = range(3) if idx is None else [idx]
                others = [j for j in range(3) if j!=idx]
                yield dict(trial=i,band=band,scene=scene,driver=targets[0],passenger=targets[1],
                           env=targets[2],current=current,fixed=fixed,dynamic=dynamic,
                           changed=int(fixed!=dynamic),fixed_error=error(fixed,main),
                           dynamic_error=error(dynamic,main),gain=error(fixed,main)-error(dynamic,main),
                           other_cost=error(dynamic,others)-error(fixed,others),
                           mae_delta=error(dynamic,range(3))-error(fixed,range(3)),
                           improved=int(error(dynamic,main)<error(fixed,main)),
                           worse=int(error(dynamic,main)>error(fixed,main)))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=OUT)
    out=parser.parse_args().out
    out.mkdir(parents=True,exist_ok=True)
    for name,gen,keys,metrics in [
        ('ablation',ablate,['mode'],'agreed joint breach mae movement'),
        ('limits',limits,['retry','upper'],'agreed changed within_cap within_60 within_70 within_80 driver_error passenger_error env_error mae'),
        ('contexts',contexts,['case'],'changed agreed_fixed agreed_dynamic fixed_error dynamic_error gain'),
        ('weights',weights,['band','scene'],'changed fixed_error dynamic_error gain other_cost mae_delta improved worse')]:
        rows=list(gen())
        save(out,name+'_raw',rows)
        save(out,name,summary(rows,keys,metrics.split()))
        if name in ('limits','ablation'):
            save(out,name+'_scene',summary(rows,['scene']+keys,metrics.split()))
        print(name,len(rows))


if __name__=='__main__':
    main()
