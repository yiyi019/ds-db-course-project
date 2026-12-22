// 使用已经安装的 Playwright 和 Chrome。计时仅含改分、统计与排名，不含 DOM 渲染。
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

async function check(page) {
  const errors = [];
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(pathToFileURL(path.resolve(__dirname,'../01_双击演示.html')).href);
  await page.locator('#file').setInputFiles(process.argv[2]);
  await page.waitForFunction(()=>real && initial.length===100000);
  const steps = [[1],[1,1,4],[1,1,2],[42],[1,1,3],[1,2,5],[943],[1]];
  const before = await page.locator('#results').textContent();
  const report = await page.evaluate(steps=>{
    function rebuild() {
      const votes = new Int32Array(titles.length);
      const fans = Array.from({length:titles.length},()=>[]);
      for(const h of rows.values())for(const [m,r] of h)if(r>=4){votes[m]++;fans[m].push(h)}
      return {votes,fans};
    }
    function checkRank() {
      const got = rank(), expected = rank(rebuild());
      for(const key of ['hot','cf','votes','scores','why']) {
        if(got[key].length!==expected[key].length || got[key].some((v,i)=>v!==expected[key][i]))
          throw new Error('全量重算不一致 '+user+' '+key);
      }
      for(const [id,key] of [['pop','hot'],['cf','cf']]) {
        const rendered = [...el(id).querySelectorAll('b')].map(e=>e.textContent);
        if(rendered.length!==10 || rendered.some((t,i)=>t!==titles[expected[key][i]]))
          throw new Error('网页显示不一致 '+id);
      }
      return [...got.hot,...got.cf];
    }
    const original = checkRank();
    for(const [u,m,r] of steps) {
      if(user!==u) {
        el('uid').value=u;
        document.querySelector('form').requestSubmit();
      }
      if(m) {
        el('search').value=String(m);
        applyFilter();
        const select = el('history').querySelector('select');
        select.value=String(r);
        select.dispatchEvent(new Event('change'));
        if(rows.get(u).get(m)!==r)throw new Error('改分未生效');
      }
      checkRank();
    }
    el('reset').click();
    if(checkRank().some((id,i)=>id!==original[i]) || rows.get(1).get(1)!==5 || rows.get(1).get(2)!==3)
      throw new Error('重置后与初始状态不一致');
    function measure(cached) {
      reset();
      const start=performance.now();
      for(const [u,m,r] of steps) {
        user=u;
        if(m) {
          if(cached)editRating(rows.get(u),m,r);
          else rows.get(u).set(m,r);
        }
        if(cached)rank();else rank(rebuild());
      }
      return performance.now()-start;
    }
    measure(false);measure(true);
    const samples=[];
    for(let i=0;i<7;i++) {
      const pair={};
      for(const cached of (i%2?[true,false]:[false,true]))
        pair[cached?'cached':'full']=measure(cached);
      samples.push(pair);
    }
    reset();checkRank();
    const median = k=>samples.map(x=>x[k]).sort((a,b)=>a-b)[3];
    return {steps,states_checked:steps.length+2,ratings:initial.length,rounds:samples.length,
            unit:'ms/sequence',samples,medians:{full:median('full'),cached:median('cached')}};
  },steps);
  assert.equal(await page.locator('#results').textContent(),before);
  assert.deepEqual(errors,[]);
  return report;
}

(async()=>{
  const opts=process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:'chrome'};
  const browser=await chromium.launch({headless:true,...opts});
  try {
    const page=await browser.newPage();
    page.setDefaultTimeout(15000);
    process.stdout.write(JSON.stringify({chrome:browser.version(),...await check(page)}));
  } finally {
    await browser.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1});
