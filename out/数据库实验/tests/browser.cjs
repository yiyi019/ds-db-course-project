// 由 test_stage1.py 传入与 C11 和 Python 共享的评分样本。只使用已安装的浏览器。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL, fileURLToPath } = require('node:url');
const root = path.resolve(__dirname, '..');
const target = process.env.T1_WEB_ROOT || root;
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const sample = input.sample || input;
const zip = [path.join(root,'ml-100k.zip'), path.resolve(root,'../../ml-100k.zip')].find(f=>fs.existsSync(f));

async function checkStudy(page,data) {
  const rows = id=>page.locator('#'+id+' tbody tr').evaluateAll(
    tr=>tr.map(row=>Array.from(row.cells,c=>c.textContent)));
  const current = data.official ? await page.evaluate(()=>window.movieLabFive) : data;
  const chart = async (id,name,source=data)=>{
    const img=page.locator('#'+id);
    await img.evaluate(i=>i.decode());
    const url=new URL(await img.evaluate(i=>i.src));
    assert.equal(url.searchParams.get('batch'),source.batch);
    const base=data.official ? path.join(target,'runs',source.batch,'charts') : target;
    assert.equal(fileURLToPath(url),path.resolve(base,name+'.png'));
  };
  const pct=x=>(100*x).toFixed(2)+'%';
  const number=x=>x.toLocaleString('en-US');
  assert.equal(await page.locator('#baselineLink').isVisible(),data.official);
  if(data.official){
    assert.equal(await page.locator('#original').count(),0);
    assert.doesNotMatch(await page.locator('#results').innerText(),/初版历史记录/);
    const href=await page.locator('#baselineLink').evaluate(a=>a.href);
    assert.equal(fileURLToPath(href),path.join(target,'runs',data.batch,'baseline','01_双击演示.html'));
    assert.ok(fs.existsSync(fileURLToPath(href)));
  }
  for(const d of ['ub','ua'])for(const p of ['selected','fixed10']){
    await page.selectOption('#dataset',d);
    await page.selectOption('#profile',p);
    const group=data.models[d+'_'+p];
    assert.equal(group.length,data.easeLambda?5:4);
    assert.deepEqual(await rows('modelTable'),group.map(r=>[r.method,r.lambda?'λ='+r.lambda:String(r.L||'—'),
      number(r.hits),pct(r.precision),pct(r.recall),pct(r.ndcg),pct(r.coverage),number(r.covered)]));
    assert.ok((await page.locator('#modelLegend').textContent()).includes(String(group[0].users)));
    await chart('testPlot','test_'+d+'_'+p);
    if(data.official){
      await chart('fiveTestPlot','test_'+d+'_'+p,current);
      await chart('fiveValidationPlot','validation_'+d,current);
      assert.deepEqual(await rows('fiveTable'),current.models[d+'_'+p].map(r=>[r.method,
        r.lambda?'λ='+r.lambda:String(r.L||'—'),number(r.hits),pct(r.precision),pct(r.recall),
        pct(r.ndcg),pct(r.coverage),number(r.covered)]));
    }
    assert.equal(await page.locator('#weightStudy').isVisible(),!!data.weights);
    if(data.weights){
      assert.match(await page.locator('#weightSplit').innerText(),new RegExp(d+' 测试集'));
      assert.deepEqual(await rows('weightTable'),data.weights[d].map(r=>[r.label,number(r.hits),
        pct(r.precision),pct(r.recall),pct(r.ndcg),number(r.covered),number(r.fallback_slots)]));
    }
  }
  for(const mode of ['mixed','independent'])for(const n of [10000,50000,100000]){
    await page.selectOption('#workload',mode);
    await page.selectOption('#size',String(n));
    const group=current.timing[mode].filter(r=>r[0]===n);
    assert.equal(group.length,4);
    const names={array:'顺序表',sorted:'有序表',hash:'普通哈希表',indexed:'带索引哈希表'};
    assert.deepEqual(await rows('storeTable'),group.map(r=>[names[r[1]],
      ...r.slice(2,7).map(v=>v.toFixed(4)),(r[7]/1048576).toFixed(2)]));
    await chart('timingPlot','timing_'+mode,current);
  }
  await chart('validationPlot',data.lambdas?'validation_ua':'validation');
  await chart('memoryPlot','memory',current);
}

async function checkBrokenSnapshots(browser) {
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror',e=>errors.push(e.message));
  const original=fs.readFileSync(path.join(root,'web/official.js'),'utf8');
  let body;
  await page.route('**/web/official.js',route=>body===null ? route.abort() :
    route.fulfill({contentType:'text/javascript',body}));
  for(const change of [null,'delete m.models.ua_fixed10','delete m.models.ub_selected',
      'm.timing.mixed.pop()','m.models.ua_selected[1].recall=NaN','m.weights.ub.pop()',
      'window.movieLabResults={batch:"bad",trials:5}']){
    body=change===null ? null : original+'\n{const m=window.movieLabResults;'+change+'}';
    await page.goto(pathToFileURL(path.join(root,'01_双击演示.html')).href);
    const best=page.locator('#cf b'), before=await best.allTextContents();
    assert.equal(before.length,10);
    await page.locator('#stats').click();
    assert.ok(await page.isVisible('#fivePanel'));
    for(const id of ['archiveMetrics','weightStudy','baselineNav'])assert.ok(await page.isHidden('#'+id),id);
    assert.match(await page.innerText('#batchLabel'),/^正式批次/);
    assert.doesNotMatch(await page.innerText('#batchLabel'),/历史批次/);
    await page.selectOption('#dataset','ub');await page.selectOption('#profile','selected');
    assert.equal(await page.locator('#fiveTable tbody tr').count(),5);
    assert.match(await page.locator('#fiveTable tbody tr').nth(2).innerText(),/25\.32%/);
    assert.equal(await page.locator('#storeTable tbody tr').count(),4);
    for(const id of ['evidence','paired','labCompare'])assert.ok(await page.isVisible('#'+id),id);
    await page.locator('#currentPlots summary').click();
    await page.locator('#fiveTestPlot').evaluate(img=>img.decode());
    assert.match(await page.getAttribute('#fiveTestPlot','src'),/test_ub_selected\.png/);
    await page.locator('#play').click();
    await page.getByLabel('夜航 评分').selectOption('2');
    assert.notDeepEqual(await best.allTextContents(),before);
    await page.locator('#reset').click();
    assert.deepEqual(await best.allTextContents(),before);
  }
  body=original;
  await page.route('**/web/five.js',route=>route.abort());
  await page.goto(pathToFileURL(path.join(root,'01_双击演示.html')).href);
  await page.click('#stats');
  assert.match(await page.innerText('#fiveWarning'),/仅为四模型历史结果/);
  assert.ok(await page.isHidden('#fivePanel'));
  assert.ok(await page.isHidden('#evidence'));
  assert.match(await page.innerText('#batchLabel'),/^历史批次/);
  for(const broken of [null,'window.movieLabResults={batch:"broken"}']){
    body=broken;
    await page.goto(pathToFileURL(path.join(root,'01_双击演示.html')).href);
    await page.click('#stats');
    assert.ok(await page.isHidden('#study'));
    assert.match(await page.textContent('#studyNote'),broken===null?/缺少实验摘要/:/摘要不完整/);
    await page.click('#play');assert.equal(await page.locator('#cf b').count(),10);
  }
  assert.deepEqual(errors,[]);
  await page.close();
}

async function checkSources(page) {
  const basis=page.locator('#basis'), items=page.locator('#cf small');
  const strategy=page.locator('#weights');
  assert.equal(await strategy.inputValue(),'adaptive');
  const dedup=await page.evaluate(()=>{
    const previous=user;
    const id=m=>entity[m];
    const stats={entities:new Set(entity.slice(1)).size,lists:0};
    for(const option of el('weights').options){
      for(let u=1;u<=943;u++){
        user=u;
        const {hot,cf,personal}=rank(statsCache,option.value);
        const seen=new Set(Array.from(rows.get(user).keys(),id));
        for(const list of [hot,cf]){
          if(list.length!==10 || new Set(list.map(id)).size!==10 || list.some(m=>seen.has(id(m))))
            throw Error('影片重复或已评 '+u+' '+option.value);
          stats.lists++;
        }
        if(option.value==='adaptive' && u===656){
          if(!cf.includes(305)||cf.includes(865)||cf.includes(297)||personal!==10)
            throw Error('去重后没有按个性化顺序补齐');
        }
        if(u===40 && cf.some(m=>[297,865,246].includes(m)))throw Error('出现已评影片的其他编号');
      }
    }
    user=previous;
    return stats;
  });
  assert.deepEqual(dedup,{entities:1664,lists:943*4*2});
  // 逐项比较控制台和浏览器产生的电影编号与未舍入分数。
  if(input.weighted){
    for(const [key,users] of Object.entries(input.weighted)){
      await strategy.selectOption(key);
      for(const [u,expected] of Object.entries(users)){
        await page.fill('#uid',u);
        await page.locator('form .action').click();
        const rows=await page.evaluate(()=>{
          const {cf,scores}=rank();
          return cf.map(m=>[m,scores[m],titles[m]]);
        });
        assert.deepEqual(rows.map(r=>r[2]),await page.locator('#cf b').allTextContents());
        assert.deepEqual(rows.map(r=>r[0]),expected.map(r=>r[0]),key+' '+u);
        rows.forEach((r,i)=>assert.ok(Math.abs(r[1]-expected[i][1])<1e-10,key+' '+u+' '+i));
      }
    }
    await strategy.selectOption('adaptive');
  }
  async function verify(history,likes,personal,pads,reason) {
    const text=await basis.innerText();
    assert.ok(text.includes('历史评分 '+history+' 条，其中 4～5 分 '+likes+' 条'),text);
    assert.ok(text.includes('个性化推荐 '+personal+' 部 · 热门补位 '+pads+' 部'),text);
    assert.ok(text.includes(reason),text);
    const lines=await items.allTextContents();
    assert.equal(lines.length,personal+pads);
    lines.forEach((line,i)=>assert.match(line,i<personal?/^个性化 · .*《.*》[1-5] 分/:/^热门补位 · \d+ 次高分$/));
    assert.ok(await page.evaluate(()=>rank().cf.every(m=>!rows.get(user).has(m))));
  }
  await page.setViewportSize({width:390,height:850});
  assert.deepEqual(await page.locator('form button').allTextContents(),['查询','恢复评分']);
  await page.locator('#uid').fill('685');
  await page.getByRole('button',{name:'查询',exact:true}).click();
  const rating=page.locator('#history select');
  assert.equal(await rating.count(),20);
  await page.locator('#search').fill('269');
  assert.equal(await rating.inputValue(),'3');
  const before=await page.locator('#cf').innerText();
  const hot=await page.locator('#pop').innerText();
  await verify(20,0,10,0,'个人均分 2.05');
  assert.ok((await items.allTextContents()).every(line=>line.includes('3 分 · 高于均分')));
  await strategy.selectOption('binary');
  await verify(20,0,0,10,'没有 4～5 分记录');
  assert.deepEqual(await page.locator('#cf b').allTextContents(),await page.locator('#pop b').allTextContents());
  await strategy.selectOption('raw');
  await verify(20,0,10,0,'1～5 分都参与推荐');
  assert.notEqual(await page.locator('#cf').innerText(),before);
  await strategy.selectOption('centered');
  assert.equal(await page.locator('#cf').innerText(),before);
  assert.equal(await page.locator('#pop').innerText(),hot);
  await strategy.selectOption('adaptive');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  assert.ok((await basis.boundingBox()).y<(await page.locator('#pop').boundingBox()).y);
  await rating.selectOption('1');
  await verify(20,0,10,0,'个人均分 1.95');
  await rating.selectOption('4');
  await verify(20,1,7,3,'未评近邻不足');
  await page.selectOption('#threshold','5');
  assert.equal(await rating.count(),0);
  await verify(20,1,7,3,'未评近邻不足');
  await page.locator('#reset').click();
  await verify(20,0,10,0,'个人均分 2.05');
  assert.equal(await page.locator('#cf').innerText(),before);
  assert.equal(await rating.count(),20);
  await page.setViewportSize({width:1280,height:850});
  await page.evaluate(()=>load(['','A','B','B','C','D'],[[1,1,5],[2,1,5],[2,3,5],[3,2,4],
    [4,2,5],[5,4,4]],false,[],[0,1,2,2,4,5]));
  assert.deepEqual(await page.evaluate(()=>{
    const {hot,cf,personal}=rank();return {hot,cf,personal};
  }),{hot:[2,4,5],cf:[3,4,5],personal:1});
  for(const [ratings,personal,reason] of [
    [[],0,'暂无评分'],[[2,3],0,'没有 4～5 分记录'],[[3,2],1,'相对偏好'],[[1,1],0,'所有评分相同'],
    [[2,2],0,'所有评分相同'],[[3,3],0,'所有评分相同'],[[4,4],1,'未评近邻不足'],
    [[5,5],1,'未评近邻不足'],[[4,1],1,'未评近邻不足'],[[1,4],0,'没有可推荐的未评电影'],
    [[5,5,5,5,5,5],0,'暂无未评分的电影']]){
    await page.evaluate(r=>load(['','A','B','C','D','E','F'],
      [[2,1,5],[2,3,4],...r.map((v,i)=>[1,i+1,v])],false,[1,2]),ratings);
    await verify(ratings.length,ratings.filter(r=>r>=4).length,personal,6-ratings.length-personal,reason);
    if(!ratings.length){
      await page.locator('#reset').click();
      assert.match(await page.locator('#history').textContent(),/暂无评分/);
      await verify(0,0,0,6,'暂无评分');
    }
  }
}

async function check(page) {
  const errors = [];
  page.on('pageerror', e=>errors.push(e.message));
  page.on('console', e=>{if(e.type()==='error')errors.push(e.text())});
  await page.goto(pathToFileURL(path.join(target,'01_双击演示.html')).href);
  const field = page.locator('#search');
  const mode = page.locator('#searchMode');
  const movies = page.locator('#history b');
  const best = page.locator('#cf b');
  const history = page.locator('#history select');
  const snapshot = page.locator('#results');
  const initial = await best.allTextContents();
  const original = await snapshot.textContent();
  assert.deepEqual(await page.locator('form button').allTextContents(),['查询','恢复评分']);
  assert.equal(initial.length,10);
  await page.getByLabel('夜航 评分').selectOption('2');
  assert.equal((await best.allTextContents()).filter(m=>!initial.includes(m)).length,3);
  assert.equal(await snapshot.textContent(),original);
  await page.locator('#reset').click();
  assert.deepEqual(await best.allTextContents(),initial);

  await page.locator('#stats').click();
  await page.waitForFunction(()=>[...document.querySelectorAll('#results img')].every(img=>img.naturalWidth>0));
  const data = await page.evaluate(()=>window.movieLabResults);
  if (data) {
    assert.ok(data.batch);
    const batch = data.official ? await page.evaluate(()=>window.movieLabFive.batch) : data.batch;
    assert.equal(await snapshot.getAttribute('data-batch'),batch);
  }
  if (data?.kind==='stage2') {
    await checkStudy(page,data);
  } else if (data) {
    for (const k of ['better','worse','equal','users','best','trials']) {
      assert.equal(await page.locator('#'+k).textContent(),String(data[k]));
    }
    assert.ok((await page.locator('#gain').textContent()).includes(Math.abs(data.recall).toFixed(2)));
    assert.ok((await page.locator('#memory').textContent()).includes(Math.abs(data.memory).toFixed(1)));
    assert.ok((await page.locator('#results img').evaluateAll(imgs=>imgs.map(i=>i.src)))
      .every(src=>src.endsWith('?batch='+data.batch)));
  } else {
    assert.fail('配套的结果摘要未加载');
  }
  await page.setViewportSize({width:390,height:850});
  if(data?.kind==='stage2')assert.ok(await page.locator('#study .scroll').evaluateAll(
    blocks=>blocks.every(b=>b.scrollWidth<=b.clientWidth)));
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  await page.setViewportSize({width:1280,height:850});
  await page.locator('#play').click();
  assert.ok(zip,'需要本地官方 ml-100k.zip');
  await page.locator('#file').setInputFiles(zip);
  await page.waitForFunction(()=>document.getElementById('source').textContent.includes('MovieLens'));
  assert.equal(await movies.count(),272);
  for (const [q,title] of [['1','Toy Story (1995)'],['2','GoldenEye (1995)'],['50','Star Wars (1977)']]) {
    await field.fill(q);
    assert.deepEqual(await movies.allTextContents(),[title]);
  }
  await field.fill(' gOLdenEYe ');
  assert.deepEqual(await movies.allTextContents(),['GoldenEye (1995)']);
  await mode.selectOption('id');
  assert.equal(await movies.count(),0);
  await field.fill('2');
  await page.locator('#threshold').selectOption('4');
  assert.equal(await movies.count(),0);
  await field.fill('1');
  assert.equal(await movies.count(),1);
  await history.selectOption('2');
  assert.equal(await movies.count(),0);
  await page.locator('#threshold').selectOption('1');
  assert.equal(await history.inputValue(),'2');
  await field.fill('1995');
  assert.equal(await movies.count(),0);
  await mode.selectOption('title');
  const titles = await movies.allTextContents();
  assert.ok(titles.length>1 && titles.every(t=>t.includes('1995')));
  await field.fill('');
  assert.equal(await movies.count(),272);
  await field.fill('no-such-movie-12345');
  assert.equal(await movies.count(),0);
  await page.locator('#reset').click();
  assert.equal(await mode.inputValue(),'auto');
  assert.equal(await field.inputValue(),'');
  await field.fill('1');
  assert.equal(await history.inputValue(),'5');
  assert.equal(await snapshot.textContent(),original);
  // T1_WEB_ROOT 也可指向不可改写的旧版导出页。新版及项目主页必须验证来源提示。
  if(target===root || await page.locator('#weights').count())await checkSources(page);
  assert.equal(await snapshot.textContent(),original);
  const rankings = await page.evaluate(data=>{
    load(Array.from({length:1683},(_,i)=>String(i)),data,false);
    return [...rows.keys()].map(u=>{
      user=u;
      const {hot,votes}=rank();
      return hot.map(m=>[m,votes[m]]);
    });
  },sample);
  assert.deepEqual(errors,[]);
  return rankings;
}

(async()=>{
  const opts = process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:'chrome'};
  const browser = await chromium.launch({headless:true,...opts});
  try {
    if(target===root)await checkBrokenSnapshots(browser);
    const page = await browser.newPage();
    page.setDefaultTimeout(10000);
    process.stdout.write(JSON.stringify(await check(page)));
  } finally {
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
