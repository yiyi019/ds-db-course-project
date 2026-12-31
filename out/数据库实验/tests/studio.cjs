// 入口为 test_studio.py，Python 提供同一训练全集上的排名。
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));

async function check(browser) {
  const page = await browser.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => { if (/^https?:/.test(r.url())) errors.push('外部请求 ' + r.url()); });
  await page.goto(pathToFileURL(path.join(__dirname, '../01_双击演示.html')).href);
  const list = () => page.locator('#cf b').allTextContents();
  const initial = await list();
  await page.click('#next');
  assert.equal(await page.innerText('#spotTitle'), initial[1]);
  await page.click('#explain');
  assert.equal(await page.innerText('#filmTitle'), initial[1]);
  assert.ok(await page.locator('.term').count());
  await page.keyboard.press('Escape');
  await page.getByLabel('夜航 评分').selectOption('2');
  assert.equal(await page.locator('#changes strong').filter({hasText:'新进'}).count(), 3);
  await page.click('#undo');
  assert.deepEqual(await list(), initial);
  assert.ok(await page.isDisabled('#undo'));
  await page.selectOption('#limit', '5');
  assert.equal((await list()).length, 5);
  await page.selectOption('#limit', '10');

  await page.click('#stats');
  for (const split of ['ua', 'ub']) for (const profile of ['fixed10', 'selected']) {
    await page.selectOption('#dataset', split);
    await page.selectOption('#profile', profile);
    for (let i=0; i<5; ++i) {
      await page.selectOption('#pair', String(i));
      const r = await page.evaluate(() =>
        window.movieLabPaired.groups[el('dataset').value+'_'+el('profile').value][+el('pair').value]);
      assert.equal(await page.locator('#paired .segment').count(), 5);
      assert.deepEqual(await page.locator('#paired .counts').first().locator('span').allTextContents(),
        [r.better, r.equal, r.worse].map(String));
    }
  }
  await page.click('#play');
  if (input.archive) {
    await page.setInputFiles('#file', input.archive);
    await page.waitForFunction(() => real && initial.length === 100000);
    await page.evaluate(cases => {
      for (const [method, weights, u, L, k, expected] of cases) {
        user = u;
        el('algorithm').value = method;
        el('limit').value = k;
        el('neighbors').value = L;
        const result = rank(statsCache, weights);
        const context = [method, weights, u, L, k].join('/');
        if (result.cf.length !== k) throw Error('长度 ' + context);
        result.cf.forEach((id, index) => {
          const [movie, score] = expected[index];
          if (id !== movie || Math.abs(score - result.scores[id]) > 1e-9)
            throw Error(context+' 第 '+(index+1)+' 名 '+id+' vs '+movie);
          const sum = explainTerms(id, result).reduce((acc,t) => acc + t.value, 0);
          if (Math.abs(result.scores[id] - Math.max(sum,0)) > 1e-9)
            throw Error('贡献之和不一致 '+context);
        });
      }
      user = 1;
      const h = rows.get(user);
      editRating(h,1,2);
      for (const method of ['ItemCF','ItemCF-IUF','IUF-Weighted']) {
        el('algorithm').value = method;
        const a = rank(), b = rank(buildStats());
        if (a.cf.some((m,i) => m !== b.cf[i] || Math.abs(a.scores[m] - b.scores[m]) > 1e-9))
          throw Error('跨阈值改分后缓存不一致 '+method);
      }
    }, input.cases);
  }
  await page.setViewportSize({width:390,height:820});
  await page.click('#dbLink');
  await page.waitForSelector('#audit');
  const batches = new Set();
  assert.equal(await page.inputValue('#engine'),'windows');
  for(const engine of ['windows','local']){
    await page.selectOption('#engine',engine);
    const win=engine==='windows';
    assert.match(await page.innerText('#snapshot'),win?/SQL Server/:/SQLite/);
    assert.equal(await page.locator('#constraints tr').count(),7);
    assert.equal((await page.locator('#constraints').textContent()).includes('23000'),win);
    for(const id of ['report','csv']){
      const url=await page.locator('#'+id).evaluate(e=>e.href);
      assert.match(url,win?/sqlserver_evidence_20261231/:/independent_20261229/);
      assert.ok(require('node:fs').existsSync(new URL(url)));
    }
    for (const split of ['ua','ub']) for (const profile of ['fixed10','selected']) {
      await page.selectOption('#split', split);
      await page.selectOption('#profile', profile);
      for (const index of ['0','1']) {
        await page.selectOption('#round', index);
        batches.add(await page.innerText('#auditNote strong'));
        const rows=page.locator('#batchRows tr');
        assert.equal(await rows.count(), 5);
        assert.equal(await rows.filter({hasText:'EASE'}).locator('td').nth(1).innerText(),'λ=300');
        const chosen=profile==='fixed10'?10:split==='ua'?150:300;
        for(const method of ['ItemCF-IUF','IUF-Weighted'])
          assert.equal(await rows.filter({hasText:method}).locator('td').nth(1).innerText(),'L='+chosen);
      }
    }
  }
  assert.equal(batches.size, 16);
  for (const [group,n] of [['ddl',9],['queries',8],['indexes',3],['scenarios',2]]) {
    await page.click('[data-group="'+group+'"]');
    assert.equal(await page.locator('#choices button').count(), n);
    await page.locator('#choices button').last().click();
    assert.ok((await page.innerText('#code')).length > 20);
  }
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await page.click('#winResults');
  await page.waitForSelector('#winDb');
  assert.match(await page.innerText('#sqlEngine'),/377,200/);
  assert.deepEqual(errors, []);
}
(async () => {
  const opts = process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:'chrome'};
  const browser = await chromium.launch({headless:true, ...opts});
  try { await check(browser); } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
