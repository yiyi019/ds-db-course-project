"use strict";
(() => {
const data=window.MOVIE_LAB;
const $=id=>document.getElementById(id);
const value=id=>$(id).value;
const html=(id,markup)=>{$(id).innerHTML=markup};
const text=(id,s)=>{$(id).textContent=s};
const on=(ids,fn)=>ids.split(" ").forEach(id=>$(id).onchange=fn);
const click=(id,fn)=>$(id).onclick=fn;
const safe=s=>String(s).replace(/[&<>"']/g,c=>"&#"+c.charCodeAt(0)+";");
const n=(x,digits=3)=>Number(x).toFixed(digits);
const pct=x=>n(x*100,2)+"%";
const options=(id,rows)=>$(id).replaceChildren(...rows.map(r=>Array.isArray(r)?new Option(r[1],r[0]):new Option(r,r)));
const table=(headers,rows)=>'<div class="scroll" tabindex="0"><table><thead><tr>'+
  headers.map(x=>'<th scope="col">'+x+'</th>').join('')+'</tr></thead><tbody>'+
  rows.map(r=>'<tr>'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
const bar=width=>'<span class="track"><i style="width:'+Math.max(0,Math.min(width,100))+'%"></i></span>';
const order=(a,b)=>b[1]-a[1]||a[0]-b[0];
const labels=["未知","动作","冒险","动画","儿童","喜剧","犯罪","纪录","剧情","奇幻","黑色电影","恐怖","音乐","悬疑","爱情","科幻","惊悚","战争","西部"];
const title=id=>safe(data.guest.titles[id-1]);
let timer=null,step=0,heap=0,mask=0;
function stop(){
  clearInterval(timer);timer=null;text("play","播放");
}
function show(id){
  stop();
  document.querySelectorAll("section").forEach(el=>el.hidden=el.id!==id);
  document.querySelectorAll("nav button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.id===id));
  if(id==="rec")guestEase();
}
function resetFilters(){
  mask=0;
  $("minimum").value=$("year").value="";
  $("edit").value="0";
  document.querySelectorAll("#genres button").forEach(b=>b.setAttribute("aria-pressed","false"));
  filter();
}
function changeSource(){
  const demo=value("source")==="fixture";
  options("user",Object.keys(data[value("source")].seen));
  options("K",demo?[3,5]:[10,20]);
  options("edit",[[0,"原始记录"],[5,demo?"21 号从 2 分改为 5 分":"50 号的一条评分从 3 改为 5"],
    ...(demo?[[-1,"删除对 21 号的评分"]]:[])]);
  resetFilters();
  if(demo){$("year").value=1995;filter()}
}
function filter(){
  const demo=value("source")==="fixture", src=data[value("source")], change=+value("edit");
  const blocked=new Set(src.seen[value("user")]),year=+value("year"),min=+value("minimum");
  if(![$("year"),$("minimum")].every(el=>el.validity.valid)){
    html("funnel","请输入范围内的整数");text("scanned","");html("ranking","");text("filterNote","");return;
  }
  if(change===-1) blocked.delete(20);
  const groups=new Set(),ranked=[];
  let matched=0,scans=0;
  const candidates=src.movies.map(([m,e,y,g,total,v])=>[
    m,v+(change===5&&m===(demo?21:src.edit[0])?1:0),e,y,g,total-Number(change===-1&&m===21)
  ]).sort(order);
  for(const [m,v,e,y,g,t] of candidates){
    if(ranked.length<+value("K"))scans++;
    if(y<year||t<min||(mask&&!(mask&g)))continue;
    matched++;
    if(blocked.has(e)||groups.has(e))continue;
    groups.add(e);
    if(ranked.length<+value("K"))ranked.push([m,v,y,t]);
  }
  html("funnel",[[candidates.length,"目录编号"],[matched,"筛选通过"],[groups.size,"未评实体"],[ranked.length,"最终入选"]]
    .map(([num,label])=>`<div><b>${num}</b><span>${label}</span></div>`).join(""));
  text("scanned","预排早停需检查 "+scans+" 项");
  html("ranking",ranked.map(([m,v,y,total],i)=>`<div class="rank" data-m="${m}" data-v="${v}">
    <span>${String(i+1).padStart(2,"0")}</span><div>${demo?"样例电影 "+m:title(m)}
    <small>#${m} · ${y||"年份未知"} · ${total} 人评分</small></div>${bar(100*v/Math.max(1,ranked[0][1]))}<strong>${v} 票</strong></div>`).join(""));
  text("filterNote",!matched?"没有电影符合筛选条件。可清空筛选或降低门槛。":!groups.size?
       "符合条件的电影都已评过，可换用户或清空筛选。":ranked.length<+value("K")?
       "可推荐实体不足，仅列出符合条件的电影。":"同片保留符合条件且排名最靠前的编号，不合并票数。");
}
function initFilter(){
  if(matchMedia("(max-width:540px)").matches)$("genres").parentElement.open=false;
  labels.forEach((name,i)=>{
    const b=document.createElement("button");b.textContent=name;b.dataset.mask=1<<i;
    b.onclick=()=>{mask^=1<<i;b.setAttribute("aria-pressed",!!(mask&(1<<i)));filter()};
    $("genres").append(b);
  });
  on("source",changeSource);on("user K edit",filter);
  $("year").oninput=$("minimum").oninput=filter;click("clear",resetFilters);
  changeSource();
}
const stores={array:"顺序表",sorted:"有序表",hash:"哈希表",indexed:"分段索引 · 即时",batch8:"分段索引 · 批量 8",delta:"分段索引 · 增量"};
function replay(){
  const r=data.trace[step], op=r.op,read="GFT".includes(op);
  const verbs={G:"查询",F:"筛选 ≥ "+r.rating+" 分",T:"热门 Top-10",I:"新增",U:"改分",D:"删除"};
  const paths={array:"顺序扫描",sorted:op==="T"?"遍历计票":op==="G"?"二分定位":"区间内扫描",
    hash:op==="G"?"哈希桶 → 链":"全表含空槽",indexed:op==="G"?"哈希桶 → 链":"用户分段"};
  text("position",(step+1)+" / "+data.trace.length);
  const outcome=op==="G"?(+r.result?r.result+" 分":"未找到"):read?"结果校验和 "+r.result:+r.result?"写入成功":"请求被拒绝";
  html("trace",`<h3>用户 ${r.user} · ${verbs[op]} ${"FT".includes(op)?"":"#"+r.movie}
    ${"IU".includes(op)?" · "+r.rating+" 分":""}</h3><p>${outcome}　有效记录 ${r.active} 条</p>`+
    (read?table(["结构","路径","访问条数"],Object.keys(paths).map(k=>[stores[k],paths[k],
    r.visits[k]+bar(100*r.visits[k]/Math.max(1,...Object.values(r.visits)))])):
    "<p>写入步骤记录状态和票数，不统计读取探测次数。</p>")+
    '<h3>各片高分票数</h3><div class="chips">'+r.votes.map((v,i)=>`<b>#${i+1}　${v} 票</b>`).join("")+
    '</div><p>计数范围为评分槽位，不含边界查找、电影目录和堆操作。</p>');
  $("next").disabled=step===data.trace.length-1;
  if($("next").disabled)stop();
}
function drawHeap(){
  const [,id,v,...ids]=data.heap[heap], prev=heap?data.heap[heap-1].slice(3):[];
  const votes=Object.fromEntries(data.heap.map(x=>[x[1],x[2]]));
  text("heapN",(heap+1)+" / "+data.heap.length);
  const action=!ids.includes(id)?"未入堆":prev.length<3?"入堆":"替换了 #"+prev[0];
  html("heap",`<h3>候选 #${id} · ${v} 票 · ${action}</h3><div class="heap">`+
       ids.map(i=>`<div data-id="${i}"><b>#${i}</b>${votes[i]} 票</div>`).join("")+"</div>");
  $("hn").disabled=heap===data.heap.length-1;
}
function initStore(){
  click("play",()=>{
    if(timer){stop();return}
    if($("next").disabled){step=0;replay()}
    text("play","暂停");timer=setInterval(()=>{step++;replay()},1100);
  });
  click("next",()=>{stop();step++;replay()});click("reset",()=>{stop();step=0;replay()});
  click("hn",()=>{heap++;drawHeap()});click("hr",()=>{heap=0;drawHeap()});
  const key=r=>[r.n,r.distribution,r.load].join("-");
  const dist={real:"实测",uniform:"模拟均匀",tail:"模拟长尾",hot:"模拟热点"};
  const loads={read:"查询密集",rank:"排行密集",write:"写入密集",mixed:"综合"};
  options("bench",Array.from(new Map(data.bench.map(r=>[key(r),r.n/10000+" 万 · "+dist[r.distribution]+" · "+loads[r.load]]))));
  $("bench").value="100000-real-mixed";
  const perf=()=>html("perf",table(["实现","请求数","耗时 ms","IQR ms","峰值 MiB","重建次数"],
    data.bench.filter(r=>key(r)===value("bench")).sort((a,b)=>a.total_ms-b.total_ms)
      .map(r=>[stores[r.store],+r.requests,n(r.total_ms),n(r.total_ms_iqr),n(r.peak_bytes/1048576,2),+r.rebuilds])));
  const names={heap:"小根堆",sort:"全排序",quickselect:"Quickselect",bucket:"计数桶"};
  options("algoK",[5,10,20,50,100,500].map(k=>[k,"K = "+k]));$("algoK").value="10";
  const algorithms=()=>html("selectors",table(["算法","候选数","纯选择 μs","复制 μs","整条请求 ms"],
    data.select.filter(r=>r.source==="real_u1"&&r.k===value("algoK")).sort((a,b)=>a.select_ms-b.select_ms)
      .map(r=>[names[r.algorithm]||safe(r.algorithm),r.n,n(1000*r.select_ms),n(1000*r.copy_ms),n(r.combined_ms)])));
  on("bench",perf);on("algoK",algorithms);perf();algorithms();replay();drawHeap();
}

function windowsResults(){
  const w=data.windows, db=w.database, b=w.benchmark, tx=w.tx;
  const fmt=x=>x.toLocaleString("en-US",{maximumFractionDigits:4});
  text("sqlDate",w.date+" · 五模型");
  text("sqlEngine",w.engine+" · "+db.batches+" 批 · "+db.model_results+" 组模型记录 · 回读 "+
    fmt(db.readback_rows)+" 行 · 训练交集 "+db.forbidden_seen);
  const readNames={r_movie50:"电影 50 均分",b_u1:"仅首批出现",b_u2:"最近一批出现",b_u999:"无记录用户"};
  const writeNames={insert:"新增 500 条",update:"修改 500 条",delete:"删除 500 条",append:"追加 "+fmt(b.seed_rows)+" 条"};
  const compare=(names,values,unit)=>table(["场景","基础键 "+unit,"加索引 "+unit],
    Object.keys(names).map(k=>[names[k],...values[k].map(fmt)]));
  html("sqlReads",compare(readNames,b.reads,"/ 页"));
  html("sqlWrites",compare(writeNames,b.writes,"/ ms"));
  text("sqlScope","SQL 05 · ua 固定方案，历史表共 "+fmt(b.rows_before)+" 行。预热后交替测 "+b.trials+
    " 轮，表中为中位数。评分表加 IX_movie，推荐表加 IX_latest。含 tempdb 提交，不能代表业务库持久化耗时。");
  html("sqlPlans",table(["批数","基础逻辑读 / 页","索引逻辑读 / 页","扫描行数","查找行数"],
    w.plans.map(r=>[r.batches,r.before,r.after,fmt(r.scan),r.seek]))+
    "<p>SQL 04 · ub 选参批次。每个规模各采集一对完整 XML 实际计划。逻辑读只计 #BatchRecs，行数只计查找最新批次的算子。加 IX_latest 后，反向扫描变为 Index Seek。</p>");
  text("sqlTx","SQL 06 · 两个会话先复现盲覆盖，再按原评分更新，成功检出冲突。锁式 READ COMMITTED 下，未提交时读操作超时（"+
    tx.lock+"）。在 "+tx.faults+" 个写入位置注入主键冲突（"+tx.conflict+"），回滚均无残留。提交后，两会话都能读到完整新榜单。");
  html("sqlF1","<p>SQL 07 · 仅核对 F1 用例 2。用户 1，1995 年起，取前十。加索引前后的名次、编号与票数均和本地记录一致。浏览器另核对 "+
    data.cases.length+" 个场景。</p>"+table(["名次","电影","高分票数"],w.case2.map(([m,v],i)=>[i+1,"#"+m+" "+title(m),v])));
  const s=data.server;
  text("historyTitle",s.date+" · 四模型历史对照");
  html("archive","<p>"+safe(s.engine)+" · 回读 "+fmt(s.readback)+" 行</p>"+table(["场景","明细行数","基础逻辑读 / 页","索引逻辑读 / 页","基础写入 ms","索引写入 ms"],
    [["电影均分","—",s.index_03.median.before,s.index_03.median.after,"—","—"],...s.index_04.map(r=>[
       r.batches+" 批",r.rows,r.median.before_io,r.median.after_io,n(r.median.before_insert_us/1000),n(r.median.after_insert_us/1000)])])+
    "<p>旧版取三轮中位数。逻辑读只计推荐临时表，插入后回滚，计时不含提交。旧版计划有 "+s.index_04_plan_capture.fragments+" 段截断，不能据此判断执行算子。</p>");
}

function initDb(){
  text("sqlite","SQLite "+data.sqlite+" · "+data.writes.trials+" 轮");
  const ops={movie:"单片均分",insert:"新增评分",update:"3 分改 4 分",delete:"删除评分",early:"首批用户",recent:"近期用户",absent:"无记录用户",append:"追加一批"};
  const local=table(["操作","返回或改动行数","基础键 ms","加索引 ms","提交 ms¹","新增索引 MiB"],
    Object.keys(ops).map(op=>{
      const get=v=>data.db.find(r=>r.op===op&&r.variant===v);
      const a=get("base"),b=get("index");
      return [ops[op],+b.affected,n(a.total_ms,4),n(b.total_ms,4),+b.commit_ms?n(b.commit_ms):"—",
              b.index_bytes?n(b.index_bytes/1048576,2):"未采集"];
    }));
  html("localDB",local+`<p>评分操作比较 IX_movie，批次操作比较 IX_latest。历史库共 ${data.writes.batches} 批，首批用户从后续批次剔除。每轮追加 ${data.writes.seed_rows} 行。</p>
    <p>¹ 前两列耗时为查询或含提交的写入中位数。提交列单独列出加索引组的提交时间中位数。空间取首次写入前的索引页。</p>`);
  windowsResults();
  const labels={overwrite:"旧值覆盖",conditional:"条件更新",committed:"写后提交",rolled_back:"写后回滚",writer_busy:"写锁超时",header:"批次头中断",model:"模型行中断",partial:"部分明细中断",retry:"重试与并发读"};
  options("tx",Object.entries(labels));
  const draw=()=>html("events",table(["会话","动作","观测值","耗时 ms","错误码"],
    data.tx.filter(r=>r.scenario===value("tx")).map(r=>[r.session,safe(r.phase),safe(r.observed),n(r.elapsed_ms),+r.error_code||"—"]))+
    "<p>live 依次列出当前评分和票数。saved 依次列出批次、名次和电影编号。write5 返回受影响的行数，0 表示检测到冲突。</p>");
  on("tx",draw);draw();
}
const embedded=parent!==window && new URLSearchParams(location.search).get("embedded")==="1";
let full=false, request=0, displayed=null;
const send=message=>parent.postMessage(message,"*");
function guestEase(){
  if(!embedded||!full||$("rec").hidden)return;
  const history=guestHistory();
  if(displayed===JSON.stringify(history))return;
  displayed=null;
  text("easePicks","正在计算访客推荐…");
  send({type:"guest",history,request:++request});
}
function connectHome(){
  if(!embedded)return;
  document.body.classList.add("embedded");
  $("returnEase").hidden=false;
  click("returnEase",()=>send({type:"tryEase"}));
  window.addEventListener("message",event=>{
    if(event.source!==parent||event.origin!==(location.protocol==='file:'?'null':location.origin))return;
    const msg=event.data;
    if(msg?.type==="pause")stop();
    if(msg?.type==="context"){
      full=msg.full===true;
      text("easeParam","λ = "+msg.lambda);
      if(!full)displayed=null;
      if(!full)text("easePicks","在顶部导入 ml-100k.zip 即可计算访客的 EASE 前五名。下方四份榜单可直接试用。");
      if(["ua","ub"].includes(msg.split)){
        // 从首页结果跳入时先展示同一划分，普通入口先展示访客操作。
        $("rec").prepend($("labMetrics"));
        $("split").value=msg.split;
        officialProfile=msg.profile==="selected"?"selected":"fixed10";
        $("truth").value="original";$("metricK").value="10";metrics();show("rec");
      }else guestEase();
    }
    if(msg?.type==="picks"&&msg.request===request&&full){
      displayed=JSON.stringify(guestHistory());
      html("easePicks",msg.items.map(([m,score],i)=>
        '<div class="rank" data-m="'+Number(m)+'"><span>'+(i+1)+'</span><div style="grid-column:2/-1">'+
        title(m)+'<small>#'+Number(m)+' · '+(score>0?"个性化 · "+n(score):"热门补位")+'</small></div></div>').join("")||"<p>暂无未评电影。</p>");
    }
  });
  new ResizeObserver(()=>send({type:"resize",height:Math.ceil(document.body.getBoundingClientRect().height)+2})).observe(document.body);
  send({type:"ready"});
}
const accounts=[[],[]];
const edits=()=>accounts[$("guest").selectedIndex];
// 保留每次编辑供撤销。所有访客模型共用同一份按电影实体取最后一次评分的历史。
function guestHistory(){
  return [...new Map(edits().map(([id,rating])=>[data.f.movies[id-1][1],rating]))];
}
function recommend(){
  guestEase();
  const history=guestHistory(), avg=history.reduce((s,[,x])=>s+x,0)/Math.max(1,history.length);
  const high=history.some(([,x])=>x>=4), flat=history.every(([,x])=>x===avg);
  const hint=!history.length?"还没有评分，先看热门电影。":high?"已有高分，使用 4、5 分正反馈。":flat?
    "低分全部相同，无法区分偏好，按热门补位。":"没有高分，用评分与个人均值的差计算相对偏好。";
  $("undo").disabled=$("erase").disabled=!history.length;
  html("history",'<div class="chips">'+history.map(([i,v])=>`<b>#${i} · ${v} 分</b>`).join("")+"</div><p>"+hint+"</p>");
  const films=data.f.movies,blocked=new Set(history.map(([m])=>films[m-1][1]));
  html("suggest",["ItemCF","ItemCF-IUF","IUF-Weighted","Popular"].map((method,j)=>{
    const scores=new Map(),seen=new Set(blocked),picks=[];
    for(const [m,v] of history){
      const weight=high?(j===2?Math.max(0,v-3):Number(v>=4)):v-avg;
      if(!weight||j===3) continue;
      for(const [id,w] of data.guest.neighbors[Number(j>0)][m-1])scores.set(id,(scores.get(id)||0)+weight*w);
    }
    const entries=films.map(([m,e,,,t,pop])=>[m,scores.get(m)||0,e,pop]);
    function take(items,positive){
      for(const [m,score,e,pop] of items){
        if(picks.length===5)break;
        if(seen.has(e)||(positive&&score<=1e-12))continue;
        seen.add(e);picks.push([m,positive?"个性化 · "+n(score):j===3?"热门 · "+pop+" 票":"热门补位"]);
      }
    }
    if(j!==3)take(entries.sort(order),true);
    take(entries.sort((a,b)=>b[3]-a[3]||a[0]-b[0]),false);
    return `<article><h2>${method}</h2>`+picks.map(([m,label],i)=>
      `<div class="rank" data-m="${m}"><span>${i+1}</span><div style="grid-column:2/-1">${title(m)}<small>#${m} · ${label}</small></div></div>`).join("")+"</article>";
  }).join(""));
}
let officialProfile="fixed10";
function metrics(){
  const groups=new Map(),d=value("split");
  const official=d==="ua"||d==="ub",profile=official?officialProfile:"fixed10";
  $("profile").disabled=!official;
  $("profile").value=profile;
  text("profileTag",!official?"时间切分仅测 L = 10":profile==="selected"?"各模型独立选参":"近邻模型 L = 10");
  // EASE 和 BPR-MF 的结果不依赖近邻数，各方案共用，不能把两套近邻结果求均值。
  for(const row of data.metrics.filter(r=>r.dataset===d&&r.k===value("metricK")&&r.truth===value("truth")&&
    (r.profile===profile||r.profile==="extension"))){
    if(!groups.has(row.method))groups.set(row.method,[]);
    groups.get(row.method).push(row);
  }
  const r=groups.get("ItemCF")[0],split=data.splits[d];
  text("labParams", official ?
    "EASE 与 BPR-MF 在 "+d+" 自己的训练集内选参，EASE λ = "+data.ease[d]+"。" :
    "时间切分的 EASE 对照固定 λ = "+data.ease.temporal+"。");
  html("metrics",`<p>共 ${r.served} 名用户，${r.valid} 人有可评高分，${split.cold} 人无训练历史。测试记录 ${split.test} 条。</p>`+
    table(["模型","参数","召回率","精确率","NDCG","覆盖率","多样性","补位数"],
      ["Popular","ItemCF","ItemCF-IUF","IUF-Weighted","EASE","BPR-MF"].map(name=>{
        const rows=groups.get(name);
        const param=name==="Popular"?"—":(name==="EASE"?"λ=":name==="BPR-MF"?"维数=":"L=")+Number(rows[0].param);
        const avg=k=>rows.reduce((s,row)=>s+Number(row[k]),0)/rows.length;
        return [name,param,pct(avg("recall"))+bar(100*avg("recall")),pct(avg("precision")),n(avg("ndcg"),4),
                pct(avg("coverage"))+bar(100*avg("coverage")),n(avg("diversity")),n(avg("pads"),rows.length===1?0:1)];
      })));
}
function initRec(){
  const films=new Map();
  for(const [id,entity] of data.f.movies){
    if(!films.has(entity))films.set(entity,[]);
    films.get(entity).push("#"+id);
  }
  options("film",[...films].map(([id,ids])=>[id,ids.join(" / ")+"  "+data.guest.titles[id-1]]));
  for(let i=1;i<=5;i++){
    const b=document.createElement("button");b.textContent=i+" 分";
    b.onclick=()=>{
      const id=+value("film");
      if(!data.f.movies[id-1])return;
      edits().push([id,i]);recommend();
    };
    $("stars").append(b);
  }
  click("undo",()=>{edits().pop();recommend()});click("erase",()=>{edits().length=0;recommend()});
  on("guest",recommend);recommend();
  options("split",[["ua","官方 ua"],["ub","官方 ub"],["personal","逐人时间"],["global","全局时间"]]);
  options("truth",[["original","原电影编号"],["reachable","可达编号"],["entity","可推荐实体"]]);
  options("metricK",[5,10,20].map(i=>[i,"K = "+i]));$("metricK").value="10";
  on("profile",()=>{officialProfile=value("profile");metrics()});
  on("split truth metricK",metrics);metrics();
}
try{
  if(data?.version!==3||data?.mode!=="full"||data?.sources?.length!==7||!data?.guest?.titles?.length)return;
  document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>{
    if(b.dataset.id==="rec")$("rec").append($("labMetrics"));
    show(b.dataset.id);
  });
  initFilter();initStore();initDb();initRec();
  html("sources",table(["模块","目录","清单 SHA-256 前 16 位"],data.sources.map(r=>[r.task,safe(r.batch),safe(r.manifest.slice(0,16))])));
  show(location.hash==="#db"?"db":"filter");$("app").hidden=false;$("error").hidden=true;connectHome();
}catch(e){
  text("error","实验数据不完整，无法展示。请检查导出文件和页面版本是否配套。");
  console.error(e);
}
})();
