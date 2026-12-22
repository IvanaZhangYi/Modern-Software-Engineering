"""Read existing paired synthetic results. No changes to runtime thresholds."""
import csv, math
from pathlib import Path
import matplotlib as mpl
mpl.use('Agg')
from matplotlib import pyplot as plt, font_manager as fm, patches
root=Path(__file__).resolve().parent
names=['test','slower','weaker']
def load(name):
    with (root/(name+'.csv')).open() as f:
        rows=[r for r in csv.DictReader(f) if float(r['w'])==4]
    out={(float(r['k']),float(r['f'])):(float(r['false']),float(r['late'])) for r in rows}
    assert len(rows)==len(out)==25
    return out
sets=list(map(load,names))
old=(2.5,1.4)
mean={p:tuple(sum(vals)/3 for vals in zip(*(s[p] for s in sets))) for p in sets[0]}
def frontier(d):
    return sorted((p for p,(a,b) in d.items() if not any(x<=a and y<=b and (x<a or y<b) for x,y in d.values())),key=d.get)
def analyze(d):
    line=frontier(d)
    x0,y1=d[line[0]]
    x1,y0=d[line[-1]]
    norm={p:((d[p][0]-x0)/(x1-x0),(d[p][1]-y0)/(y1-y0)) for p in line}
    # Signed perpendicular distance towards the origin from x+y=1.
    knee=max(line,key=lambda p:(1-sum(norm[p]))/math.sqrt(2))
    ideal=min(line,key=lambda p:math.hypot(*norm[p]))
    return line,knee,ideal
front,knee,ideal=analyze(mean)
eligible=[p for p in mean if all(s[p][1]<s[old][1] for s in sets)]
pick=min(eligible,key=mean.get)
assert pick in front and all(pick in frontier(s) for s in sets)
print('frontier, eligible, knee, ideal, pick',len(front),len(eligible),knee,ideal,pick)
with (root/'pareto.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f)
    w.writerow(['普通预警秒','严重预警秒','分心倍数','无碰撞告警率%','平均避碰失败率%','常规失败率%','反应延迟失败率%','制动减弱失败率%','平均前沿','常规前沿','延迟前沿','制动减弱前沿','三工况失败率均下降','标记'])
    for p in sorted(mean,key=mean.get):
        w.writerow([4,*p,*[round(v,6) for v in (*mean[p],*(s[p][1] for s in sets))],*[int(p in frontier(s)) for s in [mean,*sets]],int(p in eligible),{old:'原配置',pick:'建议复测',knee:'几何拐点',ideal:'归一化理想点最近'}.get(p,'')])
mpl.rcParams['pdf.fonttype']=42
fig=plt.figure(figsize=(16,9))
ink='#16344B'; muted='#476277'; teal='#00776E'; amber='#AD540C'; blue='#2E5DAB'; gray='#92A6B5'
def font(b=False):
    return fm.FontProperties(fname='/System/Library/Fonts/STHeiti '+('Medium' if b else 'Light')+'.ttc')
def text(x,y,s,size=15,c=ink,b=False,ha='left'):
    fig.text(x,y,s,fontsize=size,fontproperties=font(b),color=c,va='center',ha=ha)
def rule(y):
    fig.add_artist(plt.Line2D([.043,.96],[y,y],transform=fig.transFigure,color='#BCD0D7',lw=1))
text(.043,.935,'碰撞预警的双目标优化',28,ink,True)
text(.96,.935,'普通预警固定为 4.0 秒    /    25 组参数',16,teal,True,'right')
text(.043,.871,'严重预警 3.0 秒、分心系数 1.2 倍时，平均模拟避碰失败率比原配置低 1.43 个百分点，无碰撞告警率高 1.15 个百分点。',16)
rule(.827)
text(.043,.778,'帕累托前沿',19,ink,True)
text(.548,.778,'14 组位于前沿，11 组被支配',14,muted,False,'right')
text(.597,.778,'局部放大',19,ink,True)
text(.96,.778,'标注为严重预警秒数 / 分心倍数',13,muted,False,'right')
styles={old:('s',ink,'原配置'),knee:('^',blue,'拐点'),pick:('D',amber,'建议复测')}
def draw(rect,lim,xt,yt,zoom=False):
    ax=fig.add_axes(rect)
    ax.set(xlim=lim[:2],ylim=lim[2:],xticks=xt,yticks=yt)
    ax.spines[['top','right']].set_visible(False)
    for side in ['left','bottom']:ax.spines[side].set_color('#93AAB6')
    ax.grid(True,color='#E1EAEE',lw=.8)
    ax.tick_params(labelsize=12,colors=muted,length=0,pad=7)
    ax.set_xlabel('无碰撞场景告警率（%）',fontproperties=font(),fontsize=14,labelpad=9,color=ink)
    if not zoom:ax.set_ylabel('模拟避碰失败率（%）',fontproperties=font(),fontsize=14,labelpad=9,color=ink)
    ax.plot(*zip(*(mean[p] for p in front)),color=teal,lw=1.7,zorder=2)
    for p,xy in mean.items():
        marker,col,_=styles.get(p,('o',teal if p in front else gray,''))
        ax.scatter(*xy,s=(144 if zoom else 112) if p in styles else 68,marker=marker,color=col,edgecolor='white',linewidth=1.2,zorder=4)
    if not zoom:
        ax.add_patch(patches.Rectangle((30.35,56.05),4.65,3.35,fill=False,ls='--',ec=muted,lw=1.1,zorder=3))
        for i,(col,label) in enumerate([(teal,'帕累托前沿'),(gray,'被支配组合')]):
            ax.scatter(33.2,74.5-1.85*i,s=66,color=col,zorder=5)
            ax.text(33.65,74.5-1.85*i,label,fontproperties=font(),fontsize=13,va='center',color=ink)
        ax.text(23.1,56,'左下方更优',fontproperties=font(True),fontsize=14,color=teal)
    else:
        for p,(dx,dy,align) in {knee:(12,0,'left'),old:(12,5,'left'),pick:(-12,-12,'right'),(2.7,1.4):(12,-21,'left')}.items():
            _,col,label=styles.get(p,('o',teal,''))
            ax.annotate((label+'  ' if label else '')+f'{p[0]:.1f} / {p[1]:.1f}',mean[p],xytext=(dx,dy),textcoords='offset points',color=col,ha=align,va='center',fontproperties=font(True),fontsize=13)
draw([.092,.293,.45,.425],(22,40,54,76),range(22,41,2),range(55,76,5))
draw([.617,.293,.343,.425],(30.35,35,56.05,59.4),range(31,36),[56.5,57,57.5,58,58.5,59],True)
rule(.195)
text(.043,.15,'筛选原则',15,teal,True)
text(.137,.15,f'先要求三种工况下的模拟避碰失败率均低于原配置，再从符合条件的 {len(eligible)} 组中选无碰撞告警率最低的一组。',15)
text(.043,.096,'计算口径',14,muted,True)
text(.137,.096,'常规、分心反应延迟、制动能力减弱三种工况等权平均。两项指标越低越好，连线仅用于标示前沿。',14,muted)
text(.137,.049,'同一批 12,000 条合成测试轨迹重复评估。结果仅用于原型参数筛选，未经实车验证。',13,muted)
for ext in ['png','pdf']:fig.savefig(root/('TTC帕累托前沿.'+ext),dpi=200)
