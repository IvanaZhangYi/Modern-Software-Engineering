"""Rebuild figures from saved trials and verify paired inputs independently."""
import argparse
import csv
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Rectangle

plt.rcParams.update({'font.family':'sans-serif', 'font.sans-serif':['PingFang SC','Heiti SC','Noto Sans CJK SC','SimHei','DejaVu Sans'],
                     'font.size':11, 'text.color':'#1e3347','axes.labelcolor':'#364f61',
                     'axes.titlecolor':'#1e3347','xtick.color':'#364f61','ytick.color':'#364f61',
                     'axes.spines.top':False,'axes.spines.right':False,'axes.spines.bottom':False,
                     'axes.spines.left':False,'xtick.major.size':0,'ytick.major.size':0})
TEAL='#007b79'
ORANGE='#cb582a'
GRID = [40,50,60,70,80]


def read(path):
    with path.open(encoding='utf-8-sig') as fp:
        return list(csv.DictReader(fp))


def validate(out):
    grid = read(out/'grid_trials.csv')
    ablation = read(out/'ablation_trials.csv')
    def check(rows, keys, n):
        seen = Counter()
        for row in rows:
            seen[tuple(row[k] for k in keys)] += 1
            value = int(row['chosen'])
            assert 0 <= value <= 100
            assert abs(sum(abs(value-int(row[k])) for k in ['driver','passenger','env'])/3-float(row['mae'])) < 1e-5
        assert set(seen.values()) == {n}
    check(grid, ['scene','trial','fan','final_fan','current','lux'], 25)
    check(ablation, ['scene','trial','fan','final_fan','current','lux'], 5)
    assert len(grid)==2500 and len(ablation)==3000
    # At the default pair both experiments must return exactly the same actions.
    common = {(r['scene'],r['trial']):r['chosen'] for r in ablation if r['mode']=='M4'}
    for r in grid:
        if (r['lower'],r['upper'])==('60','70'):
            assert common[r['scene'],r['trial']] == r['chosen']


def save(fig, path):
    fig.savefig(path.with_suffix('.png'),dpi=180,facecolor='white')
    fig.savefig(path.with_suffix('.pdf'),facecolor='white')
    plt.close(fig)


def heatmap(out):
    cells={(int(r['lower']),int(r['upper'])):r for r in read(out/'grid.csv')}
    fig, axes = plt.subplots(1,2,figsize=(10.6,5.8))
    fig.subplots_adjust(left=.09,right=.98,bottom=.22,top=.79,wspace=.22)
    fig.text(.05,.925,'灯光协商  /  参数敏感性',fontsize=19,weight='bold')
    fig.text(.05,.865,'每格复用 100 个情境，橙框为当前参数（60%，70%）',color='#526c7c')
    cmap=LinearSegmentedColormap.from_list('sea',['#f1f5f8','#9fdad2','#005e64'])
    for ax,field,title in zip(axes,['agreed','reference'],['A   协议达成率','B   按原始规则复核的符合率']):
        a=[[float(cells[d,p][field])*100 for p in GRID] for d in GRID]
        ax.imshow(a, vmin=0,vmax=100,cmap=cmap,aspect='auto')
        ax.set_xticks(range(5),GRID)
        ax.set_yticks(range(5),GRID)
        ax.set_xlabel('乘客让步上限（%）')
        ax.set_ylabel('驾驶员亮度下限（%）')
        ax.set_title(title,loc='left',pad=10,fontsize=13)
        for i,row in enumerate(a):
            for j,v in enumerate(row):
                ax.text(j,i,f'{v:.0f}%',ha='center',va='center',color='white' if v>=75 else '#163349')
        ax.add_patch(Rectangle((2.53,1.53),.94,.94,fill=False,lw=2.4,ec=ORANGE))
    fig.text(.05,.045,'固定参照沿用驾驶员下限 60%（受限时 70%）、乘客上限 70%。符合率不代表真人接受率。',fontsize=10)
    save(fig,out/'sensitivity')


def bars(out):
    rows=read(out/'ablation.csv')
    names=['M1  固定优先级','M2  初始范围','M3  静态让步','M4  完整协商','M4  固定权重']
    fig,axes=plt.subplots(1,3,figsize=(11.8,4.9),sharey=True)
    fig.subplots_adjust(left=.165,right=.98,bottom=.2,top=.75,wspace=.13)
    fig.text(.045,.90,'相同情境下的五种决策策略',fontsize=19,weight='bold')
    fig.text(.045,.83,'每组 600 次  /  6 类情境等权  /  三方按决策结束时的范围复核',color='#526c7c')
    for ax,key,title in zip(axes,['joint','driver_breach','mae'],['三方同时满足率（%）','低于驾驶员下限（%）','平均目标偏差（百分点）']):
        ax.set_title(title,loc='left',fontsize=12)
        limit=45 if key=='mae' else 100
        ax.set_xlim(0,limit)
        for i,r in enumerate(rows):
            v=float(r[key])*(1 if key=='mae' else 100)
            ax.barh(i,limit,height=.52,color='#eff3f6')
            ax.barh(i,v,height=.52,color=ORANGE if key=='driver_breach' else TEAL if i==3 else '#7195af')
            ax.text(v+limit*.018,i,f'{v:.1f}',va='center',fontsize=10)
        ax.set_xticks([])
        ax.set_yticks(range(5),names)
    axes[0].invert_yaxis()
    fig.text(.045,.064,'M3 的平均偏差最低，但有一半结果低于最新下限。M4 复核最新状态后，该比例降至 0%。',fontsize=10)
    save(fig,out/'ablation')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=Path(__file__).parent/'results/negotiation')
    out=parser.parse_args().out
    validate(out)
    heatmap(out)
    bars(out)
