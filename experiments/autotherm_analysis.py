"""Vehicle thermal sensation analysis. Run autotherm_extract.mjs first."""
import csv
import json
from pathlib import Path
import numpy as np

root=Path(__file__).resolve().parent
out=root/'results/autotherm'
audit=json.loads((out/'audit.json').read_text())
w=np.genfromtxt(root/'data/autotherm/windows.csv',delimiter=',',names=True,dtype=None,encoding='utf8')
assert len(w)==sum(v['count'] for s in audit['splits'].values() for v in s['windows'].values())
assert not set(w['subject'][w['split']=='train']) & set(w['subject'][w['split']=='test'])
assert np.isfinite(w['temp_c']).all() and np.isfinite(w['rh_pct']).all()


def save(name,rows):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def weights(a):
    ids,idx,n=np.unique(a['subject'],return_inverse=True,return_counts=True)
    return 1/(len(ids)*n[idx])


def quant(a,key='temp_c'):
    i=np.argsort(a[key])
    cdf=weights(a)[i].cumsum()
    return a[key][i[np.searchsorted(cdf+1e-12,[.1,.5,.9])]]


def rate(a,mask):
    return round(float(weights(a) @ mask),6) if len(a) else None


def check(a,band,width):
    z=abs(a['label'])<=width
    inside=(a['temp_c']>=band[0]) & (a['temp_c']<=band[1])
    return dict(n=len(a),neutral=int(z.sum()),inside=int(inside.sum()),hits=int((z&inside).sum()),
                people_inside=len(set(a['subject'][inside])),coverage=rate(a[z],inside[z]),
                neutral_given_inside=rate(a[inside],z[inside]),neutral_given_outside=rate(a[~inside],z[~inside]),
                base=rate(a,z))


def subset(split,sec=30):
    return w[(w['split']==split)&(w['seconds']==sec)]


def profile(a):
    lo,mid,hi=quant(a)
    return dict(people=len(set(a['subject'])),windows=len(a),p10=lo,median=mid,p90=hi,
                humidity_median=quant(a,'rh_pct')[1])


stats,validation,people,bylabel,bins=[],[],[],[],[]
for sec in (10,30,60):
    for width in (0,1):
        train=subset('train',sec)
        lo,mid,hi=quant(train[abs(train['label'])<=width])
        for split in ('train','test'):
            a=subset(split,sec)
            stats.append(dict(sec=sec,width=width,split=split,**profile(a[abs(a['label'])<=width])))
            for name,band in [('train_p10_p90',(lo,hi)),('24pm1',(23,25)),('24pm2',(22,26)),
                              ('median_pm2',(mid-2,mid+2))]:
                validation.append(dict(sec=sec,width=width,split=split,method=name,low=band[0],high=band[1],
                                       **check(a,band,width)))
for split in ('train','test'):
    a=subset(split)
    for pid in np.unique(a['subject']):
        b=a[a['subject']==pid]
        z=b[b['label']==0]
        people.append(dict(split=split,subject=pid,total=len(b),neutral=len(z),
                           median=np.median(z['temp_c']) if len(z) else None,
                           min_c=min(b['temp_c']),max_c=max(b['temp_c'])))
    for label in range(-3,4):
        b=a[a['label']==label]
        if len(b):
            bylabel.append(dict(split=split,label=label,**profile(b)))
    for t in range(10,36,2):
        b=a[(a['temp_c']>=t)&(a['temp_c']<t+2)]
        if len(b):
            bins.append(dict(split=split,low=t,high=t+2,subjects=len(set(b['subject'])),windows=len(b),
                             cool=rate(b,b['label']<0),neutral=rate(b,b['label']==0),warm=rate(b,b['label']>0)))
for name,records in [('profiles',stats),('validation',validation),('participants',people),
                     ('by_label',bylabel),('bins',bins)]:
    save(name,records)
train=subset('train')
z=train[train['label']==0]
save('leave_one_out',[dict(omitted=pid,**profile(z[z['subject']!=pid])) for pid in np.unique(train['subject'])])

# Predict each training participant using the other 15 only.
cv=[]
for pid in np.unique(train['subject']):
    held=train[train['subject']==pid]
    lo,mid,hi=quant(z[z['subject']!=pid])
    for method,band in [('train_p10_p90',(lo,hi)),('24pm2',(22,26)),('median_pm2',(mid-2,mid+2))]:
        cv.append(dict(subject=pid,method=method,low=band[0],high=band[1],**check(held,band,0)))
save('cv_validation',cv)
for method in ('train_p10_p90','24pm2','median_pm2'):
    rows=[r for r in cv if r['method']==method]
    print(method, 'coverage',np.mean([r['coverage'] for r in rows]),
          'inside',sum(r['inside']>0 for r in rows),
          'neutral share',np.mean([r['neutral_given_inside'] for r in rows if r['inside']]))

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

plt.rcParams.update({'font.sans-serif':['PingFang SC','Heiti SC','Noto Sans CJK SC','DejaVu Sans'],
                     'font.size':11,'text.color':'#163249','axes.labelcolor':'#344d64',
                     'axes.spines.top':False,'axes.spines.right':False,'axes.spines.left':False,
                     'ytick.major.size':0,'axes.unicode_minus':False})
fig,ax=plt.subplots(1,2,figsize=(12,6),gridspec_kw={'width_ratios':[1,1.18]})
fig.subplots_adjust(left=.09,right=.965,top=.77,bottom=.21,wspace=.26)
fig.text(.05,.92,'AutoTherm   /   车内实测温度与热感觉',fontsize=20,weight=600)
fig.text(.05,.85,'30 秒非重叠窗口，按参与者等权统计。横线为第 10 至第 90 百分位，圆点为中位数。',color='#536f80')
for j,(split,color,legend) in enumerate([('train','#006e72','训练集'),('test','#cf582e','测试集')]):
    a=[r for r in bylabel if r['split']==split]
    y=np.array([r['label'] for r in a])+.10-j*.20
    ax[0].hlines(y,[r['p10'] for r in a],[r['p90'] for r in a],color=color,lw=3)
    ax[0].scatter([r['median'] for r in a],y,color=color,label=legend,zorder=4,s=39,edgecolor='white')
    b=[r for r in bins if r['split']==split]
    ax[1].plot([r['low']+1 for r in b],[100*r['neutral'] for r in b],color=color,marker='o',label=legend)
ax[0].set_yticks(range(-3,4),['冷','凉','稍凉','舒适','稍暖','暖','热'])
ax[0].set_title('A    各热感觉等级下的温度分布',loc='left',pad=15)
ax[1].set_title('B    各温度段中标签为舒适的比例',loc='left',pad=15)
ax[1].set_yticks(range(0,101,20),[str(x)+'%' for x in range(0,101,20)])
for a in ax:
    a.grid(axis='x',color='#e0e8ee')
    a.set_axisbelow(True)
    a.set_xlabel('车内环境温度（℃）')
    a.legend(frameon=False,loc='upper left')
fig.text(.05,.055,'B 图按 2℃ 分组，以组中点定位。各组样本量不同，测试集只有 4 人。横轴为环境传感器读数，不能直接换算为空调设定值。',fontsize=10)
for ext in ['pdf','png']:
    fig.savefig(out/('temperature.'+ext),dpi=180)
