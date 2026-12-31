'use strict';

// 此脚本仅由 local_app.py 注入。双击 HTML 时不连接端口、不访问数据库。
(async function localSession(){
  const main=document.querySelector('main'), badge=el('storageState');
  const mode=el('storageMode');
  mode.hidden=false;
  el('main').querySelector('footer').hidden=true;
  el('chooseZip').hidden=true;
  el('storageHelp').hidden=true;
  el('file').disabled=true;
  el('reset').textContent='恢复当前用户评分';
  badge.textContent='正在连接本机数据库…';
  main.inert=true;
  let revision=0,busy=false;
  const remembered=()=>JSON.stringify([user,el('algorithm').value,el('weights').value,el('neighbors').value,el('limit').value]);
  function rememberView(){
    try{sessionStorage.setItem('movieView',remembered())}catch{}
  }
  function restoreView(){
    try{
      const [uid,...values]=JSON.parse(sessionStorage.getItem('movieView'));
      if(!rows.has(uid))return;
      user=uid;el('uid').value=user;
      ['algorithm','weights','neighbors','limit'].forEach((id,i)=>{
        if([...el(id).options].some(o=>o.value===values[i]))el(id).value=values[i];
      });
    }catch{}
  }
  async function state(){
    const res=await fetch('/api/state');
    if(!res.ok)throw Error('数据库读取失败');
    return res.json();
  }
  function sync(snapshot,notice){
    revision=snapshot.revision;
    // 从只读原包重放全体用户的有效变更，其他用户的评分也会改变模型。
    rows=new Map();
    for(const [u,m,r] of initial){
      if(!rows.has(u))rows.set(u,new Map());
      rows.get(u).set(m,r);
    }
    for(const [u,m,r] of snapshot.changes)rows.get(u).set(m,r);
    statsCache=buildStats();
    edits.clear();
    for(const u of snapshot.undo)edits.set(u,[true]);
    render(notice);
    badge.textContent='SQLite · 版本 '+revision+' · '+snapshot.changes.length+' 条改分生效';
    if(snapshot.items){
      const ok=current.cf.length===snapshot.items.length && current.personal===current.cf.length-snapshot.fallback &&
        snapshot.items.every(([m,s],i)=>current.cf[i]===m&&Math.abs(current.scores[m]-s)<1e-9);
      badge.textContent+=ok?' · 已保存，推荐与 Python 一致':' · 已保存，网页与数据库榜单不一致，请复核';
      badge.classList.toggle('orange',!ok);
    }
  }
  async function commit(action,movie,rating){
    if(busy)return;
    busy=true;main.inert=true;
    badge.textContent='正在提交并核对推荐…';
    const method=el('algorithm').value;
    const change={revision,user,method,action,movie,rating,weights:el('weights').value,
      param:method==='EASE'?easeLambda:+el('neighbors').value,k:+el('limit').value};
    try{
      const response=await fetch('/api/ratings',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(change)});
      const result=await response.json();
      if(!response.ok){
        sync(await state(),result.error);
        return;
      }
      const msg=action==='edit'?'《'+titles[movie]+'》已保存为 '+rating+' 分。':
        action==='undo'?'已撤销上次改分。':'已恢复当前用户的原始评分。';
      sync(result,msg);
      rememberView();
    }catch{
      render();
      badge.textContent='无法确认提交状态，请恢复连接后重新读取。';
    }finally{busy=false;main.inert=false}
  }
  try{
    const res=await fetch('/api/archive');
    if(!res.ok)throw Error('原包不可用');
    await importZip(await res.blob());
    restoreView();
    last=[];
    sync(await state());
    el('note').textContent='已读取本机评分。';
    window.commitRating=commit;
    el('undo').onclick=()=>commit('undo');
    el('reset').onclick=()=>{if(edits.has(user))commit('reset');else el('note').textContent='当前用户没有已保存的改分。'};
    el('refreshState').onclick=async()=>{
      main.inert=true;
      try{sync(await state(),'已重新读取数据库。')}catch{badge.textContent='数据库读取失败，请检查本机服务。'}
      finally{main.inert=false}
    };
    for(const id of ['algorithm','weights','neighbors','limit'])el(id).addEventListener('change',rememberView);
    document.querySelector('form').addEventListener('submit',rememberView);
    window.addEventListener('pagehide',rememberView);
    main.inert=false;
  }catch{
    main.inert=false;
    el('main').querySelectorAll('button,select,input').forEach(x=>x.disabled=true);
    badge.textContent='本机评分未加载，已暂停改分。请检查原包和演示库后刷新。';
    el('refreshState').disabled=false;
    el('refreshState').onclick=()=>location.reload();
  }
})();
