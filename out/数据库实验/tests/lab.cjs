// End-to-end tests using only local files and an installed browser.
const fs = require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const {pathToFileURL}=require("node:url"), {chromium}=require("playwright");
const root=path.resolve(__dirname,".."),site=process.env.LAB_SITE||path.join(root,"web/lab");
const expected=JSON.parse(fs.readFileSync(0,"utf8")||"{}");
const shot=process.env.LAB_SHOTS;
(async()=>{
 const browser=await chromium.launch(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{channel:"chrome"});
 try{
  const p=await browser.newPage({offline:true,viewport:{width:1320,height:880}});
  const errors=[];
  p.on("pageerror",err=>errors.push(err.message));
  p.on("request",req=>{if(!req.url().startsWith("file:"))errors.push(req.url())});
  const open=()=>p.goto(pathToFileURL(path.join(site,"index.html")).href);
  const click=id=>p.locator("#"+id).click(),pick=(id,v)=>p.selectOption("#"+id,String(v));
  const tab=id=>p.locator('nav button[data-id="'+id+'"]').click();
  const visible=async id=>assert.ok(await p.locator("#"+id).isVisible(),id);
  const photo=async name=>{if(shot)await p.screenshot({path:path.join(shot,name+".png")})};
  const ranked=()=>p.locator("#ranking .rank").evaluateAll(rr=>rr.map(r=>[+r.dataset.m,+r.dataset.v]));
  const recs=()=>p.locator("#suggest article").evaluateAll(rr=>rr.map(r=>Array.from(r.querySelectorAll(".rank"),x=>+x.dataset.m)));
  await open();await visible("app");await photo("filter");
  if(expected.fixed){
   const compare=await p.evaluate(()=>{
     const el=id=>document.getElementById(id);
     return MOVIE_LAB.cases.map(c=>{
       el("clear").click();
       for(const key of ["user","year","minimum","k","change"]){
         el(key==="k"?"K":key==="change"?"edit":key).value=c[key];
       }
       for(const b of document.querySelectorAll("#genres button"))if(c.mask&b.dataset.mask)b.click();
       el("edit").dispatchEvent(new Event("change"));
       return {counts:[...document.querySelectorAll("#funnel b")].map(b=>+b.innerText),
         picks:[...document.querySelectorAll("#ranking .rank")].map(r=>[+r.dataset.m,+r.dataset.v]),
         scanned:Number(el("scanned").innerText.match(/\d+/)[0])};
     });
   });
   assert.equal(compare.length,expected.fixed.length);
   for(let i=0;i<compare.length;i++)assert.deepEqual(compare[i],expected.fixed[i],"case "+i);
  }
  await pick("source","fixture");assert.deepEqual(await ranked(),[[41,7],[10,6],[11,6]]);
  await pick("K",5);assert.equal((await ranked()).length,3);
  await click("clear");assert.deepEqual((await ranked()).slice(0,3),[[30,9],[41,7],[10,6]]);
  await pick("edit",5);assert.ok(!(await ranked()).some(([m])=>[20,21].includes(m)));
  await pick("edit",-1);assert.deepEqual((await ranked())[0],[20,12]);
  await p.fill("#year","3000");assert.equal((await ranked()).length,0);
  await click("clear");assert.ok((await ranked()).length>0);
  await p.locator('[data-id="store"]').first().focus();await p.keyboard.press("Enter");
  await visible("store");await photo("store");await click("play");await click("play");
  assert.equal(await p.textContent("#play"),"播放");await click("reset");
  const trace=await p.evaluate(()=>{
    const rows=[];
    for(const [i,r] of MOVIE_LAB.trace.entries()){
      if(i)document.getElementById("next").click();
      const seen=[...document.querySelectorAll("#trace tbody tr")].map(el=>+el.lastElementChild.textContent);
      rows.push(document.getElementById("trace").textContent.includes("有效记录 "+r.active+" 条")&&
        (!"GTF".includes(r.op)||JSON.stringify(seen)===JSON.stringify(["array","sorted","hash","indexed"].map(k=>r.visits[k]))));
    }
    return rows;
  });
  assert.equal(trace.length,29);assert.ok(trace.every(Boolean));await click("reset");
  for(let i=0;i<5;i++)await click("hn");
  assert.deepEqual(await p.locator(".heap div").evaluateAll(rr=>rr.map(r=>+r.dataset.id)),[10,41,30]);
  await click("hr");await pick("bench","10000000-hot-mixed");await pick("algoK",500);
  assert.equal(await p.locator("#perf tbody tr").count(),6);
  assert.equal(await p.locator("#selectors tbody tr").count(),4);
  await tab("db");await pick("tx","conditional");await photo("db");
  assert.match(await p.innerText("#localDB"),/每轮追加 47150 行/);
  assert.match(await p.innerText("#sqlDate"),/2026-12-31.*五模型/);
  assert.match(await p.innerText("#sqlEngine"),/Express.*377,200 行.*训练交集 0/);
  assert.match(await p.innerText("#sqlReads"),/仅首批出现\s+1,958\s+6/);
  assert.match(await p.innerText("#sqlWrites"),/追加 47,150 条\s+390\.632\s+692\.5455/);
  for(const id of ["sqlPlans","sqlTx","sqlF1","archive"]){
    await p.locator("#"+id).locator("..").locator("summary").click();
    await visible(id);
  }
  assert.equal(await p.locator("#sqlPlans tbody tr").count(),3);
  assert.match(await p.innerText("#sqlPlans"),/100\s+195\s+8\s+37,711\s+1/);
  assert.match(await p.innerText("#sqlTx"),/1222.*3 个写入位置.*2627/);
  const case2=await p.locator("#sqlF1 tbody tr").evaluateAll(rr=>rr.map(r=>
    [+r.cells[1].textContent.match(/^#(\d+)/)[1],+r.cells[2].textContent]));
  assert.equal(case2.length,10);
  if(expected.fixed)assert.deepEqual(case2,expected.fixed[2].picks);
  assert.match(await p.innerText("#archive"),/301,760.*[\s\S]*截断/);
  assert.match(await p.innerText("#events"),/write5/);
  await tab("rec");await photo("rec");
  const initial=await recs();
  assert.ok(initial.every(r=>r.length===5&&String(r)===String(initial[0])));
  const rate=i=>p.locator("#stars button").nth(i-1).click();
  await rate(1);await pick("film",50);await rate(1);
  assert.match(await p.innerText("#history"),/相同/);const flat=await recs();
  await rate(3);assert.match(await p.innerText("#history"),/个人均值/);
  const low=await recs();assert.notDeepEqual(low,flat);
  if(expected.low)assert.deepEqual(low,expected.low);
  await rate(5);assert.match(await p.innerText("#history"),/已有高分/);
  if(expected.high)assert.deepEqual(await recs(),expected.high);
  await click("undo");assert.deepEqual(await recs(),low);
  await pick("guest","访客 B");assert.deepEqual(await recs(),initial);
  await pick("guest","访客 A");assert.deepEqual(await recs(),low);
  await click("erase");assert.deepEqual(await recs(),initial);
  const films=await p.locator("#film option").evaluateAll(opts=>opts.map(o=>+o.value));
  assert.equal(films.length,1664);assert.equal(new Set(films).size,1664);
  assert.ok(films.includes(246)&&!films.includes(268));
  assert.match(await p.locator('#film option[value="246"]').innerText(),/#246 \/ #268/);
  await pick("film",246);await rate(5);
  const first=await recs();
  assert.ok(first.every(list=>!list.some(m=>m===246||m===268)));
  // 模拟另一个入口传来同片的旧编号，覆盖、撤销和访客隔离必须按实体生效。
  await p.locator("#film").evaluate(s=>s.add(new Option("#268","268")));
  await pick("film",268);await rate(1);
  assert.deepEqual(await p.locator("#history b").allTextContents(),["#246 · 1 分"]);
  assert.match(await p.innerText("#history"),/相同/);
  await pick("guest","访客 B");assert.deepEqual(await recs(),initial);
  await pick("guest","访客 A");await click("undo");
  assert.deepEqual(await p.locator("#history b").allTextContents(),["#246 · 5 分"]);
  assert.deepEqual(await recs(),first);
  await click("erase");await p.locator('#film option[value="268"]').evaluate(o=>o.remove());
  await pick("split","ub");await pick("profile","selected");
  const iuf=p.locator('#metrics tbody tr').filter({hasText:"ItemCF-IUF"});
  assert.match(await iuf.innerText(),/L=300\s+25\.32%/);
  await pick("profile","fixed10");assert.match(await iuf.innerText(),/L=10\s+24\.80%/);
  await pick("profile","selected");await pick("split","ua");
  assert.match(await iuf.innerText(),/L=150\s+/);
  for(const split of ["ua","ub","personal","global"]){
    await pick("split",split);
    const official=["ua","ub"].includes(split);
    assert.equal(await p.isDisabled("#profile"),!official);
    for(const profile of official?["fixed10","selected"]:["fixed10"]){
      if(official)await pick("profile",profile);
      assert.equal(await p.inputValue("#profile"),profile);
      for(const k of [5,10,20]){
        await pick("metricK",k);
        for(const truth of ["original","reachable","entity"]){
          await pick("truth",truth);
          assert.equal(await p.locator("#metrics tbody tr").count(),6);
          assert.doesNotMatch(await p.textContent("#labMetrics"),/NaN|undefined/);
          if(!official)assert.match(await iuf.innerText(),/L=10\s+/);
        }
      }
    }
  }
  await pick("split","ub");assert.equal(await p.inputValue("#profile"),"selected");
  await p.setViewportSize({width:360,height:800});
  for(const name of ["rec","db","store","filter"]){
    await tab(name);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),name);
  }
  await pick("source","f");await p.evaluate(()=>window.scrollTo(0,0));await photo("mobile");
  await p.route("**/lab_snapshot.js",r=>r.abort());await open();await visible("error");
  assert.match(await p.innerText("#error"),/\blab_snapshot\.js\b/);
  assert.deepEqual(errors,[]);
  console.log("PASS lab: desktop, mobile, keyboard, offline, missing data, scenarios="+(expected.fixed?.length||0));
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
