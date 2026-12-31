'use strict';

// 以下状态只在当前网页中生效。每个用户有独立的改分历史。
const edits = new Map(), likeCounts = new WeakMap();
let current, spot = 0;

function likeCount(h) {
  if (!likeCounts.has(h)) likeCounts.set(h, [...h.values()].filter(r => r >= 4).length);
  return likeCounts.get(h);
}

function remember(movie, rating) {
  if (!edits.has(user)) edits.set(user, []);
  edits.get(user).push({movie, rating});
}

function setupStudio() {
  el('undo').onclick = () => {
    const step = edits.get(user)?.pop();
    if (!step) return;
    editRating(rows.get(user), step.movie, step.rating);
    render('《' + titles[step.movie] + '》已撤销至 ' + step.rating + ' 分。');
  };
  el('next').onclick = () => showSpot(spot + 1);
  el('prev').onclick = () => showSpot(spot - 1);
  el('explain').onclick = () => explain(current.cf[spot], false);
  el('closeDetails').onclick = () => el('details').close();
}

function showSpot(index) {
  const {cf, personal, why, votes, method} = current;
  spot = cf.length ? (index + cf.length) % cf.length : 0;
  const m = cf[spot];
  el('spotTag').textContent = !m ? '评分片库' :
    (spot < personal ? method + '   /   个性化推荐' : '高分热度   /   热门补位');
  el('spotTitle').textContent = m ? titles[m] : '已评完全部影片';
  el('spotTitle').title = el('spotTitle').textContent;
  if (m && catalog[m]?.zh) el('spotTag').append('   /   '+catalog[m].zh);
  el('spotReason').textContent = !m ? '切换用户，查看另一份片单。' :
    spot < personal ? '主要来自你对《' + titles[why[m]] + '》的 ' + rows.get(user).get(why[m]) + ' 分评价' :
    '共有 ' + votes[m] + ' 人给出 4 分或 5 分';
  el('spotPage').textContent = cf.length ? (spot + 1) + ' / ' + cf.length : '';
  el('prev').disabled = el('next').disabled = cf.length < 2;
  el('explain').disabled = !m;
}

// 复用实际入选的前 L 个近邻，保留中心化产生的负项，不能只累加正贡献。
function explainTerms(m, result) {
  const terms = [];
  const {votes, neighbors, fans} = statsCache;
  for (const [id, weight] of result.pref.weights) {
    if (result.method === 'EASE') {
      const coefficient = statsCache.ease(id)[m];
      if (coefficient) terms.push({id, weight, coefficient, value: weight * coefficient});
      continue;
    }
    const key = result.method === 'ItemCF' ? id : -id;
    const edge = neighbors.get(key)?.slice(0, result.L).find(([j]) => j === m);
    if (!edge) continue;
    let co = 0;
    for (const h of fans[id]) if (fans[m].has(h)) co++;
    const similarity = edge[1];
    terms.push({id, weight, co, similarity, value: weight * similarity,
      denominator: Math.sqrt(votes[id] * votes[m])});
  }
  return terms;
}

function explain(m, popular, browsing=false) {
  if (!m) return;
  const {hot, cf, personal, scores, method, votes, L} = current;
  const index = (popular ? hot : cf).indexOf(m);
  describeFilm(m);
  const fallback = !popular && index >= personal;
  const info = el('contributions');
  info.replaceChildren();
  el('filmLabel').textContent = browsing ? '片库 · 编号 '+m : (popular ? '热门榜' : fallback ? '热门补位' : method) +
    ' · 第 ' + (index + 1) + ' 名 · 编号 ' + m;
  el('filmTitle').textContent = titles[m];
  const aliases = filmIds.get(entity[m]).filter(id=>id!==m);
  const ratings = [...rows.values()].map(h => h.get(m)).filter(Boolean);
  el('filmStats').textContent = ratings.length + ' 人评分 · ' + votes[m] + ' 人给出高分' +
    (ratings.length ? ' · 均分 ' + (ratings.reduce((x,y) => x + y, 0) / ratings.length).toFixed(2) : '') +
    (aliases.length ? ' · 同片编号 ' + aliases.join('、') + '，榜单只显示一次' : '');
  if (browsing) {
    const r=rows.get(user).get(m), others=otherRatings(m);
    info.append(node('h3',r?'我的评分 · '+r+' 分':others.length?'当前编号暂无评分':'当前用户尚未评分'));
    function locate(id){
      const open=node('button','定位到评分历史'+(others.length?' #'+id:''));
      open.onclick=()=>{
        el('details').close();el('catalogDialog').close();clearFilter();
        el('search').value=String(id);applyFilter();
        el('history').querySelector('select')?.focus();
      };
      info.append(open);
    }
    if(r)locate(m);
    for(const [id,rating] of others){
      info.append(node('p','同片编号 #'+id+' 已评分 '+rating+' 分。'));
      locate(id);
    }
  } else if (popular || fallback) {
    info.append(node('h3', votes[m] + ' 次高分'));
    info.append(node('p', (fallback ? '有正贡献的未评影片不足，按热度补齐剩余名额。' : '') +
      '按 4～5 分人数降序排列，同票取编号较小的电影。两份榜单均排除已评影片并按同片去重。'));
  } else {
    const terms = explainTerms(m, current);
    const iuf = method !== 'ItemCF';
    info.append(node('h3', '推荐得分 ' + scores[m].toFixed(6) + '  ·  ' + terms.length + ' 项贡献'));
    if (method === 'EASE') {
      info.append(node('p', '每项贡献 = 历史权重 × EASE 学习系数。用 4～5 分训练，正则项 λ = ' +
        easeLambda + '。不截断近邻，也不使用影片自身来预测它。'));
    } else info.append(node('p', '只有把本片排进前 ' + L + ' 个近邻的历史影片才参与计算。' +
      '每项贡献 = 历史权重 × 相似度。相似度 = ' + (iuf ? '加权共现量' : '共同高分人数') +
      ' ÷ 两片高分人数乘积的平方根。' +
      (iuf ? '每位共同高分用户贡献 1 / ln(1 + 该用户的高分片数)，降低活跃用户的影响。' : '')));
    info.append(checkInfluence(m,terms));
    const box = node('div', '', 'terms');
    for (const t of terms.sort((a,b) => Math.abs(b.value) - Math.abs(a.value))) {
      const item = node('div', '', 'term');
      item.append(node('strong', titles[t.id] + ' · ' + rows.get(user).get(t.id) + ' 分'));
      item.append(node('span', (t.value > 0 ? '+' : '') + t.value.toFixed(6), t.value > 0 ? 'green' : 'orange'));
      if (method === 'EASE') {
        item.append(node('small', '学习系数 ' + t.coefficient.toFixed(6) + ' · 权重 ' + t.weight.toFixed(4)));
      } else item.append(node('small', '共同高分 ' + t.co + ' 人 · 相似度 ' +
        (iuf ? (t.similarity * t.denominator).toFixed(4) : t.co) + ' ÷ √(' +
        votes[t.id] + ' × ' + votes[m] + ') = ' + t.similarity.toFixed(6) +
        ' · 权重 ' + t.weight.toFixed(4)));
      box.append(item);
    }
    info.append(box, node('small', '按未舍入数值求和。负贡献会抵消正贡献，得分不代表星级或概率。'));
  }
  el('details').showModal();
  el('details').scrollTop = 0;
}

function updateStudio(result, msg, previous) {
  current = result;
  showSpot(0);
  el('undo').disabled = !edits.get(user)?.length;
  for (const id of ['pop', 'cf']) {
    const popular = id === 'pop';
    const ids = popular ? result.hot : result.cf;
    Array.from(el(id).children).forEach((row, k) => {
      const open = node('button', '', 'inspect');
      open.setAttribute('aria-label', '查看《' + titles[ids[k]] + '》' + (popular ? '热度' : '推荐依据'));
      const info = row.querySelector('div');
      decorateFilm(info,ids[k]);
      if (!popular) row.insertBefore(cover(ids[k]),info);
      open.append(...row.children);
      open.append(node('span', '›', 'arrow'));
      open.onclick = () => explain(ids[k], popular);
      row.append(open);
    });
  }
  const changes = el('changes');
  changes.replaceChildren();
  el('diff').hidden = true;
  if (!msg) return;
  const before = new Map(previous.map((m, i) => [entity[m], i + 1]));
  const after = new Map(result.cf.map((m, i) => [entity[m], i + 1]));
  let added = 0, removed = 0;
  function add(m, label, style) {
    const line = node('div', '', 'change');
    line.append(node('span', titles[m]), node('strong', label, style));
    changes.append(line);
  }
  for (const m of result.cf) {
    const i = before.get(entity[m]), j = after.get(entity[m]);
    if (!i) { added++; add(m, '新进 · 第 ' + j + ' 名', 'green'); }
    else if (i !== j) add(m, i + ' → ' + j, i > j ? 'green' : 'orange');
  }
  for (const m of previous) if (!after.has(entity[m])) {
    removed++;
    add(m, '退出 · 原第 ' + before.get(entity[m]) + ' 名', 'orange');
  }
  el('note').textContent = msg + (changes.childElementCount ?
    '推荐榜新进 ' + added + ' 部，退出 ' + removed + ' 部。' : '推荐榜次序未变。');
  el('diff').hidden = !changes.childElementCount;
  el('diffTitle').textContent = '查看前后名次变化（' + changes.childElementCount + ' 部）';
}

function pairedStats(snapshot, key) {
  const data = window.movieLabPaired, panel = el('paired');
  panel.hidden = true;
  if (!snapshot.official || !data || data.batch !== snapshot.batch) return;
  const pairs = data.groups?.[key], models = snapshot.models[key];
  const validCounts = r => r && [r.users, r.better, r.equal, r.worse].every(v => Number.isInteger(v) && v >= 0)
    && r.better + r.equal + r.worse === r.users && (!r.users || Number.isFinite(r.delta));
  const recall = method => models.find(r => r.method === method)?.recall;
  if (!Array.isArray(pairs) || !pairs.length || !pairs.every(r =>
    validCounts(r) && r.users === models[0].users && Number.isFinite(r.lo) && Number.isFinite(r.hi)
    && r.lo <= r.hi && Math.abs(recall(r.method) - recall(r.base) - r.delta) < 1e-9
    && Array.isArray(r.segments) && r.segments.length === 4 && r.segments.every(validCounts)
    && r.segments.reduce((sum, s) => sum + s.users, 0) === r.users)) return;
  const pair = el('pair'), report = el('pairReport'), selected = pair.selectedIndex;
  const pp = n => (n > 0 ? '+' : '') + (n * 100).toFixed(2);
  pair.replaceChildren(...pairs.map((r,i) => new Option(r.method + ' 对比 ' + r.base, i)));
  pair.selectedIndex = selected >= 0 && selected < pairs.length ? selected : pairs.length - 1;
  function draw() {
    const r = pairs[pair.selectedIndex];
    report.replaceChildren(node('p', '人均召回率变化 ' + pp(r.delta) + ' 个百分点，95% 配对置信区间 [' +
      pp(r.lo) + ', ' + pp(r.hi) + '] 个百分点。', 'finding'));
    report.append(node('p', '按训练集历史评分数分组，颜色和人数依次表示命中更多、持平、命中更少。', 'legend'));
    for (const part of [r, ...r.segments]) {
      const row = node('div', '', 'segment');
      row.append(node('strong', part === r ? '全体 ' + part.users + ' 人' : part.label + ' 条'));
      const bar = node('div','','stack');
      const counts = node('div','','counts');
      ['better','equal','worse'].forEach((label,i) => {
        const piece = node('span','',label);
        piece.style.flexGrow = String(part[label]);
        bar.append(piece);
        const num = node('span', String(part[label]), label);
        num.title = ['更多','持平','更少'][i];
        counts.append(num);
      });
      row.append(bar, counts, node('strong', part.users ? pp(part.delta) : '—'));
      report.append(row);
    }
    report.append(node('p', '末列为平均召回率之差（百分点）。仅保留测试集有高分的用户。同一用户配对，有放回抽样 ' +
      data.samples.toLocaleString() + ' 次，种子 ' + data.seed + '。区间仅反映当前模型和划分下的用户抽样波动。', 'legend'));
  }
  pair.onchange = draw;
  draw();
  panel.hidden = false;
}

// file:// 下实验室与首页是两个独立文档，只在已加载的子窗口间传递操作和榜单。
let guestStats, labReady = false, pendingComparison = null;
function postLab(message) {
  if (labReady) el('labFrame').contentWindow.postMessage(message, '*');
}

function openView(view) {
  for (const [id,button] of [['main','play'],['results','stats'],['labPanel','labTab']]) {
    el(id).hidden = id!==view;
    el(button)?.classList.toggle('on',id===view);
    el(button)?.setAttribute('aria-pressed',String(id===view));
  }
  if (view==='labPanel') {
    const frame = el('labFrame');
    if (!frame.hasAttribute('src')) {
      frame.src = 'web/lab/index.html?embedded=1';
      setTimeout(() => {
        if (!labReady) el('labStatus').textContent = '未能载入实验室，请检查 web/lab 中的页面与离线数据。';
      }, 5000);
    } else syncLab();
  } else postLab({type:'pause'});
  window.scrollTo(0,0);
}

function syncLab() {
  if (!labReady) return;
  postLab({type:'context', full:real, ...pendingComparison, lambda:easeLambda});
  pendingComparison = null;
}

function tryModel(method) {
  el('algorithm').value = method;
  tab(false);
  el('algorithm').onchange();
  el('algorithm').focus({preventScroll:true});
}

// 实验室访客使用导入时的固定训练集。首页改分后仍与访客的其他模型口径一致。
function guestRanking(history) {
  if (!real || !Array.isArray(history) || history.length >= titles.length ||
      !history.every(pair => Array.isArray(pair) && pair.length===2 && pair.every(Number.isInteger) &&
        pair[0]>0 && pair[0]<titles.length && pair[1]>=1 && pair[1]<=5)) return;
  if (!guestStats) {
    const fans = Array.from({length:titles.length},()=>new Set());
    for (const [u,m,r] of initial) if (r>=4) fans[m].add(u);
    guestStats = {fans, votes:Int32Array.from(fans,group=>group.size)};
  }
  const ratings = new Map(history.map(([m,r])=>[entity[m],r]));
  const {cf,scores} = rank(guestStats,'adaptive',ratings);
  return cf.map(m => [m,scores[m]]);
}

function setupLab() {
  if (!el('labTab')) return; // 独立图表导出不依赖实验室文件。
  el('labTab').onclick = () => openView('labPanel');
  el('labCompare').onclick = () => {
    pendingComparison = {split:el('dataset').value, profile:el('profile').value};
    openView('labPanel');
  };
  window.addEventListener('message', event => {
    if (event.source!==el('labFrame').contentWindow || event.origin!==(location.protocol==='file:'?'null':location.origin)) return;
    const msg = event.data;
    if (msg?.type==='ready') {
      labReady = true;
      el('labStatus').hidden = true;
      syncLab();
    } else if (msg?.type==='resize' && Number.isInteger(msg.height)) {
      el('labFrame').style.height = Math.min(30000,Math.max(420,msg.height))+'px';
    } else if (msg?.type==='tryEase') {
      tryModel('EASE');
    } else if (msg?.type==='guest' && real && !el('labPanel').hidden) {
      const items = guestRanking(msg.history);
      if (items) postLab({type:'picks', items, request:msg.request});
    }
  });
}
