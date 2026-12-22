from pathlib import Path
import csv
import matplotlib as mpl
mpl.use('Agg')
from matplotlib import pyplot as plt, patches, font_manager as fm
from matplotlib.colors import LinearSegmentedColormap
root=Path(__file__).resolve().parent
mpl.rcParams['pdf.fonttype']=42
def read(n):
    with (root/(n+'.csv')).open() as src:
        return {(float(r['k']),float(r['f'])):{k:float(v) for k,v in r.items()} for r in csv.DictReader(src) if float(r['w'])==4}
sets=[read(n) for n in ['test','slower','weaker']]
scores={p:sum(d[p]['score2'] for d in sets)/3 for p in sets[0]}
old=(2.5,1.4)
best=min(scores,key=scores.get)
assert len(scores)==25 and best==(3,1.2)
fig=plt.figure(figsize=(15,8.5))
ax=fig.add_axes([0,0,1,1],xlim=(0,1500),ylim=(850,0))
ax.axis('off')
ink='#16334A'; muted='#486378'; teal='#006F66'; orange='#B44C13'; rule='#D2DFE4'
def txt(x,y,s,size=16,c=ink,align='left',bold=False):
    fp=fm.FontProperties(fname='/System/Library/Fonts/STHeiti '+('Medium' if bold else 'Light')+'.ttc') if not s.isascii() else fm.FontProperties(family='DejaVu Sans',weight='bold' if bold else 'normal')
    ax.text(x,y,s,ha=align,va='center',fontsize=size,fontproperties=fp,color=c)
def box(x,y,w,h,c,edge='none',lw=0):
    ax.add_patch(patches.Rectangle((x,y),w,h,facecolor=c,edgecolor=edge,linewidth=lw))
txt(58,57,'碰撞预警阈值敏感性实验',29,bold=True)
txt(1440,56,'固定普通预警阈值  4.0 秒',17,teal,'right',True)
txt(59,109,'在 25 组参数中，严重预警 3.0 秒、分心系数 1.2 倍的综合损失值最低，比第二名低 0.14。',17,muted)
box(58,146,1382,2,ink)
txt(58,192,'综合损失值（越低越好）',20,bold=True)
txt(703,192,'颜色越深，损失越低',14,muted,'right')
txt(58,252,'严重预警',14,muted)
txt(422,245,'分心放大系数（倍）',14,muted,'center')
cm=LinearSegmentedColormap.from_list('score',['#006D65','#398F86','#A1D4CC','#D9EAE8','#F1F5F6'])
for j,f in enumerate([1,1.2,1.4,1.6,1.8]):
    txt(198+j*112,289,f'{f:.1f}',15,ink,'center',True)
for i,k in enumerate([2,2.2,2.5,2.7,3]):
    y=315+i*65
    txt(122,y+31,f'{k:.1f} 秒',15,ink,'right')
    for j,f in enumerate([1,1.2,1.4,1.6,1.8]):
        x=144+j*112
        v=scores[k,f]
        box(x,y,108,61,cm(((v-min(scores.values()))/(max(scores.values())-min(scores.values())))**.52))
        txt(x+54,y+31,f'{v:.2f}',15,'white' if v<50.35 else ink,'center',True)
        if (k,f) in (best,old):
            box(x+3,y+3,102,55,'none','white',4)
            box(x+3,y+3,102,55,'none',ink if (k,f)==best else orange,2.4)
for x,c,s in [(145,ink,'候选配置  3.0 秒 / 1.2 倍'),(441,orange,'原配置  2.5 秒 / 1.4 倍')]:
    box(x,666,18,18,'none',c,2.3)
    txt(x+30,675,s,13,c)
box(743,184,1,512,rule)
txt(785,192,'候选配置与原配置对比',20,bold=True)
txt(785,248,'模拟避碰失败率',15,muted)
for x,s in [(1084,'原配置'),(1220,'候选配置'),(1420,'变化（百分点）')]:
    txt(x,291,s,14,muted,'right')
for i,(name,d,key) in enumerate([('常规工况',sets[0],'late'),('分心反应延迟',sets[1],'late'),('制动能力减弱',sets[2],'late'),('三种工况相同',sets[0],'false')]):
    y=349+i*62 if i<3 else 592
    a,b=d[old][key],d[best][key]
    box(785,y-31,655,1,rule)
    txt(785,y,name,15)
    for x,v in [(1084,a),(1220,b)]:txt(x,y,f'{v:.2f}%',15,ink,'right',x==1220)
    txt(1409,y,f'{b-a:+.2f}',16,teal if b<a else orange,'right',True)
txt(785,535,'无碰撞场景告警率',15,muted)
box(785,625,655,1,rule)
txt(785,674,'三种工况下避碰失败率均下降，无碰撞告警率上升。',14,ink)
box(58,720,1382,1.5,rule)
txt(58,757,'单项工况损失值 =（2 × 模拟避碰失败率 + 无碰撞场景告警率）÷ 3，取三种工况的等权平均。变化按未舍入值计算。',13,muted)
txt(58,801,'同一批 12,000 条合成测试轨迹重复评估。分心反应时间增加 0.4 秒，或制动减速度降低 25%。结果仅适用于本次仿真。',13,muted)
for ext,dpi in [('png',220),('pdf',150)]:
    fig.savefig(root/('TTC阈值敏感性实验.'+ext),dpi=dpi)
