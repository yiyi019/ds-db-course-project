'use strict';
const {chromium}=require('playwright');
const assert=require('node:assert/strict');

async function check(browser,base){
  const page=await browser.newPage(),other=await browser.newPage();
  const errors=[];
  for(const p of [page,other]){
    p.setDefaultTimeout(12000);
    p.on('pageerror',e=>errors.push(e.message));
    p.on('request',r=>{if(!r.url().startsWith(base))errors.push(r.url())});
    await p.goto(base);
    await p.waitForFunction(()=>window.commitRating&&real&&initial.length===100000);
    assert.ok(await p.isHidden('#diff'));
    assert.doesNotMatch(await p.innerText('#note'),/新进|退出/);
  }
  const rank=p=>p.evaluate(()=>current.cf);
  const search=(p,q)=>p.fill('#search',q);
  const saved=async(p,n)=>{
    await p.waitForFunction(n=>el('storageState').textContent.includes('版本 '+n+' '),n);
    assert.match(await p.innerText('#storageState'),/推荐与 Python 一致/);
  };
  await page.evaluate(()=>{
    const record=JSON.stringify([...rows.get(user)]);
    for(const method of ['ItemCF','ItemCF-IUF','IUF-Weighted','EASE']){
      el('algorithm').value=method;
      for(const strategy of ['adaptive','binary','centered','raw']){
        const base=rank(statsCache,strategy);
        const m=base.cf[0],id=base.why[m];
        const whatIf=rank(statsCache,strategy,null,id);
        const contribution=explainTerms(m,base).find(t=>t.id===id).value;
        if(Math.abs(Math.max(0,base.scores[m]-contribution)-whatIf.scores[m])>1e-9)
          throw Error(method+' / '+strategy+' 反事实得分错误');
        if(whatIf.cf.includes(id)||JSON.stringify([...rows.get(user)])!==record)
          throw Error('屏蔽评分影响了真实数据');
      }
    }
    el('algorithm').value='ItemCF';
  });
  await page.click('#openCatalog');
  assert.match(await page.innerText('#catalogCount'),/^1664 部/);
  for(const q of ['猜情寻','Chasing Amy']){
    await page.fill('#catalogQuery',q);
    assert.equal(await page.locator('.filmCard').count(),1);
    assert.match(await page.innerText('#catalogCount'),/^1 部/);
  }
  for(const id of [246,268]){
    await page.fill('#catalogQuery','#'+id);
    assert.equal(await page.locator('.filmCard').getAttribute('data-id'),String(id));
  }
  await page.fill('#catalogQuery','星球大战');
  assert.equal(await page.locator('.filmCard').count(),3);
  await page.selectOption('#catalogGenre','科幻');
  assert.equal(await page.locator('.filmCard[data-id="50"]').count(),1);
  await page.selectOption('#catalogGenre','');
  await page.fill('#catalogQuery','#1');
  await page.click('.filmCard[data-id="1"]');
  assert.match(await page.innerText('#movieMeta'),/玩具总动员/);
  await page.click('#closeDetails');
  await page.keyboard.press('Escape');
  assert.ok(await page.isHidden('#catalogDialog'));
  await search(page,'玩具 总动员');
  assert.equal(await page.locator('#history b').innerText(),'Toy Story (1995)');
  await page.selectOption('#algorithm','EASE');
  const before=await rank(page);
  await page.click('#explain');
  await page.click('.impactControls button');
  const [score,after,change]=await page.evaluate(()=>[
    current.scores[current.cf[0]],Number(document.querySelector('.impactResult').dataset.score),
    Math.max(...explainTerms(current.cf[0],current).map(t=>t.value))]);
  assert.ok(Math.abs(score-change-after)<1e-10);
  assert.deepEqual(await rank(page),before);
  await page.keyboard.press('Escape');
  await page.selectOption('#history select','2');
  await saved(page,1);
  const modified=await rank(page);
  assert.notDeepEqual(modified,before);
  await search(other,'1');
  await other.selectOption('#history select','3');
  await other.waitForFunction(()=>el('note').textContent.includes('其他窗口'));
  assert.equal(await other.inputValue('#history select'),'2');
  await page.reload();
  await page.waitForFunction(()=>window.commitRating&&real);
  assert.equal(await page.inputValue('#algorithm'),'EASE');
  assert.deepEqual(await rank(page),modified);
  assert.ok(await page.isHidden('#diff'));
  assert.equal(await page.locator('#changes .change').count(),0);
  assert.doesNotMatch(await page.innerText('#note'),/新进|退出/);
  await search(page,'1');
  assert.equal(await page.inputValue('#history select'),'2');
  await page.click('#undo');await saved(page,2);
  assert.deepEqual(await rank(page),before);
  await page.fill('#uid','685');await page.click('form .action');
  assert.match(await page.innerText('#basis'),/同号时加分，异号时减分/);
  await search(page,'269');await page.selectOption('#history select','4');await saved(page,3);
  await page.click('#reset');await saved(page,4);
  assert.equal(await page.inputValue('#history select'),'3');
  await page.click('#stats');
  assert.equal(await page.locator('#evidenceTable tbody tr').count(),5);
  assert.match(await page.innerText('#evidenceTable'),/51.97%/);
  await page.selectOption('#dataset','ub');
  assert.match(await page.innerText('#evidenceTable'),/50.05%/);
  await page.selectOption('#profile','selected');
  await page.click('#labCompare');
  const frame=page.frameLocator('#labFrame');
  await frame.locator('#metrics tbody tr').filter({hasText:'ItemCF-IUF'}).filter({hasText:'25.32%'}).waitFor();
  assert.equal(await frame.locator('#profile').inputValue(),'selected');
  assert.equal(await frame.locator('#film option').count(),1664);
  await page.setViewportSize({width:360,height:780});
  for(const tab of ['stats','play','openCatalog']){
    await page.click('#'+tab);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),tab);
  }
  await page.click('#closeCatalog');
  await page.click('#labTab');
  await page.frameLocator('#labFrame').locator('#app').waitFor();
  assert.deepEqual(errors,[]);
  console.log('P1 PASS');
}
(async()=>{
  const b=await chromium.launch(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{channel:'chrome'});
  try{await check(b,process.argv[2])}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
