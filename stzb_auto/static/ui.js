"use strict";
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const token=document.querySelector("meta[name=session]").content;
let catalog,lists,state,page="field",stamp="",jobStamp="",draft,original="",custom,editEnemy=false,stopped=false,timer;
// 草稿只留在当前标签页。敌我分开，同名队伍打镜像时也可以独立调整。
const myEdits=new Map(),enemyEdits=new Map();
let editingSim=null,previewTeam=null,fieldReport=null,editingCandidate=null,editingPlayer="";
const enemyKey=()=>JSON.stringify([$("source").value,$("source").value==="custom"?"":$("opponent").value]);
const positions=["大营","中军","前锋"],stats=["attack","defense","strategy","speed"];
const statNames={attack:"攻击",defense:"防御",strategy:"谋略",speed:"速度"};
const lookup=(items,id)=>items.find(x=>String(x.id)===String(id));
const hero=id=>lookup(catalog.heroes,id);
const skill=s=>lookup(catalog.skills,s.id)?.name||s.name||catalog.mainNames[s.id]||s.id;
const affixUnit=unit=>({percent:"%",point:"点",round:"回合",count:"次"})[unit]||"";
const gradeLabel=a=>a.advance?"满级":a.quality?a.quality+"档":"未收录";
function affixLabel(a){
 const unit=affixUnit(a.unit||catalog.affixes[a.name]?.unit);
 const effect=a.value==null?"待核":a.value+unit;
 return a.name+effect+(a.code?"（"+gradeLabel(a)+" · "+a.mapping+"）":"");
}
const gear=g=>g?(lookup(catalog.treasures,g.treasureId)?.name||g.name||g.treasureId)+" Lv."+g.level+(g.affix?" · "+affixLabel(g.affix):""):"无宝物";
const option=(val,text,sel)=>'<option value="'+esc(val)+'"'+(String(val)===String(sel)?" selected":"")+'>'+esc(text)+'</option>';
// 在窄屏上用各列表头标出数值含义，宽屏仍显示原表格。
function labelColumns(container){
 for(const table of container.querySelectorAll("table")){
  const titles=[...table.querySelectorAll("thead th")].map(th=>th.textContent);
  for(const row of table.querySelectorAll("tbody tr")){
   [...row.cells].forEach((cell,i)=>{
    if(cell.colSpan===1)cell.dataset.title=titles[i];
   });
  }
 }
}
function notify(msg){
 clearTimeout(timer);$("toast").textContent=msg;$("toast").hidden=false;
 timer=setTimeout(()=>$("toast").hidden=true,6500);
}
async function api(action,body={}){
 const response=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Session":token},body:JSON.stringify(body)});
 const result=await response.json();
 if(!response.ok)throw Error(result.error);
 return result;
}
function act(id,fn){
 $(id).onclick=async e=>{try{await fn(e)}catch(err){notify(err.message)}};
}
function setTheme(mode){
 const dark=mode!=="light",label=dark?"浅色":"深色";
 document.documentElement.dataset.theme=dark?"dark":"light";
 $("theme").querySelector("span").textContent=label;
 $("theme").title="切换到"+label+"模式";
 $("theme").setAttribute("aria-label",$("theme").title);
}
const themeKey="stzb.theme";
try{setTheme(localStorage.getItem(themeKey))}catch{setTheme("dark")}
act("theme",()=>{
 setTheme(document.documentElement.dataset.theme==="dark"?"light":"dark");
 try{localStorage.setItem(themeKey,document.documentElement.dataset.theme)}catch{}
});
function traitText(s){
 if(s.traitSource==="本人配置未匹配")return "特性未指定";
 const value=s.traits?.join("、")||(s.traitSource==="武将预设"?"不带特性":"");
 return [value,s.traitSource].filter(Boolean).join(" · ")||"特性未指定";
}
const editableTraits=s=>["待选择","武将预设"].includes(s.traitSource);
let presetSlots=[],resumeMeasure=null;
function chooseTraits(slots,resume=null){
 presetSlots=slots.filter(editableTraits);
 if(!presetSlots.length)return;
 resumeMeasure=resume;
 $("presetError").textContent="";
 $("presetFields").innerHTML=presetSlots.map((s,i)=>{
  const pool=catalog.traits[s.secondaryTroop];
  const choices=[...pool,""].map(v=>{
   const checked=v?s.traits?.includes(v):s.traitSource==="武将预设"&&!s.traits?.length;
   return '<label><input type="checkbox" value="'+esc(v)+'" '+(checked?"checked":"")+'>'+esc(v||"不带特性")+'</label>';
  }).join("");
  return '<fieldset><legend>'+esc(hero(s.heroId)?.name)+' · '+esc(s.secondaryTroop)+'</legend><div class="bar">'+choices+'</div>'+
   (s.traitSource==="武将预设"?'<button type="button" class="link" data-clear="'+i+'">清除此将预设</button>':"")+'</fieldset>';
 }).join("");
 $("savePreset").textContent=resume?"保存并继续":"保存预设";
 $("presets").showModal();
}
act("closePresets",()=>$("presets").close());
$("presetFields").onchange=e=>{
 const c=e.target,group=c.closest("fieldset");
 if(c.checked){
  for(const other of group.querySelectorAll("input"))if(other!==c&&(!c.value||!other.value))other.checked=false;
 }
 if(group.querySelectorAll("input:checked").length>2){
  c.checked=false;$("presetError").textContent="每名武将最多选择两项特性";
 }else $("presetError").textContent="";
};
const changeFor=(slot,traits)=>({heroId:slot.heroId,secondaryTroop:slot.secondaryTroop,traits});
async function savePresets(changes,resume){
 $("savePreset").disabled=true;
 try{
  await api("trait-presets",{changes});
  $("presets").close();
  if(page==="sim")await preview();
  notify(changes[0].traits===null?"已清除此将预设":"已保存武将预设，其他玩家的同一武将会自动沿用");
  if(resume)await resume();
 }catch(err){
  if($("presets").open)$("presetError").textContent=err.message;
  else notify(err.message);
 }finally{$("savePreset").disabled=false}
}
$("presetFields").onclick=e=>{
 const index=e.target.dataset.clear;
 if(index!==undefined)savePresets([changeFor(presetSlots[index],null)],null);
};
$("presetForm").onsubmit=e=>{
 e.preventDefault();
 const changes=[];
 for(const [i,group] of [...$("presetFields").children].entries()){
  const selected=[...group.querySelectorAll("input:checked")];
  if(!selected.length){
   $("presetError").textContent="请为"+hero(presetSlots[i].heroId).name+"选择特性，或明确选择不带特性";
   group.querySelector("input").focus();return;
  }
  changes.push(changeFor(presetSlots[i],selected.map(c=>c.value).filter(Boolean)));
 }
 savePresets(changes,resumeMeasure);
};
act("preview",e=>{
 if(e.target.hasAttribute("data-presets"))chooseTraits(previewTeam.slots);
});
function readAdd(field){
 const inputs=stats.map(k=>field.querySelector('[data-k="'+k+'"]'));
 if(inputs.some(input=>+input.value!==0))return Object.fromEntries(inputs.map(input=>[input.dataset.k,+input.value]));
}
function pointPreview(h,level,redness,add,pointStat){
 const limit=Math.floor(Number(level??40)/10)*(h?.female?15:10)+10*Number(redness??0);
 const used=stats.reduce((n,k)=>n+Number(add?.[k]??0),0);
 const direction=statNames[pointStat||lists.pointStats[h?.id]];
 let note="";
 if(used>limit)note="超出 "+(used-limit)+" 点";
 else if(used<limit)note=direction?(pointStat?"指定加":used?"自动补":"自动加")+direction+" "+(limit-used)+" 点":"未确定加点方向";
 return {limit,used,note};
}
function trio(team){
 return '<div class="trio">'+team.slots.map((slot,i)=>{
 const h=hero(slot.heroId);
 const text=[(h?.mainSkillName||"主战法未知")+" Lv."+(slot.mainSkillLevel??10),
  ...(slot.skills||[]).map(s=>skill(s)+" Lv."+(s.level??10))].join(" / ");
 const {note}=pointPreview(h,slot.level,slot.redness,slot.add,slot.pointStat);
 const manual=stats.filter(k=>slot.add?.[k]).map(k=>statNames[k]+" +"+slot.add[k]).join(" ");
 const add=[manual,note].filter(Boolean).join(" · ")||"无可分配点数";
 return '<div class="hero"><em>'+positions[i]+'</em><b>'+esc(h?.name||slot.heroName||"?")+'</b> Lv.'+esc(slot.level)+' <span class="red">'+esc(slot.redness)+' 红</span><p>'+esc([slot.secondaryTroop||"基础兵种",traitText(slot)].join(" · "))+' · '+esc(gear(slot.treasure))+'</p><p>'+esc(text)+'</p><small>'+esc(add)+'</small></div>';
 }).join("")+'</div>';
}
async function review(){
 const index=Number($("snapshots").value)||0;
 try{
  const res=await api("review",{index});
  $("snapshots").hidden=!res.names.length;
  $("snapshots").innerHTML=res.names.map((name,i)=>option(i,name,index)).join("");
  $("audit").innerHTML=res.html;
  labelColumns($("audit"));
 }catch(err){$("audit").textContent=err.message}
}
$("snapshots").onchange=review;
function go(next){
 page=next;
 for(const item of ["field","sim","teams","library","review"])$(item).hidden=item!==page;
 if(page==="review")review();
 document.querySelectorAll("nav button").forEach(b=>{
  b.classList.toggle("active",b.dataset.page===page);
  if(b.dataset.page===page)b.setAttribute("aria-current","page");
  else b.removeAttribute("aria-current");
 });
 $("compute").hidden=!["field","sim"].includes(page);
 $("measure").textContent=page==="field"?"测算最新地块驻守":"开始模拟";
 $("rule").textContent=page==="field"?"批量测算最新地块的驻守，排除盟友与本人。双方按等级和红度满编，平局不计胜。":"胜率 = 胜场 ÷ 总场次，平局不计胜。面和心阋按等级计算，典藏战法支持 11～15 级，其余默认按 10 级计算。余点按指定方向分配，未指定时按武将缓存或推荐值补齐。";
 renderChoices();
 if(page==="sim")preview();
}
function renderChoices(){
 const prev=new Map([...$("choices").querySelectorAll("input")].map(b=>[b.value,b.checked]));
 $("choices").innerHTML=lists.teams.map((t,i)=>{
  const label='<label><input type="checkbox" value="'+esc(t.name)+'" '+(prev.get(t.name)===false?"":"checked")+'>'+esc(t.name)+'</label>';
  if(page!=="sim")return label;
  const modified=myEdits.has(t.name);
  return '<div class="choice">'+label+'<button class="link" data-adjust="'+i+'">'+(modified?"已调整":"调整")+'</button>'+
   (modified?'<button class="link" data-restore="'+i+'">还原</button>':"")+'</div>';
 }).join("")||'<button id="createTeam">新建我方队伍</button>';
 if($("createTeam"))act("createTeam",newTeam);
 $("adjusted").innerHTML=page==="sim"?lists.teams.filter(t=>myEdits.has(t.name)).map(t=>
   '<details open><summary>'+esc(t.name)+' · 临时配置 · 士气 '+esc(myEdits.get(t.name).morale)+'</summary>'+trio(myEdits.get(t.name))+'</details>').join(""):"";
 $("resetSim").hidden=!myEdits.size&&!enemyEdits.size;
}
function renderLists(){
 const count=lists.reports.filter(r=>r.player===lists.player).length;
 $("teamPlayer").textContent=lists.player?"我的角色 · "+lists.player:"设置我的角色";
 $("teamHint").textContent=!lists.player?"设置角色后可从本人战报新建队伍":count?
  "同三将随本人战报更新 · 有多套配置时只更新站位和战法一致的队伍":"暂无本人完整阵容，请核对角色名并同步战报";
 renderCandidates();
 if($("edit").open&&!editEnemy&&!editingSim){
  for(const level of $("fields").querySelectorAll('[data-k="level"]'))level.dispatchEvent(new Event("input",{bubbles:true}));
 }
 $("roster").innerHTML=lists.teams.map((team,i)=>'<div class="card"><div class="bar"><h2>'+esc(team.name)+'</h2><small>士气 '+esc(team.morale)+'</small><button class="right" data-edit="'+i+'">编辑队伍</button></div>'+trio(team)+(team.source?.note?'<p>'+esc(team.source.note)+'</p>':'')+'</div>').join("")||'<p>请新建队伍或从战报库复制。</p>';
 $("roster").querySelectorAll("button").forEach(b=>b.onclick=()=>editor(lists.teams[b.dataset.edit],false,true));
 renderChoices();
 library();opponents();
}
async function refresh(){
 const next=await api("lists");
 if(lists&&lists.player!==next.player){myEdits.clear();enemyEdits.clear()}
 lists=next;renderLists();
}
function library(){
 const q=$("search").value.trim().toLowerCase();
 $("libraryRows").innerHTML=lists.reports.map((r,i)=>{
 if(![r.player,r.lineup_key,r.battle_id].join(" ").toLowerCase().includes(q))return "";
 return '<tr><td>'+esc(r.player)+'</td><td>'+esc(r.lineup_key)+'</td><td>'+r.times+'</td><td>'+r.battle_id+' · '+(r.side==="attack"?"攻":"守")+'</td><td><button data-sim="'+i+'">作对手</button> <button data-copy="'+i+'">复制建队</button></td></tr>';
 }).join("")||'<tr><td colspan="5">暂无匹配的三将阵容</td></tr>';
}
function opponents(){
 const mode=$("source").value,prev=$("opponent").value;
 $("opponentBox").hidden=mode==="custom";$("custom").hidden=mode!=="custom";
 $("opponent").innerHTML=mode==="team"?lists.teams.map(t=>option(t.name,t.name,prev)).join(""):reports().map(r=>option(reportKey(r),r.player+" · "+r.lineup_key+" · "+r.battle_id,prev)).join("");
 if(page==="sim")preview();
}
const reportKey=r=>r.battle_id+"-"+r.side+(r.fieldOpponent?"-field":"");
const reports=()=>fieldReport?[fieldReport,...lists.reports]:lists.reports;
const report=()=>reports().find(r=>reportKey(r)===$("opponent").value);
const selected=()=>$("source").value==="custom"?custom:lists.teams.find(t=>t.name===$("opponent").value);
let revision=0;
async function preview(){
 const version=++revision,key=enemyKey(),modified=enemyEdits.get(key);
 previewTeam=null;$("enemyActions").hidden=true;$("preview").replaceChildren();
 $("resetSim").hidden=!myEdits.size&&!enemyEdits.size;
 try{
  const data=modified?{team:modified}:$("source").value==="archive"?(report()?await api("report",report()):{}):{team:selected()};
  if(version!==revision||key!==enemyKey())return;
  previewTeam=data.team;
  $("enemyActions").hidden=!previewTeam;
  $("resetEnemy").hidden=!modified;
  $("enemyChanged").textContent=previewTeam?(modified?"临时配置 · ":"")+"士气 "+(previewTeam.morale??120):"";
  const choices=data.team?.slots.filter(editableTraits)||[],missing=choices.filter(s=>s.traitSource==="待选择");
  const banner=choices.length?'<div class="bar traitNotice">'+
   (missing.length?'战报缺少 '+missing.map(s=>esc(hero(s.heroId)?.name)).join("、")+' 的兵种特性':'已应用武将预设，特性由你指定')+
   '<button class="right" data-presets>'+(missing.length?'选择兵种特性':'修改武将预设')+'</button></div>':"";
  $("preview").innerHTML=data.team?banner+trio(data.team)+'<div class="warn">'+esc((data.notes||[]).filter(n=>!n.startsWith("兵种特性 · ")).join("\n"))+'</div>':"<p>请先选择或配置对手。</p>";
 }catch(e){notify(e.message)}
}
act("choices",e=>{
 const {adjust,restore}=e.target.dataset;
 if(adjust!==undefined){
  const team=lists.teams[adjust];
  editor(myEdits.get(team.name)||team,false,false,{key:team.name});
 }
 if(restore!==undefined){myEdits.delete(lists.teams[restore].name);renderChoices()}
});
act("editEnemy",()=>{
 const key=enemyKey();
 const openEditor=()=>{if(previewTeam&&key===enemyKey())editor(previewTeam,true,false,{key})};
 if(previewTeam?.slots.some(s=>s.traitSource==="待选择"))chooseTraits(previewTeam.slots,openEditor);
 else openEditor();
});
act("resetEnemy",()=>{enemyEdits.delete(enemyKey());preview()});
act("resetSim",()=>{myEdits.clear();enemyEdits.clear();renderChoices();preview()});
const groupLabels={"驻守":"驻守","平局":"平局","待命":"停留","来袭":"在途","出发":"出发"};
const groupStyles={"驻守":"guard","平局":"incoming","待命":"idle","来袭":"incoming","出发":"outgoing"};
let filter="全部",lastTile;
const win=x=>(100*x.winRate).toFixed(1)+"%";
const outcomes=x=>[x.win,x.loss,x.draw].join(" / ");
const ratio=x=>x.exchange==null?(x.enemyDead?"我方零损":"—"):x.exchange.toFixed(2);
const friendly=r=>r.relation==="盟友"||r.relation==="本人";
function pick(title,x,fallback,progress=""){
 return '<span class="pick"><small>'+title+(progress?' · '+progress:'')+'</small>'+
  (x?'<b>'+esc(x.mine)+'</b><small>'+x.runs+' 场 · '+x.win+' 胜 / '+x.loss+' 负 / '+x.draw+' 平</small><small>胜率 '+win(x)+' · 战损比 '+ratio(x)+'</small>':'<span>'+fallback+'</span>')+'</span>';
}
function advice(r){
 if(friendly(r)||!r.battle)return '<span class="noPick">'+(friendly(r)?"友方不参与推荐":esc(r.basis||"未匹配到阵容"))+'</span>';
 const m=r.monte,reason=m?.error?.includes("缺战法")?"缺战法":"无法测算",progress=m?.total?m.done+'/'+m.total+' 队':'';
 return pick("历史推荐",r.record?.exact?.[0],r.record?"暂无匹配对局":"统计中…")+
  pick("蒙特卡洛 · 双方满编",m?.rows?.[0],r.needsTraits?'<span class="pending">展开选择兵种特性</span>':m?.total?"正在测算…":m?reason+" · 展开查看":'等待测算',progress);
}
function scores(r){
 if(friendly(r)||!r.battle)return "";
 const more=(title,rows)=>!rows?.length?"":'<div class="breakdown"><h4>'+title+'</h4><div class="scroll"><table>'+
  '<thead><tr><th>我方队伍</th><th>场数</th><th>胜 / 负 / 平</th><th>胜率</th><th>战损比</th></tr></thead><tbody>'+
  rows.map(x=>'<tr><td>'+esc(x.mine)+'</td><td>'+x.runs+'</td><td>'+outcomes(x)+'</td><td>'+win(x)+'</td><td>'+ratio(x)+'</td></tr>').join("")+'</tbody></table></div></div>';
 return '<div class="breakdowns">'+more("同阵容交手战绩",r.record?.exact)+
  more("模拟结果 · "+(r.group==="来袭"?"我方防守":"我方进攻")+" · 双方满编",r.monte?.rows)+'</div>'+
  (r.record?.missing?.length?'<p>暂无匹配对局　'+esc(r.record.missing.join("、"))+'</p>':"")+
  (r.monte?.error?'<p class="warn">'+esc(r.monte.error)+'</p>':"");
}
function updateTimers(){
 document.querySelectorAll("[data-deadline]").forEach(el=>{
  const seconds=Math.max(0,Math.ceil(+el.dataset.deadline-Date.now()/1000));
  const pad=n=>String(n).padStart(2,"0");
  el.textContent=seconds?pad(Math.floor(seconds/60))+":"+pad(seconds%60):"等待更新";
 });
}
setInterval(updateTimers,500);

function armyCard(r,t){
 const members=r.members||r.heroes.map(raw=>{
  const [name,gear,...skills]=raw.split(" ");
  return {name,gear,skills:skills.join(" ")};
 });
 const adjust=r.side?'<button data-trial="'+esc(r.battle)+'" data-side="'+esc(r.side)+'" data-group="'+esc(r.group)+'" data-owner="'+esc(r.owner)+'" data-lineup="'+esc(members.map(h=>h.name).join("/"))+'">调整后模拟</button>':"";
 const presets=members.some(editableTraits)?'<button data-preset-army="'+esc(r.armyId)+'" data-wid="'+esc(t.wid)+'">'+(r.needsTraits?"选择兵种特性":"修改武将预设")+'</button>':"";
 const action=r.battle&&!friendly(r)?presets+adjust+'<button class="primary" data-fight="'+esc(r.armyId)+'" data-battle="'+esc(r.battle)+'" data-group="'+esc(r.group)+'" data-tile="'+esc(t.id)+'" data-wid="'+esc(t.wid)+'">测算此队</button>':
  '<button data-find="'+esc(r.player)+'">查战报</button>';
 const time=r.group==="平局"?"再战 "+r.arrival:r.group==="驻守"?"驻守 "+r.reside:"到达 "+r.arrival;
 const red=i=>r.redSource[i]==="假设"?"红度未知":(r.red[i]??"?")+" 红"+(r.redSource[i]==="兵力"?"*":"");
 const team=members.length?members.map((h,i)=>'<span>'+esc(h.name)+' <em>'+esc(red(i))+'</em></span>').join(""):esc(r.units||"阵容未知");
 const hint=r.match==="兵种全对"?"同兵种推测":r.match?.endsWith("推测")||r.match?.startsWith("部队 ID")?r.match:"";
 const warning=r.speedWarning?'<em title="'+esc(r.speedWarning)+'">速度变化，阵容待核对</em>':"";
 const formation=!members.length?"":'<div class="formation">'+members.map((h,i)=>
  '<div><div class="member"><small>'+positions[i]+'</small><strong>'+esc(h.name)+(h.level?' Lv.'+esc(h.level):'')+'</strong><span>'+esc(red(i))+'</span></div>'+
  '<p>'+esc(h.skills?.replaceAll("/"," / ")||"战法未知")+'</p><small>'+esc(h.unit||"兵种未知")+' · '+esc(traitText(h))+'</small><br>'+
  '<small>战报宝物 · '+esc(h.gear==="—"?"无":h.gear||"未知")+' · 红度来源 '+esc(r.redSource[i])+'</small></div>').join("")+'</div>';
 const order=r.group==="驻守"?" "+esc(r.index):"";
 const badge=(r.historical?"上次 "+esc(r.seen)+" · ":"")+groupLabels[r.group]+order;
 const meta=[r.relation,r.union,"部队 "+r.armyId,r.units,r.speedText,r.basis,r.battle?"战报 "+r.battle+" · "+r.owner+" · 战报兵力 "+r.troops:"阵容未知",time,r.timeSource,r.source].filter(Boolean);
 return '<details class="squad '+groupStyles[r.group]+'" data-key="'+esc(t.wid+"-"+r.armyId)+'">'+
  '<summary><span class="who"><b>'+esc(r.player)+'</b><small>'+badge+
  (state.active&&r.deadline?' <b data-deadline="'+esc(r.deadline)+'"></b>':"")+'</small></span>'+
  '<span class="lineup">'+team+warning+(hint?' <small>'+esc(hint)+'</small>':"")+'</span>'+advice(r)+'<span class="expand" aria-hidden="true">⌄</span></summary>'+
  '<div class="more">'+(warning?'<p class="warn">'+esc(r.speedWarning)+'</p>':"")+formation+'<p>'+esc(meta.join(" · "))+'</p>'+scores(r)+'<div class="bar">'+action+'</div></div></details>';
}
function tileCard(t,first,rows){
 const visible=rows.filter(r=>filter==="全部"||(r.historical?"上次记录":groupLabels[r.group])===filter);
 const meta=[t.info.owner,t.info.union,t.info.duran?"耐久 "+t.info.duran.join(" / "):"",t.incompleteMap&&!t.rows.length?"名单待同步":visible.length+" 支"].filter(Boolean);
 let out='<section class="tile"><div class="bar tileHead"><h3>'+esc(t.info.name||"地块")+' ('+t.x+', '+t.y+')</h3><small>'+esc(meta.join(" · "))+
  '</small><small class="right">'+(first?(state.pending?"接收中":"最新"):"快照")+' · '+esc(t.updated)+'</small></div>';
 if(t.truncated)out+='<p class="warn">连续点击，信息可能不完整。</p>';
 if(t.observed!=null)out+='<p>当时记录为驻守 '+esc(t.observed)+' 支、在途 '+esc(t.incoming)+' 支。仅列已收到的明细。</p>';
 if(t.incompleteMap)out+='<p class="warn">本轮尚未收到该区域的完整部队名单。请在游戏中移开地图再移回。标有「上次」的部队仅供参考。</p>';
 if(!visible.length&&(!t.incompleteMap||t.rows.length))out+='<p>'+(t.rows.length?"没有符合筛选的部队":first&&state.pending?"正在接收部队信息…":"未观测到本格部队")+'</p>';
 return out+visible.map(r=>armyCard(r,t)).join("")+'</section>';
}
function showField(t){
 if(t&&catalog.history.length){
  const index=catalog.history.indexOf(t.time+" · ("+t.x+","+t.y+")");
  if(index>=0)$("history").value=String(index);
 }
 const tiles=state.tiles||(t?[t]:[]);
 $("title").textContent="战场总览";
 $("when").textContent=state.pending?"接收地块更新中…":t?"最近点击 "+t.time:"实时观测";
 $("subtitle").textContent=state.revision==null?"当前服务为旧版，请退出后重新启动网页。":t?"新地块置顶，旧地块保留观测快照。点击队伍查看战法与测算详情。":"";
 const all=tiles.flatMap(tile=>tile.rows), allies=all.filter(friendly);
 $("allyCount").textContent=t?"("+allies.length+")":"";
 const outgoing=r=>r.group==="出发";
 $("outgoingCount").textContent=t?"("+all.filter(outgoing).length+")":"";
 const showAllies=$("showAllies").checked, showOutgoing=$("showOutgoing").checked;
 const byTile=tiles.map(tile=>tile.rows.filter(r=>(showAllies||!friendly(r))&&(showOutgoing||!outgoing(r))));
 const rows=byTile.flat(),fresh=rows.filter(r=>!r.historical);
 const options=[["全部",rows],...Object.entries(groupLabels).map(([key,name])=>[name,fresh.filter(r=>r.group===key)])];
 if(rows.length>fresh.length)options.push(["上次记录",rows.filter(r=>r.historical)]);
 if(lastTile!==t?.id||!options.some(([name,list])=>name===filter&&list.length))filter="全部";
 lastTile=t?.id;
 $("status").textContent=t?tiles.length+" 格 · 已匹配 "+rows.filter(r=>r.battle).length+" 支":"";
 const filters=$("filters");
 const buttons=rows.length?options.map(([name,list])=>'<button data-group="'+name+'" aria-pressed="'+(name===filter)+'" '+(!list.length?"disabled":"")+'>'+name+' <b>'+list.length+'</b></button>').join(""):"";
 if(filters.dataset.markup!==buttons){
  const focused=filters.contains(document.activeElement)&&document.activeElement.dataset.group;
  filters.innerHTML=filters.dataset.markup=buttons;
  if(focused)filters.querySelector('[data-group="'+focused+'"]')?.focus({preventScroll:true});
 }
 const host=$("armies"),open=new Set([...host.querySelectorAll("details[open]")].map(el=>el.dataset.key));
 const focused=document.activeElement.closest(".squad")?.dataset.key;
 host.innerHTML=tiles.map((tile,i)=>tileCard(tile,i===0,byTile[i])).join("")||
  '<div class="empty"><h3>'+(state.active?"等待地块点击":"等待开始监听")+'</h3><p>在游戏中点击地块查看部队。打开个人或同盟战报即可同步阵容。</p></div>';
 host.querySelectorAll("details").forEach(el=>{
  el.open=open.has(el.dataset.key);
  if(el.dataset.key===focused)el.querySelector("summary").focus({preventScroll:true});
 });
 updateTimers();
}
for(const id of ["showAllies","showOutgoing"]){
 $(id).checked=false;
 $(id).onchange=()=>{if(state)showField(state.tile)};
}
act("filters",e=>{
 const b=e.target.closest("button");
 if(!b)return;
 filter=b.dataset.group;
 showField(state.tile);
});
act("rulesToggle",()=>{
 $("rules").hidden=!$("rules").hidden;
 $("rulesToggle").setAttribute("aria-expanded",String(!$("rules").hidden));
});
function showJob(j){
 if(!j.at)return;
 const extra=j.field?"<th>平均净损 · 我 / 敌</th><th>交换比</th>":"";
 const losses=r=>j.field?"<td>"+Math.round(r.ownDead)+" / "+Math.round(r.enemyDead)+"</td><td><b>"+(r.exchange==null?"—":r.exchange.toFixed(2))+"</b></td>":"";
 const label=esc(j.label)+" · 每组 "+j.runs+" 场";
 $("result").innerHTML='<div class="card"><h2>'+label+'</h2><p>'+"胜率 = 胜场 ÷ 总场次，平局不计胜。"+(j.field?"交换比按双方扣除伤兵后的净损合计计算。":"")+'战报词条按档表推定，存疑档位请以游戏内效果为准。双方已配置的兵种特性均参与模拟。战报特性来源可展开下方校验提示查看。</p>'+(j.error?'<div class="warn">'+esc(j.error)+'</div>':!j.result?'<p>正在模拟'+(j.total?' · 已完成 '+j.done+' / '+j.total+' 组':'')+'，可继续点击地图…</p>':j.result.map(t=>'<h3>'+esc(t.label)+'</h3><div class="scroll"><table><thead><tr><th>我方</th><th>胜率</th><th>胜 / 负 / 平</th>'+extra+'<th>兵力优势</th><th>回合</th></tr></thead><tbody>'+t.rows.map(r=>'<tr><td>'+esc(r.mine)+'</td>'+(r.error?'<td colspan="'+(j.field?7:5)+'" class="warn">'+esc(r.error)+'</td>':'<td><b>'+win(r)+'</b> ±'+(100*r.halfWidth).toFixed(1)+'%</td><td>'+outcomes(r)+'</td>'+losses(r)+'<td>'+r.troopAdvantage.toFixed(2)+'</td><td>'+r.avgRounds.toFixed(2)+'</td>')+'</tr>').join("")+'</tbody></table></div><details><summary>查看兵力、加点和校验提示</summary><pre>'+esc([...t.notes,...t.details].join("\n"))+'</pre></details>').join(""))+'</div>';
}
$("autoForm").onsubmit=async e=>{
 e.preventDefault();
 $("applyRuns").disabled=true;
 try{
  const {runs}=await api("auto-runs",{runs:$("autoRuns").valueAsNumber});
  $("autoRuns").value=runs;
  notify("自动推荐已设为每组 "+runs+" 场");
 }catch(err){notify(err.message)}finally{$("applyRuns").disabled=false}
};
let updateInfo,updateBusy=false,updateSeen="",updateAcknowledged=false,initialized=false,updateError="";
const updateMB=n=>(n/1048576).toFixed(1)+" MB";
function showUpdate(u){
 if(!u||updateBusy)return;
 updateInfo=u;
 const dialog=$("updateDialog"),down=u.phase==="downloading",ready=u.phase==="ready",
       waiting=down||u.phase==="checking"||u.phase==="installing";
 $("updates").hidden=false;
 $("updates").textContent=down?Math.floor(100*u.received/u.size)+"%":ready?"重启更新":u.tag?"有新版":"更新";
 $("updates").classList.toggle("hasUpdate",!!u.tag);
 if(initialized&&u.tag&&u.tag!==updateSeen&&!document.querySelector("dialog[open]")){
  updateSeen=u.tag;dialog.showModal();
 }
 if(!dialog.open)return;
 if(u.tag)updateSeen=u.tag;
 $("updateTitle").textContent=ready?"更新已就绪":u.tag?"发现新版本":"软件更新";
 $("updateVersion").textContent="当前 "+u.current+(u.tag?"  →  "+u.tag+"  ·  "+updateMB(u.size):u.skip?"  ·  已跳过 "+u.skip:"");
 $("updateNotes").hidden=!u.notes;
 if($("updateNotes").textContent!==u.notes)$("updateNotes").textContent=u.notes;
 $("updateProgress").hidden=!down;
 if(down)$("updateProgress").value=u.received/u.size;
 $("updateStatus").textContent=updateError||u.message||({
  current:"已是最新版本。",checking:"正在检查更新…",installing:"正在关闭客户端，请稍候…",
  downloading:"正在下载 "+updateMB(u.received)+" / "+updateMB(u.size)+"，关闭此弹窗后将继续下载。",
  ready:"文件校验通过。请先保存未完成的编辑，再重启助手。"
 })[u.phase]||"";
 $("checkUpdate").disabled=waiting;
 $("autoCheck").checked=u.autoCheck;
 $("autoDownload").checked=u.autoDownload;
 $("autoDownload").disabled=!u.autoCheck;
 $("skipUpdate").hidden=!u.tag||waiting;
 $("laterUpdate").textContent=down?"后台下载":u.tag?"稍后提醒":"关闭";
 $("applyUpdate").hidden=!u.tag||waiting;
 $("applyUpdate").textContent=ready?"重启并更新":u.phase==="error"?"重新下载":"下载更新";
}
async function updateAction(op){
 if(updateBusy)return;
 updateBusy=true;updateError="";
 try{
  const u=await api("update",{op,tag:updateInfo.tag,autoCheck:$("autoCheck").checked,autoDownload:$("autoDownload").checked});
  updateBusy=false;
  showUpdate(u);
  if(op==="skip")$("updateDialog").close();
  if(op==="install")stopped=true;
 }catch(e){
  updateBusy=false;updateError=e.message;showUpdate(updateInfo);
 }
}
$("updates").onclick=()=>{$("updateDialog").showModal();showUpdate(updateInfo)};
$("checkUpdate").onclick=()=>updateAction("check");
$("autoCheck").onchange=$("autoDownload").onchange=()=>updateAction("settings");
$("skipUpdate").onclick=()=>updateAction("skip");
$("laterUpdate").onclick=()=>$("updateDialog").close();
$("applyUpdate").onclick=()=>{
 if(updateInfo.phase!=="ready")return updateAction("download");
 if(confirm("重启并安装 "+updateInfo.tag+"？监听和测算会停止，请先保存编辑。"))updateAction("install");
};
async function poll(){
 if(stopped)return;
 try{
  const prev=state;state=await api("status",{revision:prev?.revision});
  if(state.tiles===null)state.tiles=prev?.tiles;
  if(!prev||prev.autoRuns!==state.autoRuns)$("autoRuns").value=state.autoRuns;
  const s=state.stats,t=state.tile,active=state.active;
  $("player").textContent=state.player?"我的角色 · "+state.player:"设置我的角色";
  const adapter=state.adapter?state.adapter+" · ":"";
  $("lamp").textContent=catalog.history.length?"离线重放":active?adapter+(state.frames?"已接收 "+state.frames+" 帧":"等待游戏数据"):"监听已关";
  $("lamp").classList.toggle("on",active);
  const problems=[state.error,state.levelErrors?.length?"以下队伍未能同步，请检查文件："+state.levelErrors.join("、"):""].filter(Boolean);
  $("error").hidden=!problems.length;$("error").textContent=problems.join("\n");
  $("start").classList.toggle("primary",!active);
  $("start").textContent=active?"停止监听":"开始监听";
  const key=JSON.stringify([state.revision??t,active,state.pending]);
  if(stamp!==key){showField(t);stamp=key}
  const next=JSON.stringify(state.job);
  if(next!==jobStamp){showJob(state.job);labelColumns($("result"));jobStamp=next}
  $("measure").disabled=!!(state.job.at&&!state.job.result&&!state.job.error);
  $("summary").textContent=$("counts").textContent=s.reports+" 份战报  ·  "+s.players+" 名玩家  ·  "+s.teams+" 支历史队伍";
  if(lists.player!==state.player||lists.teamRevision!==state.teamRevision||prev&&prev.stats.reports!==s.reports)await refresh();
  else if(prev&&prev.traitRevision!==state.traitRevision&&page==="sim")preview();
  if(initialized)promptCandidates();
  if(state.update){
   showUpdate(state.update);
   if(!updateAcknowledged){await api("update-ready");updateAcknowledged=true}
  }
 }catch(err){$("error").hidden=false;$("error").textContent="无法刷新，请检查本地服务。"+err.message}
 if(!stopped)setTimeout(poll,state?.active&&page==="field"?200:1100);
}

function enableSearch(select,items,label){
 const input=document.createElement("input"), results=document.createElement("div");
 input.type="search";
 input.placeholder="汉字、全拼或首字母";
 input.setAttribute("aria-label","搜索"+label);
 results.className="searchResults";
 const options=items.map(item=>({
  value:String(item.id),text:select.querySelector('option[value="'+CSS.escape(String(item.id))+'"]')?.textContent||item.name,
  key:catalog.search[item.name]+" "+String(item.id).replaceAll("_","")
 }));
 function choose(value){
  select.value=value;
  select.dispatchEvent(new Event("input",{bubbles:true}));
  select.dispatchEvent(new Event("change",{bubbles:true}));
  input.value="";
  results.replaceChildren();
  select.focus();
 }
 input.oninput=()=>{
  const q=input.value.toLowerCase().replaceAll("ü","v").replace(/\s/g,"");
  results.replaceChildren();
  if(!q)return;
  for(const opt of options.filter(o=>o.key.includes(q))){
   const button=document.createElement("button");
   button.type="button";
   button.textContent=opt.text;
   button.onclick=()=>choose(opt.value);
   results.append(button);
  }
  if(!results.children.length)results.textContent="无匹配结果";
 };
 input.onkeydown=e=>{
  if(e.isComposing)return;
  if(e.key==="Enter"){
   e.preventDefault();
   results.firstElementChild?.click();
  }
 };
 const wrapper=document.createElement("div");
 select.parentElement.before(wrapper);
 wrapper.append(input,results,select.parentElement);
}
let candidateMode="pending";
const prompted=new Set();
const candidates=mode=>lists.candidates.filter(r=>r.status===mode);
function promptCandidates(){
 if(document.querySelector("dialog[open]"))return;
 if(candidates("pending").some(r=>!prompted.has(JSON.stringify(r.token))))showCandidates("pending");
}
function showCandidates(mode){
 candidateMode=mode;
 $("candidateError").textContent="";
 renderCandidateRows();
 if(!$("candidateDialog").open)$("candidateDialog").showModal();
 $("candidateDialog").scrollTop=0;
}
function renderCandidates(){
 const count=candidates("pending").length,ignored=candidates("ignored").length;
 $("pendingCount").hidden=$("pendingTeams").hidden=!count;
 $("pendingCount").textContent=count;
 $("pendingTeams").textContent="待确认 · "+count;
 $("ignoredTeams").hidden=!ignored;
 $("ignoredTeams").textContent="已忽略 · "+ignored;
 if($("candidateDialog").open){
  if(!candidates(candidateMode).length)$("candidateDialog").close();
  else renderCandidateRows();
 }
}
function renderCandidateRows(){
 const ignored=candidateMode==="ignored",rows=candidates(candidateMode),box=$("candidateRows");
 const checked=new Set([...box.querySelectorAll("input:checked")].map(el=>el.value));
 $("candidateTitle").textContent=lists.player+(ignored?" · 已忽略":" · 发现新队伍")+"（"+rows.length+"）";
 $("closeCandidates").textContent=ignored?"关闭":"稍后处理";
 $("candidateHint").textContent=ignored?"同三将换站位或兵种也不会提示。恢复后可重新确认建队。":
  "确认后保存到「我的队伍」，后续随本人战报更新。选「不建队」会在下次有新战报时再问，勾选「忽略此队」后不再提示。";
 box.replaceChildren();
 for(const r of rows){
  const article=document.createElement("article"),key=JSON.stringify(r.token),source=r.team.source;
  const date=r.lastAt?new Date(r.lastAt*1000).toLocaleDateString("zh-CN",{timeZone:"Asia/Shanghai"})+" · ":"";
  article.innerHTML='<div class="bar"><h3>'+esc(r.team.name)+'</h3><small class="right">'+date+
   (source.side==="attack"?"攻方":"守方")+' · 战报 '+esc(source.battle)+' · 共 '+r.times+' 次</small></div>'+trio(r.team);
  if(ignored){
   article.innerHTML+='<div class="bar"><button class="right" data-choice="restore">恢复提示</button></div>';
  }else{
   prompted.add(key);
   const notes=r.notes.filter(n=>!n.startsWith("兵种特性 · "));
   if(notes.length)article.innerHTML+='<details><summary>查看战报提示（'+notes.length+'）</summary>'+esc(notes.join("\n"))+'</details>';
   article.innerHTML+='<div class="bar"><label><input type="checkbox">忽略此队</label><button data-choice="skip">不建队</button>'+
    '<div class="right"><button data-choice="edit">编辑后建队</button><button class="primary" data-choice="confirm">确认建队</button></div></div>';
   const check=article.querySelector("input");
   check.value=JSON.stringify(r.token.slice(0,2));check.checked=checked.has(check.value);
   check.onchange=()=>{
    article.querySelector('[data-choice="skip"]').textContent=check.checked?"不建队并忽略":"不建队";
    for(const b of article.querySelectorAll(".right button"))b.disabled=check.checked;
   };
   check.onchange();
  }
  article.onclick=async e=>{
   let choice=e.target.dataset.choice;
   if(!choice)return;
   if(choice==="edit"){
    $("candidateDialog").close();
    editor(r.team,false,false,null,r.token);
    editNote([source.note,...r.notes].join("\n"));
    return;
   }
   if(choice==="skip"&&article.querySelector("input").checked)choice="ignore";
   article.inert=true;
   $("candidateError").textContent="";
   try{
    const result=await api("lineup-decision",{token:r.token,choice});
    if(choice==="restore")prompted.delete(key);
    await refresh();
    if(choice==="restore")showCandidates("pending");
    if(result.name)notify([result.name+" 已建队",...result.warnings].join("\n"));
   }catch(err){
    article.inert=false;
    $("candidateError").textContent=err.message;
    $("candidateDialog").scrollTop=0;
   }
  };
  box.append(article);
 }
}
act("pendingTeams",()=>showCandidates("pending"));
act("ignoredTeams",()=>showCandidates("ignored"));
act("closeCandidates",()=>$("candidateDialog").close());
async function newTeam(){
 if(!lists.player)return editor();
 const {player,lineups}=await api("my-lineups");
 if(!lineups.length)return editor();
 $("lineupHint").textContent=player+" · 每组取最近一份战报，等级按武将同步。选择后可编辑，保存时才会新建。";
 $("lineupRows").replaceChildren();
 for(const {team,times,lastAt,saved,notes} of lineups){
  const row=document.createElement("button"), source=team.source;
  const date=lastAt?new Date(lastAt*1000).toLocaleDateString("zh-CN",{timeZone:"Asia/Shanghai"})+" · ":"";
  const names=team.slots.map(s=>esc(hero(s.heroId).name)+" <small>Lv."+esc(s.level)+"</small>").join("　");
  row.innerHTML='<b>'+names+'</b><span>'+team.slots.map(s=>esc(s.secondaryTroop||"基础兵种")).join(" / ")+'</span>'+
   '<small>'+date+(source.side==="attack"?"攻方":"守方")+' · 战报 '+esc(source.battle)+' · 共 '+times+' 次</small>'+
   (saved.length?'<small class="saved">同三将已保存为 '+esc(saved.join("、"))+'</small>':"");
  row.onclick=()=>{
   $("lineups").close();
   editor(team);
   editNote([source.note,...notes].join("\n"));
  };
  $("lineupRows").append(row);
 }
 $("lineups").showModal();
 $("lineups").scrollTop=0;
}
act("blankTeam",()=>{$("lineups").close();editor()});
act("cancelLineups",()=>$("lineups").close());
function editNote(text,error=false){
 $("editNote").classList.toggle("warn",error);
 $("editNote").textContent=text;
}
function editor(team,enemy=false,editing=false,temporary=null,candidate=null){
 editEnemy=enemy;
 editingSim=temporary;
 editingCandidate=candidate;
 editingPlayer=lists.player;
 original=editing?team.name:"";
 draft=structuredClone(team||{name:enemy?"自定义对手":"",morale:120,slots:positions.map(()=>({level:40,redness:0,skills:[],mainSkillLevel:10}))});
 $("teamName").value=draft.name||"";
 $("morale").value=draft.morale??120;
 $("editTitle").textContent=enemy?"自定义对手":editing?"编辑队伍":"新建队伍";
 $("save").textContent=enemy?"使用此对手":candidate?"确认建队":"保存队伍";
 $("teamName").readOnly=!!temporary;
 $("upload").parentElement.hidden=!!temporary||!!candidate;
 $("editorHint").textContent="先保留手填点数，余点按所选方向加满。选「自动」沿用武将默认规则。"+(temporary?"仅用于本页模拟，不写入队伍或战报。":enemy?"":"改名保存为新队伍。");
 if(temporary){
  $("editTitle").textContent=enemy?"临时调整对手":"临时调整我方";
  $("save").textContent="应用到模拟";
 }
 editNote(draft.source?.note||"");
 $("upload").value="";
 const num=(key,title,val,min=0,max=999)=>'<label>'+title+'<input data-k="'+key+'" type="number" min="'+min+'" max="'+max+'" value="'+esc(val)+'"></label>';
 const sel=(key,title,arr,value,placeholder)=>'<label>'+title+'<select data-k="'+key+'">'+option("",placeholder,value)+(value&&!arr.some(x=>String(x[0])===String(value))?option(value,"缺少 "+value,value):"")+arr.map(([id,txt])=>option(id,txt,value)).join("")+'</select></label>';
 $("fields").innerHTML=positions.map((pos,i)=>{
  const s=draft.slots[i],g=s.treasure||{};
  const pair=(a,b)=>'<div class="pair">'+a+b+'</div>';
  const skills=[0,1].map(k=>{
   const x=s.skills?.[k]||{};
   return pair(sel("s"+k,"学习战法 "+(k+1),catalog.skills.map(y=>[y.id,y.name]),x.id||x.name,"不携带"),num("l"+k,"等级",x.level??10,1,10))
  }).join("");
  return '<fieldset><legend>'+pos+'</legend>'+
   pair(sel("hero","武将",catalog.heroes.map(h=>[h.id,h.name+" · "+h.faction+" · "+h.mainSkillName]),s.heroId||s.heroName,"请选择武将"),num("level","等级",s.level,1,50))+
   pair(sel("troop","兵种",catalog.troops.map(a=>[a,a]),s.secondaryTroop,"基础兵种"),num("red","红度",s.redness,0,5))+
   '<div class="traits" data-k="traits"></div>'+
   pair('<label>自带战法<input readonly data-k="mainName"></label>',num("main","等级",s.mainSkillLevel??10,1,10))+skills+
   '<small data-k="skillNote"></small>'+
   pair(sel("gear","宝物",catalog.treasures.map(y=>[y.id,y.name+" · "+y.quality+(y.supported?"":"（仅查阅）")]),g.treasureId,"无宝物"),num("gearLevel","等级",g.level??10,0,10))+
   sel("affix","锻造词条",[],null,"无词条")+
   pair(sel("grade","品质档与编码",[],null,"手填实效"),'<div data-k="effect"></div>')+
   '<p data-k="gearNote"></p>'+
   '<div class="pointDirection">'+sel("pointStat","余点去向",Object.entries(statNames),s.pointStat,"自动")+'</div>'+
   '<small data-k="budget"></small><div class="points">'+stats.map(key=>num(key,statNames[key],s.add?.[key]??"")).join("")+'</div></fieldset>';
 }).join("");
 [...$("fields").children].forEach((f,i)=>{
  const el=k=>f.querySelector('[data-k="'+k+'"]');
  enableSearch(el("hero"),catalog.heroes,"武将");
  for(const k of [0,1])enableSearch(el("s"+k),catalog.skills,"战法 "+(k+1));
  const direction=el("pointStat");
  // 换将时不沿用上一名武将的余点去向，切回时恢复本次编辑的选择。
  const directions=new Map([[el("hero").value,direction.value]]);
  direction.oninput=()=>directions.set(el("hero").value,direction.value);
  el("hero").oninput=()=>{direction.value=directions.get(el("hero").value)||""};
  function budget(){
   for(const k of [0,1])el("l"+k).max=lookup(catalog.skills,el("s"+k).value)?.maxLevel??10;
   const h=hero(el("hero").value);
   const latest=!enemy&&!temporary&&!lists.variantTeams.includes(original)&&lists.levels[h?.id];
   const level=el("level");
   level.readOnly=!!latest;
   level.title=latest?"等级随本人最新战报同步，可在模拟页临时调整":"";
   if(latest)level.value=latest;
   el("mainName").value=h?.mainSkillName||"";
   const selected=[0,1].some(k=>el("s"+k).value==="mianhe_xinxi");
   el("skillNote").textContent=selected?"面和心阋 · A 级指挥 · 距离 5。三将阵营不完全相同时，前 3 回合自身和两名敌将禁疗，敌军全体攻击、防御、谋略降低 12.5% 至 25%。":"";
   const name=el("affix").value,d=catalog.affixes[name];
   const item=lookup(catalog.treasures,el("gear").value);
   const row=catalog.affixGrades[el("grade").value];
   const source=draft.slots[i].treasure;
   const originalCode=source?.treasureId===item?.id&&source?.code;
   const notes=[];
   if(item){
    if(!item.supported||d&&!d.supported)notes.push("仅供查阅，当前引擎无法模拟。");
    if(originalCode)notes.push("原编码 "+originalCode+"。");
    if(d){
     const count=el("value").value||d.min+"～"+d.max;
     notes.push(name==="惑言"?"正式回合开始后，自带战法成功施加的前 "+count+" 个控制效果（混乱、暴走、怯战、犹豫）各延长 1 回合。":d.desc.replaceAll("#","")+"。");
     notes.push(row?.value!=null?row.mapping+"，修改实效后将转为手填。":
       (row?"该档实效待核，":"")+"请手填游戏实效（"+d.min+"~"+d.max+affixUnit(d.unit)+"）。");
    }else notes.push(item.skillDesc||item.policyDesc);
   }
   el("gearNote").textContent=notes.join(" ");
   const add=readAdd(f);
   const fallback=statNames[lists.pointStats[h?.id]];
   direction.options[0].textContent=fallback?"自动（"+fallback+"）":"自动";
   const {limit,used,note}=pointPreview(h,level.value,el("red").value,add,direction.value);
   el("budget").textContent=[add?"手填 "+used+" / "+limit:"自由加点",note||(!limit?"0 点":"")].filter(Boolean).join(" · ");
   el("budget").classList.toggle("warn",used>limit);
  }
  function grades(code,value=""){
   const g=lookup(catalog.treasures,el("gear").value),name=el("affix").value;
   const d=catalog.affixes[name],unit=affixUnit(d?.unit);
   el("effect").innerHTML=name==="惑言"
    ?sel("value","延长次数",Array.from({length:d.max-d.min+1},(_,i)=>[d.min+i,(d.min+i)+"次"]),value,"请选择")
    :num("value","实际效果",value);
   el("value").oninput=()=>{el("grade").value=""};
   const rows=g&&name?Object.values(catalog.affixGrades).filter(a=>a.group===g.affixGroup&&a.name===name):[];
   rows.sort((a,b)=>a.quality-b.quality||a.advance-b.advance||a.code-b.code);
   el("grade").innerHTML=option("","手填实效")+rows.map(a=>option(a.code,
    gradeLabel(a)+" · "+(a.value==null?"待核":a.value+unit+(a.mapping==="档表存疑"?" 存疑":""))+" · "+a.code,code)).join("");
   el("grade").disabled=!rows.length;
   el("value").required=!!name;
   el("value").disabled=!name;
  }
  function affix(existing){
   const g=lookup(catalog.treasures,el("gear").value);
   el("affix").innerHTML=option("","无词条")+(g?.affixPool||[]).map(a=>
    option(a,a+(catalog.affixes[a]?.supported?"":"（仅查阅）"),existing?.affix?.name)).join("");
   el("gearLevel").max=g?.maxLevel??10;
   el("gearLevel").disabled=!g;
   el("affix").disabled=!g;
   grades(existing?.code,existing?.affix?.value??"");
  }
  function traits(existing=[]){
   const pool=catalog.traits?.[el("troop").value]||[];
   el("traits").innerHTML=pool.length?[0,1].map(k=>
    '<label>兵种特性 '+(k+1)+'<select data-k="trait'+k+'">'+option("","未指定")+
    pool.map(name=>option(name,name,existing[k])).join("")+'</select></label>').join(""):"";
   el("traits").hidden=!pool.length;
  }
  el("troop").onchange=()=>traits();
  traits(draft.slots[i].traits||[]);
  el("gear").onchange=()=>{f.dataset.gearChanged="1";affix();el("gearLevel").value=el("gearLevel").max;budget()};
  el("affix").onchange=()=>{f.dataset.gearChanged="1";grades();budget()};
  el("grade").onchange=()=>{el("value").value=catalog.affixGrades[el("grade").value]?.value??"";budget()};
  f.oninput=budget;affix(draft.slots[i].treasure);budget();
 });
 if(!$("edit").open)$("edit").showModal();
 $("edit").scrollTop=0;
}
function collect(){
 const team={name:$("teamName").value.trim(),morale:+$("morale").value,slots:[]};
 if(!team.name)throw Error("请输入队名");
 [...$("fields").children].forEach((f,i)=>{
  const v=k=>f.querySelector('[data-k="'+k+'"]').value;
  if(!hero(v("hero")))throw Error(positions[i]+" 请选择引擎已收录的武将");
  const s={heroId:v("hero"),level:+v("level"),redness:+v("red"),mainSkillLevel:+v("main"),skills:[]};
  if(v("troop"))s.secondaryTroop=v("troop");
  for(const k of [0,1])if(v("s"+k))s.skills.push({id:v("s"+k),level:+v("l"+k)});
  if(v("gear")){
   s.treasure={treasureId:+v("gear"),level:+v("gearLevel")};
   if(v("affix")){
    const name=v("affix"),value=+v("value"),row=catalog.affixGrades[v("grade")];
    s.treasure.affix={name,value};
    if(row&&row.value!=null&&row.value===value){
     s.treasure.code=row.code;
     s.treasure.affix={...row};
    }
   }
  }
  const add=readAdd(f);
  if(add)s.add=add;
  if(v("pointStat"))s.pointStat=v("pointStat");
  const old=draft.slots[i];
  if(!f.querySelector('[data-k="traits"]').hidden){
   const traits=[v("trait0"),v("trait1")].filter(Boolean);
   if(traits.length)s.traits=traits;
  }else if(old.heroId===s.heroId&&old.secondaryTroop===s.secondaryTroop&&old.traits)s.traits=old.traits;
  if(old.treasure?.code&&s.treasure?.treasureId===old.treasure.treasureId&&
     !v("affix")&&!f.dataset.gearChanged)
    throw Error(positions[i]+" 原词条编码 "+old.treasure.code+" 未匹配，请重新选择宝物或词条");
  team.slots.push(s);
 });
 if(draft.source)team.source=draft.source;
 return team;
}
$("editor").onsubmit=async e=>{
 e.preventDefault();
 try{
  const team=collect();
  if(editingSim){
   const target=editingSim,edits=editEnemy?enemyEdits:myEdits;
   const {warnings}=await api("check-team",{team});
   if(editingSim!==target||!$("edit").open)return;
   edits.set(target.key,team);
   $("edit").close();renderChoices();preview();
   notify(["临时调整已应用，请重新模拟",...warnings].join("\n"));
   return;
  }
  if(editEnemy){custom=team;enemyEdits.delete(enemyKey());$("edit").close();preview();return}
  const result=await api("save",{team,original,player:editingPlayer,candidate:editingCandidate,reportSync:draft.reportSync??null});
  $("edit").close();await refresh();notify([result.name+" 已保存",...result.warnings].join("\n"));
 }catch(err){editNote(err.message,true)}
};
$("upload").onchange=async e=>{
 try{
  const t=JSON.parse(await e.target.files[0].text());
  if(!Array.isArray(t.slots)||t.slots.length!==3||!t.slots.every(s=>s&&s.heroId))throw Error("需要合法三将队伍 JSON");
  editor(await api("import-team",{team:t}),editEnemy);
 }catch(err){editNote(err.message,true)}
};
act("cancel",()=>$("edit").close());
act("new",newTeam);
act("custom",()=>editor(custom,true));
function showSetup(missing){
 $("setupMissing").textContent="未检测到 "+missing.join("、");
 $("setupFeedback").textContent=$("setup").open?"仍缺少组件，请确认安装已完成。":"";
 if(!$("setup").open)$("setup").showModal();
}
async function startListening(){
 const recheck=$("setup").open;
 if(recheck)$("setupFeedback").textContent="正在检测组件并尝试启动监听…";
 $("start").disabled=$("recheck").disabled=$("skipSetup").disabled=true;
 try{
  const {captureMissing}=await api("start");
  if(captureMissing.length)return showSetup(captureMissing);
  if(recheck){
   $("setup").close();
   notify("检测通过，已开始监听");
  }
 }catch(err){
  if(!recheck)throw err;
  $("setupMissing").textContent="暂时无法启动实时监听";
  $("setupFeedback").textContent=err.message;
 }finally{
  $("start").disabled=$("recheck").disabled=$("skipSetup").disabled=false;
 }
}
act("start",async()=>{
 if(!state.active)return startListening();
 $("start").disabled=true;
 try{await api("stop")}finally{$("start").disabled=false}
});
act("recheck",startListening);
act("skipSetup",async()=>{
 $("skipSetup").disabled=$("recheck").disabled=true;
 try{
  await api("skip-setup");
  $("setup").close();
  go("sim");
 }catch(err){$("setupFeedback").textContent=err.message}
 finally{$("skipSetup").disabled=$("recheck").disabled=false}
});
act("exit",async()=>{
 if(!confirm("停止本机服务和监听？已保存的队伍和战报会保留。"))return;
 stopped=true;await api("exit");document.body.innerHTML='<main class="wrap lead"><h1>本机服务已退出</h1><p>重新双击启动网页即可打开。</p></main>';
});
async function setPlayer(){
 const name=prompt("请输入与战报完全一致的角色名。已有同三将队伍会同步站位、战法、等级等信息，新队伍需确认后保存。",lists.player);
 if(name===null)return;
 await api("player",{name});
 await refresh();
 promptCandidates();
}
act("player",setPlayer);
act("teamPlayer",setPlayer);
act("read",async()=>{
 const r=await api("read");
 await refresh();notify("本次读到 "+r.seen+" 份战报 · 新增 "+r.reports.length+" · 已排除 NPC "+r.npc+" · 重复 "+r.skipped+" · 缺将 "+r.partial.length);
});
act("all",()=>{
 const boxes=[...$("choices").querySelectorAll("input")],value=boxes.some(b=>!b.checked);
 boxes.forEach(b=>b.checked=value);
});
act("armies",async e=>{
 const b=e.target.dataset;
 if(b.find!==undefined){
  $("search").value=b.find==="?"?"":b.find;library();go("library");window.scrollTo(0,0);
 }
 if(b.presetArmy){
  const row=state.tiles.find(t=>t.wid===Number(b.wid))?.rows.find(r=>r.armyId===Number(b.presetArmy));
  if(row)chooseTraits(row.members);
 }
 if(b.fight){
  await measure({tile:Number(b.tile),wid:Number(b.wid),armyId:Number(b.fight),battle:Number(b.battle),group:b.group});
 }
 if(b.trial){
  fieldReport={battle_id:Number(b.trial),side:b.side,player:"战场 · "+b.owner,lineup_key:b.lineup,fieldOpponent:true};
  $("source").value="archive";opponents();
  $("opponent").value=reportKey(fieldReport);
  $("troops").value="full";$("strengths").hidden=true;
  $("direction").value=b.group==="来袭"?"defend":"attack";
  go("sim");window.scrollTo(0,0);
 }
});
act("measure",()=>measure());
async function measure(target={}){
 const payload={names:[...$("choices").querySelectorAll("input:checked")].map(b=>b.value),runs:+$("runs").value};
 if(!Number.isInteger(payload.runs)||payload.runs<1||payload.runs>2000)throw Error("请输入 1 到 2000 的整数场次");
 if(page==="field"){payload.mode="fight";payload.tile=state.tile?.id;Object.assign(payload,target)}
 else{
  payload.mode="sim";
  if($("troops").value==="total"){
   for(const [key,id] of [["troops","total"],["enemyTroops","enemyTotal"]]){
    const input=$(id);
    if(!input.reportValidity())return;
    payload[key]=input.value||"full";
   }
  }
  payload.direction=$("direction").value;
  payload.overrides=Object.fromEntries([...myEdits].filter(([name])=>payload.names.includes(name)));
  if(enemyEdits.has(enemyKey())){payload.team=enemyEdits.get(enemyKey());payload.editedEnemy=true}
  else if($("source").value==="archive"&&report())Object.assign(payload,report());
  else if(selected())payload.team=selected();
  else throw Error("请配置对手");
 }
 await runMeasure(payload);
}
async function runMeasure(payload){
 const result=await api("measure",payload);
 if(result.traitChoices){chooseTraits(result.traitChoices,()=>runMeasure(payload));return}
 $("measure").disabled=true;notify("已开始后台模拟");
 if(payload.armyId)$("compute").scrollIntoView({block:"start"});
}
act("libraryRows",async e=>{
 const b=e.target.dataset;
 if(b.sim!==undefined){
  $("source").value="archive";opponents();
  const r=lists.reports[b.sim];$("opponent").value=r.battle_id+"-"+r.side;go("sim");window.scrollTo(0,0);
 }
 if(b.copy!==undefined){
  const data=await api("report",lists.reports[b.copy]);
  editor(data.team);editNote(data.notes.join("\n"));
 }
});
$("search").oninput=library;$("source").onchange=opponents;$("opponent").onchange=preview;
$("troops").onchange=()=>{$("strengths").hidden=$("troops").value!=="total"};
// 图鉴与队伍均加载后再开放导航，避免首次点击时队伍列表仍为空。
const navigation=document.querySelectorAll("nav button");
navigation.forEach(b=>{b.disabled=true;b.onclick=()=>go(b.dataset.page)});
async function init(){
 catalog=await api("catalog");
 if(catalog.history.length){
  $("history").hidden=false;$("start").hidden=$("read").hidden=true;
  $("history").innerHTML=catalog.history.map((v,i)=>option(i,v,catalog.history.length-1)).join("");
  $("history").onchange=()=>api("history",{index:$("history").value}).catch(e=>notify(e.message));
 }
 await refresh();
 go(location.hash==="#review"?"review":catalog.simulationOnly?"sim":"field");
 navigation.forEach(b=>b.disabled=false);
 await poll();
 if(catalog.captureMissing.length&&!state?.active)showSetup(catalog.captureMissing);
 initialized=true;promptCandidates();showUpdate(state?.update);
}
init().catch(e=>notify(e.message));
