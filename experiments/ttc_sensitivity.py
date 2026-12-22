"""Offline paired TTC sweep. Run with backend/.venv/bin/python -B experiments/ttc_sensitivity.py."""
from pathlib import Path
from itertools import product
import csv, sys
import numpy as np
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / 'backend'))
from cockpit.agents import safety

OUT = ROOT/'results'/'ttc_sensitivity'
OUT.mkdir(parents=True, exist_ok=True)
GRID = [g for g in product([3,3.5,4,4.5,5],[2,2.2,2.5,2.7,3],[1,1.2,1.4,1.6,1.8]) if g[0]>g[1]]
BASE = (4,2.5,1.4)

def write(name, rows):
    with (OUT/name).open('w', newline='') as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def batch(seed, n=3000):
    rng = np.random.default_rng(seed)
    kind = np.repeat(np.arange(4), n)
    def draw(a,b):
        return rng.uniform(a,b,len(kind))
    # Speeds m/s. Lead braking stops at zero. Recovery reaches ego speed.
    v = draw(18,33)
    c = np.choose(kind,[draw(4,17),draw(0,3),draw(4,15),np.zeros_like(v)])
    a = np.choose(kind,[0,draw(3,8),-draw(1.5,4),0])
    duration = np.where(a>0,v-c,c)/np.maximum(abs(a),1e-9)
    gap = np.choose(kind,[c*draw(2,9),draw(15,85),draw(1,26)+c*duration/2,draw(10,65)])
    t = np.arange(0,16.01,.1)[None,:]
    u = np.minimum(t,duration[:,None])
    d = gap[:,None]-c[:,None]*t-a[:,None]*u*(t-u/2)
    closing = c[:,None]+a[:,None]*u
    hazard = (d<=0).any(axis=1)
    assert np.array_equal(hazard,kind<2)
    # Match safety.ttc including near-zero closing speed. Mask post-impact.
    ttc = np.full_like(d,np.inf)
    np.divide(d,closing,out=ttc,where=(closing>.1)&(d>0))
    for i,j in zip(*np.where(d>0)):
        assert safety.ttc(float(d[i,j]),float(closing[i,j])) == ttc[i,j]
    normal = draw(.7,1.5)
    extra = draw(.3,1.1)
    return kind,v,t,d,ttc,hazard,normal,extra

def run(seed, shift=0, strength=1):
    kind,v,t,d,ttc,h,normal,extra = batch(seed)
    rows, details = [], []
    cache = {}
    for w,k,f in GRID:
        # Process-local constants only. No bus, device, or config writes.
        safety.WARN_TTC,safety.CRITICAL_TTC,safety.INATTENTIVE_FACTOR = w,k,f
        row = dict(w=w,k=k,f=f)
        for state in ['normal','distracted']:
            delay = normal if state=='normal' else normal+extra+shift
            for tier,limit,brake in zip(['first','critical'],safety.thresholds(state),[3.5,7]):
                key = state,tier,limit
                if key not in cache:
                    hit = ttc<=limit
                    fired = hit.any(axis=1)
                    idx = hit.argmax(axis=1)
                    for x in ttc[np.arange(len(h)),idx][fired]:
                        assert safety.risk_level(float(x),state) in (['warning','critical'] if tier=='first' else ['critical'])
                    start = np.where(fired,t[0,idx]+delay,np.inf)
                    # Independent counterfactual: brake only after this tier.
                    b = brake*strength
                    elapsed = np.maximum(0,t-start[:,None])
                    active = np.minimum(elapsed,v[:,None]/b)
                    remaining = d+b*active*(elapsed-active/2)
                    failed = (remaining<=0).any(axis=1)
                    cache[key] = fired,failed
                fired,failed = cache[key]
                prefix = state+'_'+tier
                row[prefix+'_late'] = failed[h].mean()*100
                row[prefix+'_false'] = fired[~h].mean()*100
                row[prefix+'_miss'] = (~fired[h]).mean()*100
                for i,name in enumerate(['closing','lead_brake','recovery','steady']):
                    m = kind==i
                    details.append(dict(w=w,k=k,f=f,state=state,tier=tier,scene=name,
                                        n=int(m.sum()),triggered=int(fired[m].sum()),
                                        collisions_after_response=int(failed[m].sum())))
        for suffix in ['late','false','miss']:
            row[suffix] = np.mean([val for key,val in row.items() if key.endswith('_'+suffix)])
        for cost in [1,2,5,10]:
            row['score'+str(cost)] = (cost*row['late']+row['false'])/(cost+1)
        rows.append(row)
    return rows,details

def main():
    summary=[]
    for name,seed,shift,strength in [('train',1215,0,1),('test',1222,0,1),('slower',1222,.4,1),('weaker',1222,0,.75)]:
        rows,details = run(seed,shift,strength)
        write(name+'.csv',rows)
        write(name+'_counts.csv',details)
        if name=='train':
            winners = {c:min(rows,key=lambda r:r['score'+str(c)]) for c in [1,2,5,10]}
        for cost,best in winners.items():
            score = 'score'+str(cost)
            for label,g in [('selected',tuple(best[x] for x in 'wkf')),('current',BASE),('alt',(4,2.7,1.4))]:
                r = next(r for r in rows if tuple(r[x] for x in 'wkf')==g)
                summary.append(dict(dataset=name,cost=cost,choice=label,w=g[0],k=g[1],f=g[2],
                                    late=r['late'],false=r['false'],score=r[score]))
    write('summary.csv',summary)

if __name__=='__main__':
    try:
        main()
    finally:
        safety.WARN_TTC,safety.CRITICAL_TTC,safety.INATTENTIVE_FACTOR = BASE
