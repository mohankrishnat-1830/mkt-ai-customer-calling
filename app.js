"use strict";
const $=id=>document.getElementById(id), node=(tag,text,cls)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el};
let project="",key="",inbox=[],activeView="overview",questions=[],surveyLoaded=false,busy=false,generation=0,refreshController=null,credentialChanging=false;
const notice=(text)=>{$("notice").textContent=text};
async function api(path,options={},credential=key){
 const headers={"Content-Type":"application/json",...(options.headers||{})};
 if(credential)headers.Authorization="Bearer "+credential;
 const r=await fetch(path,{...options,headers,cache:"no-store"});
 if(!r.ok){let error="Request failed ("+r.status+")";try{error=(await r.json()).error||error}catch{}const e=Error(error);e.status=r.status;throw e}
 return r;
}
const base=()=>"/api/projects/"+encodeURIComponent(project)+"/";
const fmtDate=(n)=>n?new Date(n*1000).toLocaleString():"Unknown";
const views={overview:"Overview",inbox:"Feedback inbox",followups:"Follow-up queue",agent:"Agent setup",integration:"API & access",audit:"Activity log"};
function showView(id){
 if(!views[id])return;activeView=id;
 for(const tab of document.querySelectorAll("[data-tab]")){
  const selected=tab.dataset.tab===id;
  if(selected)tab.setAttribute("aria-current","page");else tab.removeAttribute("aria-current");
 }
 for(const name of Object.keys(views))$("pane-"+name).hidden=name!==id;
 $("viewTitle").textContent=views[id];$("viewKicker").textContent="WORKSPACE / "+views[id].toUpperCase();
}
document.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>showView(b.dataset.tab)));
function metric(label,n){const d=node("div",undefined,"metric");d.append(node("small",label),node("strong",n));return d}
function stat(holder,label,value){const row=node("div",undefined,"stat-row");row.append(node("span",label),node("strong",value));holder.append(row)}
function renderMetrics(stats){
 $("metrics").replaceChildren(...[["Feedback",stats.total],["Avg. rating",stats.total?stats.average.toFixed(1)+"/5":"—"],["New feedback",stats.new],["Follow-up tasks",stats.pending],["Overdue tasks",stats.overdue],["Needs human review",stats.human_review]].map(([label,n])=>metric(label,n)));
 const bars=$("ratingBars");bars.replaceChildren();for(let r=5;r>=1;r--){const row=node("div",undefined,"rating-row"),p=node("progress");p.max=stats.total||1;p.value=stats.ratings[r];p.setAttribute("aria-label",r+" star feedback");row.append(node("span",r+" ★"),p,node("strong",stats.ratings[r]));bars.append(row)}
 const u=$("usage");u.replaceChildren();for(const [label,k] of [["Stored sessions","total_sessions"],["Completed","completed_sessions"],["Currently active","active_sessions"],["Consented transcripts","consented_transcripts"],["Local speech requests (retained sessions)","retained_session_speech_requests"],["Suppressed contacts","suppressed_contacts"]])stat(u,label,stats.usage[k]);
 $("queueBadge").textContent=stats.pending;
 $("queueSummary").replaceChildren(metric("Pending",stats.pending),metric("Overdue",stats.overdue),metric("Needs human review",stats.human_review));
}
function setupAccess(data){
 $("projectName").textContent=data.name;$("projectSlug").textContent=data.slug;$("projectAvatar").textContent=data.name[0]?.toUpperCase()||"P";
 $("formLink").href="/f/"+encodeURIComponent(project);$("talkLink").href="/talk/"+encodeURIComponent(project);
 $("formUrl").textContent=$("formLink").href;$("talkUrl").textContent=$("talkLink").href;
 $("baseUrl").textContent=location.origin;
 $("apiPublic").value="curl --request POST '"+location.origin+"/api/public/"+project+"/feedback' \\\n  -H 'Content-Type: application/json' \\\n  -d '{\"rating\":5,\"message\":\"Useful service\",\"consent\":true,\"followup\":false}'";
 $("apiPrivate").value="curl '"+location.origin+"/api/projects/"+project+"/stats' \\\n  -H 'Authorization: Bearer PROJECT_API_KEY'";
 $("keyStatus").textContent="Active · project-admin scope · last changed "+fmtDate(data.key_changed_at);
 $("keyConfirm").placeholder="rotate "+project+" or revoke "+project;
 const a=$("agentStatus");a.replaceChildren();
 for(const [label,value] of [["Conversation engine","Rules-based"],["Local language model",data.local_model_configured?"Configured; operator test required":"Not configured"],["Offline speech",data.local_speech_configured?"Configured; device test required":"Not configured"],["Contact workflow","Manual supplied-contact tasks only"],["Contact ownership","Not independently verified"],["Automatic outreach","Disabled"]])stat(a,label,value);
}
function renderAudit(events){const a=$("auditLog");a.replaceChildren();if(!events.length){a.append(node("p","No administrative events yet.","muted"));return}
 for(const event of events){const row=node("div",undefined,"stat-row");const left=node("div");left.append(node("strong",event.operation.replaceAll("."," · ")),node("small",event.target?"Record "+event.target:"Project event"));row.append(left,node("span",fmtDate(event.at)));a.append(row)}}
function syncJson(){ $("questionnaire").value=JSON.stringify(questions,null,2);$("questionHint").textContent=questions.length+" of 10 questions · include exactly one rating";$("addQuestion").disabled=questions.length>=10; }
function renderQuestions(){
 const holder=$("questionBuilder");holder.replaceChildren();
 questions.forEach((q,i)=>{
   const row=node("div",undefined,"question-row");const top=node("div",undefined,"card-heading");top.append(node("strong","Question "+(i+1)),node("span",q.kind==="rating"?"Rating 1–5":"Free text","chip"));
   const title=node("label","Prompt"),input=node("input");input.value=q.text||"";input.maxLength=250;input.oninput=()=>{q.text=input.value;syncJson()};title.append(input);
   const detail=node("label","Field ID"),fid=node("input");fid.value=q.id||"";fid.maxLength=30;fid.oninput=()=>{q.id=fid.value;syncJson()};detail.append(fid);
   const kind=node("label","Answer type"),select=node("select");for(const k of ["rating","text"]){const o=node("option",k);o.value=k;o.selected=q.kind===k;select.append(o)}select.onchange=()=>{q.kind=select.value;renderQuestions()};kind.append(select);
   const settings=node("div",undefined,"question-settings");settings.append(detail,kind);
   const remove=node("button","Remove","plain");remove.disabled=questions.length<=1;remove.onclick=()=>{questions.splice(i,1);renderQuestions()};settings.append(remove);
   row.append(top,title,settings);holder.append(row)
 });syncJson()
}
$("addQuestion").onclick=()=>{if(questions.length>=10)return;let i=1;while(questions.some(q=>q.id==="question_"+i))i++;questions.push({id:"question_"+i,kind:"text",text:""});renderQuestions()};
$("applyJson").onclick=()=>{try{const data=JSON.parse($("questionnaire").value);if(!Array.isArray(data)||data.length<1||data.length>10||data.some(q=>!q||typeof q!=="object"||typeof q.id!=="string"||typeof q.text!=="string"||!["rating","text"].includes(q.kind)))throw Error("JSON must contain 1–10 valid question objects.");questions=data;renderQuestions();notice("JSON loaded into editor. Save to apply.")}catch(e){notice(e.message)}};
function syncControls(){
 $("refresh").disabled=busy||credentialChanging;$("loginButton").disabled=busy||credentialChanging;
 for(const id of ["rotateKey","revokeKey","signout","dismissKey"])$(id).disabled=credentialChanging;
}
function invalidateRefresh(){
 generation++;if(refreshController)refreshController.abort();refreshController=null;busy=false;syncControls();
}
async function refresh(loadSurvey=false,allowDuringKeyChange=false){
 if(!key||!project||credentialChanging&&!allowDuringKeyChange)return false;
 // Supersede any in-flight refresh. Snapshot the exact tenant/key for every request.
 if(refreshController)refreshController.abort();
 const controller=new AbortController();refreshController=controller;busy=true;
 const run=++generation,slug=project,credential=key,url="/api/projects/"+encodeURIComponent(slug)+"/";
 const request=resource=>api(url+resource,{signal:controller.signal},credential).then(r=>r.json());
 syncControls();
 try{
 const info=await request("access");
 const [stats,items,queue,events]=await Promise.all(["stats","feedback","queue","audit"].map(request));
 let survey=null;if(loadSurvey||!surveyLoaded)survey=await request("survey");
 if(run!==generation||slug!==project||credential!==key)return false;
 setupAccess(info);renderMetrics(stats);renderAudit(events);inbox=items;filterInbox();render("queue",queue,true);
 if(survey){questions=survey.questions;$("guidance").value=survey.guidance;renderQuestions();surveyLoaded=true}
 $("dashboard").hidden=false;$("loginCard").hidden=true;$("hero").hidden=true;document.body.classList.add("workspace-mode");
 $("login").elements.key.value="";showView(activeView);notice("Workspace refreshed.");return true;
 }catch(e){
 if(run===generation&&e.name!=="AbortError"){
 if(e.status===401){signOut("Access denied or key invalidated. Sign in with an active project key.");}else notice(e.message)}
 return false;
 }finally{
 // An obsolete completion cannot unlock controls owned by a newer refresh.
 if(run===generation){refreshController=null;busy=false;syncControls()}
 }
}
function filterInbox(){
 const text=$("filterText").value.toLowerCase(),status=$("filterStatus").value,rating=$("filterRating").value;
 const selected=inbox.filter(row=>(!text||String(row.message||"").toLowerCase().includes(text))&&(!status||status===row.status)&&(!rating||Number(rating)===row.rating));
 $("filterCount").textContent=selected.length+" of "+inbox.length+" loaded records";render("items",selected,false)
}
for(const id of ["filterText","filterStatus","filterRating"])$(id).addEventListener(id==="filterText"?"input":"change",filterInbox);
function render(target,items,queue){
 const holder=$(target);holder.replaceChildren();
 if(!items.length){holder.append(node("p",queue?"No pending consented follow-up tasks.":"No matching feedback records.","empty-state"));return}
 for(const row of items){
 const d=node("article",undefined,"feedback-item");
 const top=node("div",undefined,"record-head");top.append(node("strong",row.rating+" / 5 ★"),node("span",row.status,"status-badge "+row.status),node("small",fmtDate(row.created_at)));d.append(top);
 d.append(node("p",row.message||"(No written message)","record-message"));
 if(row.email&&row.followup_state==="pending")d.append(node("p","Contact supplied with opt-in (ownership unverified): "+row.email,"contact-note"));
 if(row.due_at&&row.followup_state==="pending"){const late=row.due_at*1000<Date.now();d.append(node("span",(late?"Overdue · ":"Due · ")+fmtDate(row.due_at),"status-badge "+(late?"overdue":"pending")))}
 if(row.followup_state==="cancelled"||row.followup_state==="done")d.append(node("span","Follow-up "+row.followup_state,"status-badge"));
 const act=node("div",undefined,"actions");
 const action=(label,fn,cls="secondary")=>{const b=node("button",label,cls);b.onclick=async()=>{if(credentialChanging){notice("Wait for the key operation to finish.");return}const slug=project,credential=key;b.disabled=true;try{await fn();if(slug===project&&credential===key)await refresh()}catch(e){if(slug===project&&credential===key)notice(e.message)}finally{b.disabled=false}};act.append(b)};
 const patch=(body)=>api(base()+"feedback/"+row.id,{method:"PATCH",body:JSON.stringify(body)});
 if(row.status==="new")action("Mark reviewed",()=>patch({status:"reviewed"}));
 if(row.status!=="resolved")action("Resolve feedback",()=>patch({status:"resolved"}));
 if(row.followup_state==="pending"){action("Complete task",()=>patch({followup_state:"done"}));action("Cancel task",()=>patch({followup_state:"cancelled"}))}
 if(!queue){const detail=node("button","Conversation details","plain");detail.onclick=async()=>{if(credentialChanging)return;const slug=project,credential=key;detail.disabled=true;try{const data=await api(base()+"conversation/"+row.id).then(r=>r.json());if(slug!==project||credential!==key)return;const pre=node("pre",JSON.stringify(data,null,2));d.append(pre)}catch(e){if(slug===project&&credential===key)notice(e.status===404?"This record was submitted directly, without a linked conversation.":e.message);detail.disabled=false}};act.append(detail)}
 if(!queue)action("Delete",async()=>{if(confirm("Permanently delete stored feedback and its linked conversation?"))await api(base()+"feedback/"+row.id,{method:"DELETE"})},"danger-text");
 d.append(act);holder.append(d);
 }
}
$("login").onsubmit=e=>{e.preventDefault();const f=new FormData(e.target);project=String(f.get("slug"));key=String(f.get("key"));surveyLoaded=false;refresh(true)};
$("refresh").onclick=()=>refresh(false);
$("saveSurvey").onclick=async()=>{if(credentialChanging){notice("Wait for the key operation to finish.");return}const slug=project,credential=key,b=$("saveSurvey");b.disabled=true;try{const result=await api(base()+"survey",{method:"PATCH",body:JSON.stringify({questions,guidance:$("guidance").value})}).then(r=>r.json());if(slug!==project||credential!==key)return;questions=result.questions;renderQuestions();await refresh();if(slug===project&&credential===key)notice("Questionnaire saved for future conversations.")}catch(e){if(slug===project&&credential===key)notice(e.message)}finally{b.disabled=false}};
function signOut(text="Signed out."){
 invalidateRefresh();key="";project="";surveyLoaded=false;inbox=[];questions=[];activeView="overview";
 $("login").reset();$("loginCard").hidden=false;$("dashboard").hidden=true;$("hero").hidden=false;document.body.classList.remove("workspace-mode");
 for(const id of ["metrics","items","queue","auditLog","questionBuilder","ratingBars","usage","agentStatus","queueSummary"])$(id).replaceChildren();
 for(const id of ["keyConfirm","newKeyValue","questionnaire","guidance","apiPublic","apiPrivate"])$(id).value="";
 $("newKeyPanel").hidden=true;notice(text)
}
$("signout").onclick=()=>{if(!credentialChanging)signOut()};
async function changeKey(operation){
 if(credentialChanging||!project||!key)return;
 const slug=project,credential=key,confirmation=$("keyConfirm").value;
 if(confirmation!==operation+" "+slug){notice("Type exactly: "+operation+" "+slug);return}
 if(!confirm(operation==="rotate"?"Rotate this project's key? The previous key stops working immediately.":"Revoke this project's admin access? Public feedback intake remains available; use the local CLI to recover."))return;
 // Any pre-rotation refresh may use the old key. Invalidate it before the mutation,
 // and keep the one-time result visible until a new-credential refresh completes.
 credentialChanging=true;invalidateRefresh();syncControls();
 try{
 const result=await api("/api/projects/"+encodeURIComponent(slug)+"/keys/"+operation,{method:"POST",body:JSON.stringify({confirmation})},credential).then(r=>r.json());
 if(slug!==project||credential!==key)return;
 if(operation==="revoke"){signOut("Project access revoked. Use the local CLI to issue a new key.");return}
 key=result.api_key;$("keyConfirm").value="";$("newKeyValue").value=key;$("newKeyPanel").hidden=false;
 notice("Key rotated. Refreshing workspace with the new credential…");
 const refreshed=await refresh(false,true);
 if(slug===project&&key===result.api_key)notice(refreshed?"Key rotated. Store it privately now.":"Key rotated. Save the new key, then retry Refresh for the latest workspace data.");
 }catch(e){if(slug===project&&credential===key){if(e.status===401)signOut("Key no longer active. Sign in with an active project key.");else notice(e.message)}}
 finally{credentialChanging=false;syncControls()}
}
$("rotateKey").onclick=()=>changeKey("rotate");$("revokeKey").onclick=()=>changeKey("revoke");
$("dismissKey").onclick=()=>{if(credentialChanging)return;$("newKeyValue").value="";$("newKeyPanel").hidden=true;notice("New key display cleared.")};
document.querySelectorAll("[data-copy]").forEach(b=>b.onclick=async()=>{const el=$(b.dataset.copy);const value=el.value??el.textContent;try{await navigator.clipboard.writeText(value);notice("Copied.")}catch{if(el.select){el.focus();el.select();notice("Select and copy this text manually.")}else notice("Clipboard unavailable. Select the text manually.")}});
$("download").onclick=async()=>{if(credentialChanging){notice("Wait for the key operation to finish.");return}try{const blob=await api(base()+"export").then(r=>r.blob());const url=URL.createObjectURL(blob);const a=node("a");a.href=url;a.download="feedback.csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(e){notice(e.message)}};
const match=location.pathname.match(/^\/f\/([a-z0-9-]{2,50})$/);
if(match){
 $("admin").hidden=true;$("customer").hidden=false;project=match[1];
 api("/api/public/"+project).then(r=>r.json()).then(d=>{$("title").textContent=d.name+" · Feedback";$("subtitle").textContent="Share your experience and tell us what could improve."}).catch(e=>notice(e.message));
 const form=$("feedback");
 const check=form.elements.followup;check.onchange=()=>{$("emailWrap").hidden=!check.checked;form.elements.email.required=check.checked;if(!check.checked)form.elements.email.value=""};
 form.onsubmit=async e=>{e.preventDefault();const f=new FormData(form);const btn=form.querySelector("button");btn.disabled=true;try{const payload={rating:Number(f.get("rating")),message:String(f.get("message")),consent:f.has("consent"),followup:check.checked,email:check.checked?String(f.get("email")):""};const result=await api("/api/public/"+project+"/feedback",{method:"POST",body:JSON.stringify(payload)}).then(r=>r.json());if(result.revocation_token){$("formRevokeId").value=result.id;$("formRevokeToken").value=result.revocation_token;$("formRevokePanel").hidden=false}form.reset();check.onchange();notice("Thank you! Your feedback has been received.")}catch(err){notice(err.message)}finally{btn.disabled=false}};
 async function revokeForm(id,token){if(!/^[A-Za-z0-9_-]{20,40}$/.test(id)){notice("Invalid feedback ID.");return}try{await api("/api/public/"+project+"/feedback/"+encodeURIComponent(id)+"/revoke-contact",{method:"POST",body:JSON.stringify({revocation_token:token})});$("formRevokePanel").hidden=true;$("formRevokeId").value="";$("formRevokeToken").value="";$("oldFormRevokeToken").value="";notice("Contact consent revoked for this project.")}catch(e){notice(e.message)}}
 $("formRevokeNow").onclick=()=>revokeForm($("formRevokeId").value,$("formRevokeToken").value);
 $("oldFormRevoke").onclick=()=>revokeForm($("oldFormRevokeId").value.trim(),$("oldFormRevokeToken").value.trim());
}
