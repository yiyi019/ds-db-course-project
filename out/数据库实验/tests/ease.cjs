// 由 test_ease.py 从同一份本地数据计算参考榜单。
const {chromium} = require('playwright');
const {pathToFileURL} = require('node:url');
const path = require('node:path');
const assert = require('node:assert/strict');
const input = JSON.parse(require('node:fs').readFileSync(0,'utf8'));

async function test(browser) {
  const page = await browser.newPage({offline:true});
  page.setDefaultTimeout(9000);
  const errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  page.on('request',r=>{if(!r.url().startsWith('file:'))errors.push(r.url())});
  await page.goto(pathToFileURL(path.resolve(__dirname,'../01_双击演示.html')).href);
  const query = async u => {
    await page.fill('#uid',String(u));
    await page.click('form .action');
  };
  const ids = ()=>page.evaluate(()=>current.cf);
  await page.selectOption('#algorithm','EASE');
  assert.ok(await page.isDisabled('#neighbors'));
  assert.ok(await page.isHidden('#neighborControl'));
  const sample=await ids();
  await page.getByLabel('夜航 评分').selectOption('2');
  assert.notDeepEqual(await ids(),sample);
  await page.click('#undo');
  assert.deepEqual(await ids(),sample);
  await page.click('#explain');
  assert.match(await page.innerText('#contributions'),/学习系数/);
  assert.doesNotMatch(await page.innerText('#contributions'),/相似度/);
  await page.keyboard.press('Escape');
  await page.click('#stats');
  for(const [split,hits] of [['ua','1,630'],['ub','1,612']]){
    await page.selectOption('#dataset',split);
    for(const profile of ['selected','fixed10']){
      await page.selectOption('#profile',profile);
      assert.equal(await page.locator('#fiveTable tbody tr').count(),5);
      assert.equal(await page.locator('#modelTable tbody tr').count(),4);
      assert.equal(await page.locator('#fiveTable tbody tr:last-child td').nth(1).textContent(),hits);
    }
  }
  const lab=page.frameLocator('#labFrame');
  for(const [split,profile] of [['ub','selected'],['ua','fixed10'],['ua','selected'],['ub','fixed10']]){
    await page.click('#stats');
    await page.selectOption('#dataset',split);await page.selectOption('#profile',profile);
    const home=await page.locator('#fiveTable tbody tr').evaluateAll(tr=>tr.map(row=>{
      const [name,param,,precision,recall,,coverage]=Array.from(row.cells,c=>c.textContent);
      return [name,/^\d+$/.test(param)?'L='+param:param,recall,precision,coverage];
    }));
    await page.click('#labCompare');
    await lab.locator('#rec').waitFor();
    const frame=page.frames().find(f=>f.url().includes('lab/index.html'));
    await frame.waitForFunction(([d,p])=>document.getElementById('split').value===d&&
      document.getElementById('profile').value===p,[split,profile]);
    assert.equal(await lab.locator('#truth').inputValue(),'original');
    assert.equal(await lab.locator('#metricK').inputValue(),'10');
    const compared=await lab.locator('#metrics tbody tr').evaluateAll(tr=>tr.slice(0,5).map(
      row=>[0,1,2,3,5].map(i=>row.cells[i].textContent)));
    assert.deepEqual(compared,home);
    await lab.locator('#truth').selectOption('entity');
    await lab.locator('#metricK').selectOption('20');
  }
  assert.match(await lab.locator('#easePicks').innerText(),/导入/);
  await lab.locator('#returnEase').click();
  await page.locator('#main').waitFor();
  assert.deepEqual(await ids(),sample);
  await page.setInputFiles('#file',input.archive);
  await page.waitForFunction(()=>real&&initial.length===100000);
  await query(3);
  await page.click('#openCatalog');
  for(const q of ['猜情寻','#268']){
    await page.fill('#catalogQuery',q);
    assert.equal(await page.locator('.filmCard').getAttribute('data-id'),'268');
    assert.match(await page.innerText('.catalogRating'),/我的评分 3/);
  }
  await page.fill('#catalogQuery','#246');
  assert.match(await page.innerText('.catalogRating'),/#246.*同片 #268 已评 3 分/);
  await page.click('.filmCard');
  assert.match(await page.innerText('#filmLabel'),/编号 246/);
  assert.match(await page.innerText('#contributions'),/当前编号暂无评分[\s\S]*同片编号 #268 已评分 3 分/);
  await page.click('#contributions button');
  assert.equal(await page.inputValue('#search'),'268');
  assert.equal(await page.inputValue('#history select'),'3');
  await page.selectOption('#history select','4');
  await page.click('#openCatalog');await page.click('.filmCard');
  assert.match(await page.innerText('#contributions'),/#268 已评分 4 分/);
  await page.click('#contributions button');await page.click('#undo');
  await query(50);await page.click('#openCatalog');await page.fill('#catalogQuery','#246');
  await page.click('.filmCard');
  assert.match(await page.innerText('#contributions'),/我的评分 · 3 分[\s\S]*同片编号 #268 已评分 4 分/);
  assert.equal(await page.locator('#contributions button').count(),2);
  await page.locator('#contributions button').last().click();
  assert.equal(await page.inputValue('#history select'),'4');
  await query(1);
  await page.evaluate(cases=>{
    let negative=false;
    for(const [weight,uid,k,expected] of cases){
      user=uid;
      el('limit').value=k;
      const r=rank(statsCache,weight);
      if(r.cf.length!==k||new Set(r.cf.map(m=>entity[m])).size!==k)throw Error('长度或实体重复');
      const blocked=new Set([...rows.get(uid).keys()].map(i=>entity[i]));
      for(const [i,m] of r.cf.entries()){
        const [id,score]=expected[i];
        if(id!==m||Math.abs(score-r.scores[m])>1e-9||blocked.has(entity[m]))
          throw Error([uid,weight,i,id,m,score,r.scores[m]].join('/'));
        if(i>=r.personal)continue;
        const terms=explainTerms(m,r);
        if(Math.abs(terms.reduce((v,t)=>v+t.value,0)-score)>1e-9)throw Error('解释与排名不一致');
        negative ||= terms.some(t=>t.value<0);
      }
    }
    if(!negative)throw Error('缺少负贡献');
  },input.cases);
  await query(685);
  const original=await ids();
  assert.match(await page.innerText('#basis'),/同号时加分，异号时减分/);
  assert.doesNotMatch(await page.innerText('#basis'),/低于均分的电影减分/);
  assert.ok(await page.evaluate(()=>current.cf.some(m=>explainTerms(m,current).some(t=>
    t.weight<0 && t.coefficient<0 && t.value>0 && rows.get(user).get(t.id)===1))));
  assert.match(await page.innerText('#cf'),/正向贡献/);
  assert.equal(await page.evaluate(()=>current.personal),10);
  await page.selectOption('#weights','binary');
  assert.equal(await page.evaluate(()=>current.personal),0);
  await page.selectOption('#weights','adaptive');
  await page.fill('#search','269');
  await page.selectOption('#history select','4');
  assert.deepEqual(await ids(),input.edit.map(([m])=>m));
  await page.click('#labTab');
  for(const section of ['filter','store','db','rec']){
    await lab.locator('[data-id="'+section+'"]').click();
    await lab.locator('#'+section).waitFor();
  }
  await lab.locator('#stars button').nth(2).click();
  await lab.locator('#film').selectOption('2');
  await lab.locator('#stars button').first().click();
  await lab.locator('#easePicks .rank').nth(4).waitFor();
  const picks=()=>lab.locator('#easePicks .rank').evaluateAll(a=>a.map(x=>+x.dataset.m));
  assert.deepEqual(await picks(),input.guest.map(([m])=>m));
  await lab.locator('#film').selectOption('246');
  await lab.locator('#stars button').last().click();
  await lab.locator('#easePicks .rank').nth(4).waitFor();
  const withAlias=await picks();
  assert.ok(!withAlias.some(m=>m===246||m===268));
  assert.ok(await page.evaluate(()=>JSON.stringify(guestRanking([[246,5],[268,1]]))===
    JSON.stringify(guestRanking([[246,1]]))));
  await lab.locator('#stars button').first().click();
  await lab.locator('#easePicks .rank').nth(4).waitFor();
  assert.deepEqual(await picks(),await page.evaluate(()=>guestRanking([[1,3],[2,1],[246,1]]).map(([m])=>m)));
  await lab.locator('#undo').click();await lab.locator('#easePicks .rank').nth(4).waitFor();
  assert.deepEqual(await picks(),withAlias);
  await lab.locator('#undo').click();await lab.locator('#easePicks .rank').nth(4).waitFor();
  assert.deepEqual(await picks(),input.guest.map(([m])=>m));
  await lab.locator('#returnEase').click();
  await page.locator('#main').waitFor();
  assert.deepEqual(await ids(),input.edit.map(([m])=>m));
  await page.click('#undo');
  assert.deepEqual(await ids(),original);
  await page.click('#reset');
  assert.deepEqual(await ids(),original);
  await page.selectOption('#algorithm','ItemCF');
  assert.ok(await page.isEnabled('#neighbors'));
  await page.setViewportSize({width:360,height:810});
  for(const id of ['play','stats','labTab']){
    await page.click('#'+id);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  await lab.locator('#easePicks .rank').nth(4).waitFor();
  assert.deepEqual(await picks(),input.guest.map(([m])=>m));
  assert.ok(await lab.locator('body').evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await lab.locator('#returnEase').click();
  await page.locator('#main').waitFor();
  assert.equal(await page.inputValue('#algorithm'),'EASE');
  assert.equal(await page.inputValue('#uid'),'685');
  assert.deepEqual(errors,[]);
  console.log('EASE PASS');
}

(async()=>{
  const b=await chromium.launch(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{channel:'chrome'});
  try{await test(b)}finally{await b.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
