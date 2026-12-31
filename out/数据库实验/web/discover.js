'use strict';

const genres='未知 动作 冒险 动画 儿童 喜剧 犯罪 纪录 剧情 奇幻 黑色电影 恐怖 歌舞 悬疑 爱情 科幻 惊悚 战争 西部'.split(' ');
let catalog=[], indexPage=0;
const filmIds=new Map();
const cleanText=s=>String(s).normalize('NFKC').toLowerCase().replace(/[\s·.,，。:：'’!！?？()（）-]/gu,'');

function indexFilms(items){
  filmIds.clear();
  catalog=titles.map((name,m)=>{
    if(!filmIds.has(entity[m]))filmIds.set(entity[m],[]);
    filmIds.get(entity[m]).push(m);
    const parts=items?.[m];
    const names=real?(localTitles[entity[m]]||localTitles[m]||'').split('|'):[];
    const tags=parts?parts.slice(5).flatMap((v,i)=>v==='1'?[genres[i]]:[]):[];
    const year=name.match(/\((\d{4})\)$/)?.[1]||'';
    return {id:m,zh:names[0],year,tags,date:parts?.[2]||'',
      text:[name,...names,...tags].map(cleanText).join(' ')};
  });
  indexPage=0;
  el('catalogQuery').value='';
  el('catalogGenre').value='';
  el('catalogGenre').disabled=!real;
  el('catalogNote').textContent=real?'全库支持原片名、编号、年份和中文类型检索。'+
    catalog.filter(f=>f.zh).length+' 个编号收录了中文检索别名。':'当前是自制样例。导入本机 ml-100k.zip 后可浏览完整片库。';
}

function otherRatings(m){
  const history=rows.get(user);
  return filmIds.get(entity[m]).filter(id=>id!==m&&history.has(id))
    .map(id=>[id,history.get(id)]);
}

function matchesFilm(id,text){
  const q=cleanText(text);
  // 年份和纯数字片名只使用原始片名字段，避免别名“刺激1995”误命中年份。
  if(/^\d+$/.test(q))return titles[id].includes(q);
  return !!q&&catalog[id].text.includes(q);
}

function cover(m){
  const film=catalog[m],art=node('span','','cover');
  art.setAttribute('aria-hidden','true');
  const type=film.tags.find(t=>['科幻','战争','悬疑','爱情','恐怖','动画','西部'].includes(t))||film.tags[0];
  art.dataset.scene=['科幻','奇幻','动画'].includes(type)?'orbit':
    ['犯罪','黑色电影','悬疑','恐怖','惊悚'].includes(type)?'city':'ridge';
  art.style.setProperty('--tone',String((m*67+113)%360));
  art.append(node('i',''),node('span',film.year||String(m).padStart(2,'0')));
  return art;
}

function decorateFilm(box,m){
  const f=catalog[m];
  if(f.zh)box.prepend(node('span',f.zh,'nativeTitle'));
  if(f.tags.length)box.append(node('span',f.tags.slice(0,3).join(' · '),'genreLine'));
}

function describeFilm(m){
  const f=catalog[m],info=node('div','');
  if(f.zh)info.append(node('strong',f.zh,'nativeTitle'));
  info.append(node('span',f.tags.join(' · ')||'教学样例','genreLine'));
  if(f.date)info.append(node('span','上映记录 '+f.date,'genreLine'));
  el('movieMeta').replaceChildren(cover(m),info);
}

function renderCatalog(page=0){
  const query=el('catalogQuery').value.trim(),genre=el('catalogGenre').value;
  const numeric=/^#?\d+$/.test(query);
  const matches=catalog.slice(1).filter(f=>(!genre||f.tags.includes(genre))&&
    (!query||numeric&&f.id===Number(query.replace('#',''))||!query.startsWith('#')&&matchesFilm(f.id,query)));
  // 先按原编号检索，再按实体分页。明确输入 #编号时保留用户要找的记录。
  const byEntity=new Map(),history=rows.get(user);
  for(const film of matches){
    const key=entity[film.id], previous=byEntity.get(key);
    if(!previous||(!history.has(previous.id)&&history.has(film.id)))byEntity.set(key,film);
  }
  const hits=[...byEntity.values()];
  const size=12, pages=Math.max(1,Math.ceil(hits.length/size));
  indexPage=Math.min(Math.max(0,page),pages-1);
  el('catalogCount').textContent=hits.length+' 部 · '+(indexPage+1)+' / '+pages;
  el('catalogPrev').disabled=!indexPage;
  el('catalogNext').disabled=indexPage+1===pages;
  const list=el('catalogList');
  list.replaceChildren();
  for(const {id:m} of hits.slice(indexPage*size,(indexPage+1)*size)){
    const button=node('button','','filmCard'),copy=node('span','');
    button.dataset.id=m;
    copy.append(node('strong',titles[m]));
    decorateFilm(copy,m);
    const rating=history.get(m);
    const others=otherRatings(m);
    const status=rating?'我的评分 '+rating:others.length?'当前编号暂无评分':'未评分';
    const same=others.map(([id,r])=>' · 同片 #'+id+' 已评 '+r+' 分').join('');
    copy.append(node('span','#'+m+' · '+status+same,'catalogRating'));
    button.append(cover(m),copy);
    button.onclick=()=>{
      const hot=current.hot.includes(m), personal=current.cf.includes(m);
      explain(m,hot&&!personal,!hot&&!personal);
    };
    list.append(button);
  }
  if(!hits.length)list.append(node('p','没有匹配影片，可尝试原片名或更换类型。'));
  list.scrollTop=0;
}

function setupCatalog(){
  const select=el('catalogGenre');
  for(const g of genres)select.add(new Option(g,g));
  el('openCatalog').onclick=()=>{
    renderCatalog(indexPage);
    el('catalogDialog').showModal();
    el('catalogQuery').focus();
  };
  el('closeCatalog').onclick=()=>el('catalogDialog').close();
  el('catalogQuery').oninput=select.onchange=()=>renderCatalog();
  el('catalogQuery').onkeydown=e=>{
    if(e.key==='Escape'){e.preventDefault();el('catalogDialog').close()}
  };
  el('catalogPrev').onclick=()=>renderCatalog(indexPage-1);
  el('catalogNext').onclick=()=>renderCatalog(indexPage+1);
}

// 一次只屏蔽一条输入，保留训练系数、已有权重、已评集合与同片规则。
function checkInfluence(m,terms){
  const box=node('div','','influence');
  const sorted=terms.slice().sort((a,b)=>b.value-a.value||a.id-b.id);
  const pick=node('select','');
  pick.setAttribute('aria-label','屏蔽的历史评分');
  for(const [i,t] of sorted.entries()){
    pick.add(new Option((i===0?'最大正贡献 · ':'')+titles[t.id]+' · '+(t.value>0?'+':'')+t.value.toFixed(4),t.id));
  }
  const run=node('button','试算一次'),report=node('div','','impactResult');
  report.setAttribute('aria-live','polite');
  const controls=node('div','','impactControls');
  controls.append(pick,run);
  box.append(node('strong','如果不计这条评分？'),node('p','只屏蔽它对所有候选的贡献。保留当前模型、其他权重和已评过滤，不保存改动。'),controls,report);
  pick.onchange=()=>report.replaceChildren();
  run.onclick=()=>{
    const id=Number(pick.value), next=rank(statsCache,el('weights').value,null,id);
    const old=current.cf.indexOf(m),at=next.cf.indexOf(m);
    const same=next.cf.find(n=>entity[n]===entity[m]);
    const oldSet=new Set(current.cf.map(j=>entity[j]));
    const entered=next.cf.filter(j=>!oldSet.has(entity[j]));
    const position=at<0?'跌出前 '+current.limit:'第 '+(at+1)+' 名'+(at>=next.personal?'（热门补位）':'');
    const raw=current.scores[m]-terms.find(t=>t.id===id).value;
    report.replaceChildren(node('strong','第 '+(old+1)+' 名 → '+position),
      node('p','净得分 '+current.scores[m].toFixed(6)+' → '+raw.toFixed(6)+
        (raw<=1e-12?'，不再有正分。':'。')+(same&&same!==m?'同片编号 #'+same+' 仍在榜内。':'')),
      node('p',entered.length?'新进入榜单：'+entered.map(j=>titles[j]).join('、'):'没有新影片进入榜单。'));
    report.dataset.rank=String(at+1);
    report.dataset.score=String(raw);
  };
  return box;
}

function showEvidence(split){
  const e=window.movieEvidence;
  if(!e||!el('evidence'))return;
  const panel=el('evidence'),body=el('evidenceTable').tBodies[0];
  const pct=v=>(100*v).toFixed(2)+'%';
  const rows=[];
  for(const method of ['Popular','ItemCF','ItemCF-IUF','IUF-Weighted','EASE']){
    const key=split+'_'+method,impact=e.impact?.[key];
    const five=e.stable?.[key+'_5'],ten=e.stable?.[key+'_10'];
    if(![five,ten,...(method==='Popular'?[]:[impact])].every(r=>Array.isArray(r)&&r.length===2&&r.every(x=>Number.isFinite(x)&&x>=0&&x<=1))){
      panel.hidden=true;return;
    }
    rows.push([method,...(impact?impact.map(pct):['—','—']),...five.map(pct),...ten.map(pct)]);
  }
  body.replaceChildren();
  for(const [method,...values] of rows){
    const tr=body.insertRow();
    tr.append(node('th',method));
    values.forEach((v,i)=>{
      const td=tr.insertCell();
      td.textContent=v;
      td.dataset.label=el('evidenceTable').tHead.rows[0].cells[i+1].textContent;
    });
  }
  el('evidenceSource').textContent=split+' · '+e.source+' · 独立实验';
  panel.hidden=false;
}
