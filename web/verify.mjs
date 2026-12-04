export function finite(value,low,high,label){if(typeof value!=='number'||!Number.isFinite(value)||value<low||value>high)throw Error(`Invalid ${label}`);return value;}
const integer=(v,lo,hi,label)=>{finite(v,lo,hi,label);if(!Number.isSafeInteger(v))throw Error(`Invalid ${label}`);return v;};
const text=(v,max,label)=>{if(typeof v!=='string'||v.length>max||!v.length)throw Error(`Invalid ${label}`);return v;};
export async function digestSamples(rows){
  const bytes=new ArrayBuffer(rows.length*48),view=new DataView(bytes);
  rows.forEach((row,i)=>{view.setBigUint64(i*48,BigInt(row[0]));view.setBigUint64(i*48+8,BigInt(row[1]));for(let a=0;a<4;a++)view.setFloat64(i*48+16+a*8,row[a+2]===0?0:row[a+2]);});
  if(!globalThis.crypto?.subtle)throw Error('Capture verification requires HTTPS or localhost.');
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
}
export function analyze(rows,rate){
  const centered=[2,3,4].map(a=>{const values=rows.map(row=>row[a]),mean=values.reduce((sum,v)=>sum+v,0)/values.length;return values.map(v=>v-mean);});
  const energies=centered.map(axis=>axis.reduce((sum,v)=>sum+v*v,0)),axis=energies.indexOf(Math.max(...energies));
  const steps=rows.slice(1).map((row,i)=>(row[1]-rows[i][1])/1e9),sorted=[...steps].sort((a,b)=>a-b),middle=Math.floor(sorted.length/2);
  const median=sorted.length%2?sorted[middle]:(sorted[middle-1]+sorted[middle])/2;
  const effective=steps.length?1/median:rate,jitter=steps.reduce((max,dt)=>Math.max(max,Math.abs(dt*rate-1)),0);
  const valid=rows.length>=32&&jitter<=.1&&Math.abs(effective/rate-1)<=.1,bins=[];
  if(valid){const prefix=centered[axis].slice(0,256),mean=prefix.reduce((sum,v)=>sum+v,0)/prefix.length,signal=prefix.map(v=>v-mean),n=signal.length,window=signal.map((_,i)=>.5-.5*Math.cos(2*Math.PI*i/(n-1))),gain=window.reduce((s,v)=>s+v,0);
    for(let k=1;k<=Math.floor(n/2);k++){let re=0,im=0;signal.forEach((v,i)=>{const angle=2*Math.PI*k*i/n;re+=v*window[i]*Math.cos(angle);im+=v*window[i]*Math.sin(angle);});bins.push([k*effective/n,Math.hypot(re,im)*(n%2===0&&k===n/2?1:2)/gain]);}}
  const peak=bins.reduce((best,pair)=>!best||pair[1]>best[1]?pair:best,null);
  return{peak_g:Math.max(...rows.map(row=>row[5])),rms_g:Math.sqrt(rows.reduce((s,row)=>s+row[5]**2,0)/rows.length),duration_s:(rows.at(-1)[1]-rows[0][1])/1e9,
    axis:'xyz'[axis],effective_rate_hz:effective,max_interval_error_pct:jitter*100,spectrum_valid:valid,
    spectrum_reason:valid?null:'Requires at least 32 samples and intervals within 10% of the requested rate',bins,dominant_hz:peak?.[0]??null};
}
export async function verifySession(input){
  if(input?.schema!=='knockline-session-v1'||!input.session)throw Error('Choose a Knockline session export (knockline-session-v1).');
  const s=structuredClone(input.session);
  text(s.id,100,'session identity');text(s.title,160,'session title');
  if(!['synthetic','linux_iio_poll'].includes(s.source?.kind))throw Error('Unknown recording source.');
  if(!['complete','interrupted','failed','recording'].includes(s.status))throw Error('Unknown session status.');
  const p=s.policy;if(!p)throw Error('Missing capture policy.');
  integer(p.rate_hz,10,200,'sample rate');finite(p.threshold_g,.02,8,'capture threshold');
  for(const k of ['pre_samples','post_samples','warmup_samples','confirmations','cooldown_samples'])integer(p[k],1,400,k);
  finite(p.alpha,.001,.5,'filter alpha');
  if(!Array.isArray(s.events)||s.events.length>1000)throw Error('Too many events.');
  let total=0,lastTrigger=0,lastNumber=0;
  for(const e of s.events){
    integer(e.number,1,1000000,'event number');integer(e.trigger_seq,1,1e9,'trigger sequence');integer(e.trigger_ns,0,864e11,'trigger time');
    if(e.number<=lastNumber||e.trigger_seq<=lastTrigger)throw Error('Events must be in capture order.');lastNumber=e.number;lastTrigger=e.trigger_seq;
    if(!Array.isArray(e.samples)||!e.samples.length||e.samples.length>801||(total+=e.samples.length)>200000)throw Error('Capture size exceeds the inspector limit.');
    let seq=0,time=-1;
    for(const row of e.samples){if(!Array.isArray(row)||row.length!==6)throw Error('Malformed sample.');
      integer(row[0],1,1e9,'sample sequence');integer(row[1],0,864e11,'sample time');
      if(row[0]<=seq||row[1]<=time)throw Error('Sample sequence and time must increase.');seq=row[0];time=row[1];
      for(const v of row.slice(2,5))finite(v,-32,32,'axis');finite(row[5],0,120,'dynamic acceleration');}
    const index=e.samples.findIndex(row=>row[0]===e.trigger_seq&&row[1]===e.trigger_ns);
    if(index<0||index!==e.pre_captured||e.post_captured!==e.samples.length-index-1||e.pre_captured>p.pre_samples||e.post_captured>p.post_samples)throw Error('Capture window does not match its trigger.');
    if(!['post_window_complete','sensor_fault','timing_gap','sequence_gap','end_of_input'].includes(e.end_reason)||typeof e.complete!=='boolean'||e.complete!==(e.end_reason==='post_window_complete')||(e.complete&&e.post_captured!==p.post_samples))throw Error('Invalid capture completeness.');
    if(typeof e.sha256!=='string'||!/^[a-f0-9]{64}$/.test(e.sha256)||await digestSamples(e.samples)!==e.sha256)throw Error(`Event ${e.number} failed its sample checksum.`);
    e.analysis=analyze(e.samples,p.rate_hz);
  }
  if(s.stats!==null&&s.stats!==undefined){const st=s.stats;integer(st.valid_samples,0,1e9,'valid samples');integer(st.faulted_polls,0,1e9,'fault count');integer(st.discontinuities,0,1e9,'gap count');finite(st.duration_s,0,86400,'duration');
    if(!Array.isArray(st.overview)||st.overview.length>25000)throw Error('Invalid overview.');let t=-1;
    for(const row of st.overview){if(!Array.isArray(row)||row.length!==2)throw Error('Invalid overview sample.');finite(row[0],0,86400,'overview time');if(row[0]<t)throw Error('Overview must be ordered.');t=row[0];if(row[1]!==null)finite(row[1],0,120,'overview acceleration');}}
  return s;
}
