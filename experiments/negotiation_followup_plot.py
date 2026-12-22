"""Plot and validate saved paired results. Run after negotiation_followup.py."""
import argparse
from collections import defaultdict
from pathlib import Path
from negotiation_figures import read, save, plt, TEAL, ORANGE

parser=argparse.ArgumentParser()
parser.add_argument('--out',type=Path,default=Path(__file__).parent/'results/negotiation_followup')
out=parser.parse_args().out
pairs=defaultdict(list)
for r in read(out/'limits_raw.csv'):
    pairs[r['trial']].append(r)
assert len(pairs)==2000
for pair in pairs.values():
    assert len(pair)==4
    assert len({tuple(r[k] for k in ('driver','passenger','environment','cap','current','scene')) for r in pair})==1
    assert [(r['retry'],r['upper']) for r in pair]==[('0','70'),('0','80'),('1','70'),('1','80')]
    assert all(int(r['value']) >= (60 if r['scene']=='stable' else 70) for r in pair)
a=read(out/'ablation_raw.csv')
assert len(a)==3600
for pre,post in zip(a[4::6],a[5::6]):
    assert (pre['mode'], post['mode']) == ('M5', 'M5_retry')
    fields = ('scene', 'trial', 'lux', 'current', 'fan', 'final_fan', 'level')
    assert all(pre[k] == post[k] for k in fields)
    for row in (pre, post):
        floor = 70 if row['level'] == 'asleep' or int(row['final_fan']) < 4 else 60
        assert floor <= int(row['value']) <= 100
        assert row['breach'] == '0' and row['joint'] in ('0', '1')
w=read(out/'weights_raw.csv')
assert len(w)==12000
assert all(r['changed']=='0' for r in w if r['scene']=='normal' or r['band']=='point')
assert len(read(out/'contexts_raw.csv'))==1200
fig,ax=plt.subplots(1,2,figsize=(11,5.3))
fig.subplots_adjust(left=.105,right=.98,top=.73,bottom=.22,wspace=.39)
fig.text(.05,.90,'灯光协商  /  放宽上限与切换权重的影响',fontsize=19,weight=600)
fig.text(.05,.825,'左侧比较开启重协商后的两组上限，右侧只替换求解器权重。单位均为亮度百分点。',color='#526c7c')
def bars(panel,names,series,limit):
    for j,(title,color,values) in enumerate(series):
        h=.78/len(series)
        y=[i+(.5+j)*h-.39 for i in range(len(names))]
        panel.barh(y,values,color=color,height=h*.86,label=title)
        for p,v in zip(y,values):
            panel.text(v+.02*limit,p,f'{v:.2f}',va='center',fontsize=10)
    panel.set_xlim(0,limit)
    panel.set_xticks([])
    panel.set_yticks(range(len(names)),names)
    panel.invert_yaxis()
    panel.legend(loc='upper left',bbox_to_anchor=(0,-.01),frameon=False,ncol=2,fontsize=10)
limits=read(out/'limits.csv')[2:]
bars(ax[0],['驾驶员','乘客','环境'],[(label,color,[float(r[k+'_error']) for k in ('driver','passenger','env')])
    for label,color,r in zip(['上限 70%','上限 80%'],[TEAL,ORANGE],limits)],55)
ax[0].set_title('A   各方平均绝对偏差（越小越好）',loc='left',pad=11)
rows=read(out/'weights.csv')
bars(ax[1],['疲劳','休息','环境优先'],[(label,color,[float(r['gain']) for r in rows if r['band']==band and r['scene']!='normal'])
    for label,color,band in [('40%–80%',TEAL,'wide'),('60%–70%',ORANGE,'narrow')]],22)
ax[1].set_title('B   动态权重减少的主目标偏差',loc='left',pad=11)
fig.text(.05,.035,'合成情境。左图比较两档乘客授权上限，右图比较不同可行范围下的目标偏差。',fontsize=10)
save(fig,out/'comparison')
