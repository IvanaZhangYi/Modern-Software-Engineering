// Run from any directory. Dependencies are isolated under experiments/runs/at.
import { createRequire } from 'node:module'
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'
const resolve = createRequire(new URL('./runs/at/package.json', import.meta.url)).resolve
const {asyncBufferFromFile, parquetReadObjects} = await import(resolve('hyparquet'))
const {compressors} = await import(resolve('hyparquet-compressors'))
const here = fileURLToPath(new URL('.', import.meta.url))
const revision = 'e62bdb9aeddbda33ca3df68f939c89f60fd1da45'
const hashes = {train:'bcb4ac22b05456f489b9a29d1bf7958a2f52ad4551f4d9521cd06caf13512d83',
                test:'ac8afc3c880b77c81d005e38188cc696693983ebead083fd2886ece655fb376e'}
const data = here+'data/autotherm/', out = here+'results/autotherm/'
for (const path of [data,out]) mkdirSync(path,{recursive:true})
const windows=['split,subject,seconds,index,frames,temp_c,rh_pct,label,modal_share']
const audit={revision, splits:{}}
const ids=new Set()
for (const [split,hash] of Object.entries(hashes)) {
  const path=data+split+'.parquet'
  const url='https://huggingface.co/datasets/kopetri/AutoTherm/resolve/'+revision+'/vehicle/'+split+'-00000-of-00001.parquet'
  if(process.argv.includes('--download')) execFileSync('curl',['-fsSL','--retry','2',url,'-o',path])
  assert.equal(createHash('sha256').update(readFileSync(path)).digest('hex'),hash)
  const file=await asyncBufferFromFile(path)
  const rows=await parquetReadObjects({file,compressors,columns:['file_name','Timestamp','Label','Ambient_Temperature','Ambient_Humidity','Air-Velocity','PCE-Ambient-Temp']})
  const subjects=new Map(), air=new Set(), pce=new Set(), labels={}
  let missing=0,duplicates=0, lo=Infinity,hi=-Infinity
  for (const r of rows) {
    const [,id]=r.file_name.match(/^frontal_participant_(\d+)_/)
    const name=r.file_name.split('/')[0]
    if (!subjects.has(id)) {
      assert(!ids.has(id)); ids.add(id)
      subjects.set(id,{name,seen:new Set(),frames:[]})
    }
    const s=subjects.get(id)
    assert.equal(name,s.name)
    const stamp=r.Timestamp
    const t=Date.parse(stamp.slice(0,19).replace(' ','T')+'Z')*1000+Number((stamp.split('.')[1]||'').padEnd(6,'0'))
    const temp=r.Ambient_Temperature, rh=r.Ambient_Humidity, y=Number(r.Label)
    assert(Number.isFinite(t))
    assert(r.Label!=null && Number.isInteger(y)&&Math.abs(y)<=3)

    air.add(r['Air-Velocity']); pce.add(r['PCE-Ambient-Temp'])
    labels[y]=(labels[y]||0)+1
    if(!Number.isFinite(temp)||!Number.isFinite(rh)||rh<0||rh>100){missing++;continue}
    lo=Math.min(lo,temp);hi=Math.max(hi,temp)
    if(s.seen.has(t)){duplicates++;continue}
    s.seen.add(t)
    s.frames.push([t,temp,rh,y])
  }
  const meta={url,sha256:hash,frames:rows.length,people:subjects.size,missing,duplicates,labels,temp:[lo,hi],air:[...air],pce:[...pce],windows:{}}
  for (const sec of [10,30,60]) {
    let count=0,ties=0
    for (const [id,s] of subjects) {
      s.frames.sort((a,b)=>a[0]-b[0])
      const start=s.frames[0][0], duration=s.frames.at(-1)[0]-start
      const bins=new Map()
      for(const [t,temp,rh,y] of s.frames) {
        const k=Math.floor((t-start)/(sec*1e6))
        if((k+1)*sec*1e6>duration) continue
        if(!bins.has(k)) bins.set(k,{n:0,temp:0,rh:0,h:Array(7).fill(0)})
        const b=bins.get(k)
        b.n++;b.temp+=temp;b.rh+=rh;b.h[y+3]++
      }
      for(const [k,b] of bins) {
        const top=Math.max(...b.h)
        if(b.h.indexOf(top)!==b.h.lastIndexOf(top)){ties++;continue}
        windows.push([split,id,sec,k,b.n,(b.temp/b.n).toFixed(5),(b.rh/b.n).toFixed(5),b.h.indexOf(top)-3,(top/b.n).toFixed(5)].join(','))
        count++
      }
    }
    meta.windows[sec]={count,ties}
  }
  audit.splits[split]=meta
  console.log(split,meta)
}
writeFileSync(data+'windows.csv',windows.join('\n')+'\n')
writeFileSync(out+'audit.json',JSON.stringify(audit,null,2)+'\n')
