"use strict";
// A private read-only page. No execution, browser-side authorization or
// arbitrary metric queries. The versioned backend query is reusable by
// future authorised analysis adapters.
(()=>{
const $=id=>document.getElementById(id),
  role=document.querySelector('meta[name="remote-role"]')?.content,
  key=role?document.querySelector('meta[name="remote-csrf"]')?.content:sessionStorage.getItem("session");
const labels={
  "gpu.utilization":["GPU 活跃度","%",100],
  "gpu.memory.used":["显存已用","MiB",null],
  "gpu.temperature":["核心温度","°C",100],
  "gpu.power":["整卡功率","W",null],
};
const kinds={text:"文本",embedding:"向量实测",comfy:"图片",image:"图片",load:"加载",unload:"卸载",import:"导入",video:"短片",report:"表格"};
const outcomes={review:"执行完成（当时待验收）",cancelled:"已撤回",failed:"未完成",unknown:"待核对",running:"运行中"};
const palette=["#168166","#426aa6","#a47016","#7650b3"];
const valid=n=>typeof n==="number"&&Number.isFinite(n);
const stamp=n=>valid(n)?new Date(n*1000).toLocaleString():"未知";
function e(tag,value="",cls=""){
  const x=document.createElement(tag);x.textContent=value;x.className=cls;return x;
}
function empty(container,reason){container.replaceChildren(e("p",reason,"performance-empty"))}
function display(n,metric){
  if(!valid(n))return "未知";
  if(metric==="gpu.memory.used"||metric==="gpu.memory.total"||metric==="gpu.memory.free")return (n/1024).toFixed(1)+" GiB";
  if(metric==="gpu.utilization")return Math.round(n)+"%";
  if(metric==="gpu.temperature")return n.toFixed(0)+" °C";
  if(metric==="gpu.power")return n.toFixed(1)+" W";
  if(metric==="task.decode.throughput")return n.toFixed(1)+" token/s";
  if(metric==="task.engine.duration"||metric==="task.load.duration"||metric==="task.prefill.duration"||metric==="task.decode.duration")return (n/1e9).toFixed(2)+" s";
  if(metric==="task.elapsed")return n.toFixed(2)+" s";
  return String(n);
}
function svg(tag,attrs){
  const x=document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(const [k,v] of Object.entries(attrs))x.setAttribute(k,String(v));return x;
}
function metricMap(rows){return new Map(rows.map(row=>[row.metric,row.value]))}
function current(data){
  const container=$("performanceCurrent");container.replaceChildren();
  const stale=data.collector.stale||data.collector.latest?.status!=="ok", groups=new Map();
  for(const row of data.current){
    if(!groups.has(row.resource))groups.set(row.resource,[]);
    groups.get(row.resource).push(row);
  }
  $("performanceTitle").textContent=groups.size?Array.from(groups.values(),g=>g[0].label).join(" · "):"设备尚未确认";
  if(stale||!groups.size){
    empty(container,stale&&groups.size?"最新观测已过期，身份或实时指标未确认。历史仍可回看。":"尚无完整 GPU 观测。请等待本机下一次采样。");
    return;
  }
  for(const group of groups.values()){
    const values=metricMap(group);
    for(const [i,[metric,[label,,max]]] of Object.entries(Object.entries(labels))){
      const card=e("article","","performance-meter");
      card.append(e("small",groups.size>1?group[0].label+" · "+label:label),
                  e("strong",display(values.get(metric),metric)));
      const value=values.get(metric);
      const capacity=metric==="gpu.memory.used"?values.get("gpu.memory.total"):max;
      if(valid(value)&&valid(capacity)&&capacity>0&&value<=capacity){
        const bar=e("progress");bar.max=capacity;bar.value=value;
        bar.className="performance-meter-"+i;bar.setAttribute("aria-label",label+" "+display(value,metric));
        card.append(bar);
      }
      if(metric==="gpu.memory.used")card.append(e("small","总计 "+display(values.get("gpu.memory.total"),"gpu.memory.total")+
        " · 空闲 "+display(values.get("gpu.memory.free"),"gpu.memory.free")));
      if(metric==="gpu.power")card.append(e("small","整卡实测，并非模型单独能耗"));
      container.append(card);
    }
  }
}
function active(data){
  const root=$("performanceActive");root.replaceChildren();
  if(data.active_tasks===null){empty(root,"在途任务暂不可读取。");return}
  if(!Array.isArray(data.active_tasks)||!data.active_tasks.length){empty(root,"当前没有账本标记为运行中或待核对的 Studio 任务。");return}
  for(const t of data.active_tasks){
    const row=e("article","","performance-task");
    row.append(e("strong",t.model||kinds[t.kind]||t.kind),e("span",outcomes[t.state]||t.state),
               e("small",(kinds[t.kind]||t.kind)+" · "+t.lane.toUpperCase()+" · "+t.task.slice(0,12)));
    root.append(row);
  }
}
function chart(series,data,i){
  const metric=series.metric,[title,unit,cap]=labels[metric], points=series.points.filter(p=>valid(p.average)&&valid(p.maximum)&&valid(p.minimum)&&valid(p.last_stamp));
  const card=e("article","","performance-chart");
  const chartUnit=metric==="gpu.memory.used"?"GiB":unit;
  card.append(e("h3",title),e("small",series.label+" · "+series.source+" · "+chartUnit));
  if(!points.length){card.append(e("p","此时间段没有观测","performance-empty"));return card}
  const col=palette[i%palette.length], W=600,H=170,L=44,R=16,T=12,B=30;
  const height=H-T-B,width=W-L-R;
  const upper=Math.max(cap||0,...points.map(p=>p.maximum),1);
  const x=t=>L+width*Math.max(0,Math.min(1,(t-data.start)/(data.end-data.start)));
  const y=v=>T+height*(1-Math.max(0,Math.min(1,v/upper)));
  const drawing=svg("svg",{viewBox:"0 0 "+W+" "+H,role:"img","aria-label":title+" 时序图，单位 "+chartUnit});
  const last=points[points.length-1], samples=points.reduce((n,p)=>n+p.count,0);
  for(const tick of [0,upper/2,upper]){
    drawing.append(svg("line",{x1:L,x2:W-R,y1:y(tick),y2:y(tick),stroke:"#dfe9e5","stroke-width":1}));
    const label=svg("text",{x:L-5,y:y(tick)+4,"text-anchor":"end",class:"performance-axis"});
    label.textContent=metric==="gpu.memory.used"?(tick/1024).toFixed(1):tick.toFixed(tick<10?1:0);
    drawing.append(label);
  }
  const segments=[];let segment=[],prev=null;
  for(const p of points){
    // No straight line across a lost bucket, collector outage, or reboot.
    if(prev&&(p.bucket>prev.bucket+1||p.first_stamp-prev.last_stamp>data.sample_interval_seconds*3)){
      if(segment.length)segments.push(segment);segment=[];
    }
    const px=x(p.last_stamp);
    const span=svg("line",{x1:px,x2:px,y1:y(p.minimum),y2:y(p.maximum),stroke:col,"stroke-opacity":.45,"stroke-width":3});
    const tooltip=svg("title",{});
    tooltip.textContent=stamp(p.first_stamp)+" — "+stamp(p.last_stamp)+"；均值 "+display(p.average,metric)+
      "；范围 "+display(p.minimum,metric)+" — "+display(p.maximum,metric)+"；"+p.count+" 次实测";
    span.append(tooltip);drawing.append(span);
    segment.push([px,y(p.average)]);
    prev=p;
  }
  if(segment.length)segments.push(segment);
  for(const part of segments){
    if(part.length===1)drawing.append(svg("circle",{cx:part[0][0],cy:part[0][1],r:3,fill:col}));
    else drawing.append(svg("polyline",{points:part.map(p=>p.join(",")).join(" "),fill:"none",stroke:col,
      "stroke-width":2.5,"stroke-linejoin":"round","stroke-linecap":"round"}));
  }
  for(const [anchor,t] of [["start",data.start],["middle",(data.start+data.end)/2],["end",data.end]]){
    const label=svg("text",{x:x(t),y:H-7,"text-anchor":anchor,class:"performance-axis"});
    label.textContent=new Date(t*1000).toLocaleString(undefined,{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"});
    drawing.append(label);
  }
  const peak=Math.max(...points.map(p=>p.maximum));
  card.append(drawing,e("p","末段均值 "+display(last.average,metric)+" · 峰值 "+display(peak,metric)),
    e("small",samples+" 次实测 · " + stamp(points[0].first_stamp)+" — "+stamp(last.last_stamp)+
      " · 线为分段均值，细竖线为范围"));
  return card;
}
function energy(data){
  const root=$("performanceEnergy");root.replaceChildren();
  const rows=data.estimated_gpu_energy;
  if(!Array.isArray(rows)||!rows.length){empty(root,"此时间段没有可用的整卡功率样本。");return}
  for(const row of rows){
    const card=e("article","","performance-meter");
    card.append(e("small",row.label+" · 整卡电量（估算）"));
    const known=valid(row.estimated_wh)&&row.estimated_wh>=0&&valid(row.observed_seconds)&&row.observed_seconds>0
      &&valid(row.coverage_fraction)&&row.coverage_fraction>=0&&row.coverage_fraction<=1;
    card.append(e("strong",known?(row.estimated_wh>=1000?(row.estimated_wh/1000).toFixed(3)+" kWh":row.estimated_wh.toFixed(2)+" Wh"):"未知"));
    if(known){
      const seconds=row.observed_seconds, duration=seconds>=3600?(seconds/3600).toFixed(2)+" 小时":seconds>=60?(seconds/60).toFixed(1)+" 分钟":seconds+" 秒";
      const coverage=100*row.coverage_fraction;
      card.append(e("small","已覆盖 "+duration+" · "+(coverage>0&&coverage<.1?"<0.1%":coverage.toFixed(1)+"%")));
      const bar=e("progress");bar.max=1;bar.value=row.coverage_fraction;bar.setAttribute("aria-label","功率采样覆盖比例");card.append(bar);
    }else card.append(e("small","没有两次连续有效功率观测，无法估算。"));
    card.append(e("small","未观测部分未计入；不是整机或模型电量。"));root.append(card);
  }
}
function charts(data){
  const root=$("performanceCharts");root.replaceChildren();
  const rows=data.series.filter(s=>labels[s.metric]);
  if(!rows.length){empty(root,"本时间段无 GPU 历史记录。");return}
  const order=Object.keys(labels);
  rows.sort((a,b)=>a.resource.localeCompare(b.resource)||order.indexOf(a.metric)-order.indexOf(b.metric));
  for(const s of rows)root.append(chart(s,data,order.indexOf(s.metric)));
}
function work(data){
  const root=$("performanceTasks"), models=$("performanceModels");root.replaceChildren();models.replaceChildren();
  if(!data.tasks.length){empty(root,"本时间段尚无已观测的执行记录。");empty(models,"等待实际模型任务。");return}
  const group=new Map();
  for(const t of data.tasks){
    const vals=metricMap(t.metrics), card=e("article","","performance-task");
    card.append(e("strong",(t.model||kinds[t.kind]||t.kind)+" · "+(kinds[t.kind]||t.kind)),
      e("span",(outcomes[t.outcome]||t.outcome)+" · "+stamp(t.stamp)),
      e("small","任务 "+t.task.slice(0,12)+(t.pin?" · 登记版本 "+t.pin.slice(0,12):"")));
    const detail=e("div","","performance-task-metrics");
    for(const [metric,label] of [["task.elapsed","执行时长"],["task.engine.duration","引擎总耗时"],
      ["task.tokens.input","输入 token"],["task.tokens.output","输出 token"],["task.decode.throughput","生成速度"],["task.load.duration","加载耗时"]]){
      if(vals.has(metric))detail.append(e("span",label+" "+display(vals.get(metric),metric)));
    }
    if(!vals.has("task.decode.throughput")&&t.kind==="text")detail.append(e("span","生成速度未报告"));
    card.append(detail);root.append(card);
    // A rejected/incomplete response may contain measurements even when
    // Studio could not prove which pinned version produced it. Keep those
    // in the attempt record; do not attribute them to a model comparison.
    if(!t.model||t.kind!=="text"||t.outcome!=="review")continue;
    const k=JSON.stringify([t.model,t.pin]), g=group.get(k)||{model:t.model,pin:t.pin,runs:0,speeds:[],engine:[]};
    g.runs++;
    if(valid(vals.get("task.decode.throughput")))g.speeds.push(vals.get("task.decode.throughput"));
    if(valid(vals.get("task.engine.duration")))g.engine.push(vals.get("task.engine.duration"));
    group.set(k,g);
  }
  const avg=list=>list.length?list.reduce((a,b)=>a+b,0)/list.length:null;
  for(const g of group.values()){
    const model=e("article","","performance-model");
    model.append(e("small","已观测文本运行 "+g.runs+" 次"),e("h3",g.model),e("small",g.pin?"版本 "+g.pin.slice(0,12):"版本未登记"));
    model.append(e("strong",display(avg(g.speeds),"task.decode.throughput")),
      e("small","生成速度均值 · "+g.speeds.length+" 次有实测速率"),
      e("p","引擎平均耗时 "+display(avg(g.engine),"task.engine.duration")));
    models.append(model);
  }
  if(!group.size)empty(models,"该范围没有完整核验的文本模型执行样本。");
  if(data.tasks_truncated)root.prepend(e("p","仅展示最近记录；上方模型均值也仅基于展示样本。缩短时间范围可继续核对。","performance-empty"));
}
let busy=false,timer=null,sequence=0,lastChartRead=0;
async function refresh(full=true){
  const request=++sequence;
  clearTimeout(timer);
  if(!key||role==="test"){
    $("performanceStatus").textContent="当前会话没有私人监控读取权限。请返回原工作台。";return;
  }
  busy=true;
  const windowSeconds=Number($("performanceRange").value);
  // Current cards remain on the short interval; long historical buckets
  // are reread only as often as useful instead of scanning seven days
  // every ten seconds. Manual refresh/range change always rereads everything.
  const chartInterval=windowSeconds<=3600?10000:windowSeconds<=21600?20000:windowSeconds<=86400?30000:60000;
  full=full||Date.now()-lastChartRead>=chartInterval;
  $("performanceRefresh").disabled=true;
  try{
    const res=await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Session":key},
      body:JSON.stringify({action:"performanceRead",args:{window_seconds:windowSeconds,buckets:180,task_limit:80,include_series:full}}),
      redirect:"error",signal:globalThis.AbortSignal?.timeout?.(12000)});
    if(!res.ok)throw Error();
    const data=await res.json();
    if(request!==sequence)return;
    if(data.schema_version!==1||data.available!==true)throw Error();
    const latest=data.collector.latest;
    $("performanceStatus").textContent=(data.collector.stale?"观测已过期或暂不可读":latest?.status==="ok"?"最近实测":"最近探测未成功")+
      " · "+stamp(latest?.stamp)+" · 采样间隔约 "+data.sample_interval_seconds+" 秒";
    current(data);active(data);work(data);
    if(data.series!==null){
      charts(data);energy(data);lastChartRead=Date.now();
      $("performanceHistoryStatus").textContent="历史范围更新 · "+stamp(data.end)+" · 空白表示未观测";
    }
  }catch{
    if(request!==sequence)return;
    $("performanceStatus").textContent="监控暂不可用或会话已失效；不以旧数据冒充当前状态。";
    $("performanceTitle").textContent="设备尚未确认";lastChartRead=0;
    $("performanceHistoryStatus").textContent="历史轨迹等待有效读取";
    for(const id of ["performanceCurrent","performanceActive","performanceCharts","performanceEnergy","performanceModels","performanceTasks"])
      empty($(id),"等待有效观测。");
  }finally{
    if(request===sequence){
      busy=false;$("performanceRefresh").disabled=false;
      if(!document.hidden)timer=setTimeout(()=>refresh(false),10000);
    }
  }
}
$("performanceRange").onchange=()=>refresh();
$("performanceRefresh").onclick=()=>{if(!busy)refresh()};
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){clearTimeout(timer);++sequence;busy=false}
  else refresh();
});
window.addEventListener("pagehide",()=>{clearTimeout(timer);++sequence});
refresh();
})();
