"use strict";
(()=>{const m=location.pathname.match(/^\/talk\/([a-z0-9-]{2,50})$/);if(!m)return;
const $=id=>document.getElementById(id);
$("admin").hidden=true;$("conversation").hidden=false;
let id="",token="",next=null,last="",done=false,localSpeech=false,recording=null,stream=null,recordTimer=null;
const base="/api/public/"+m[1]+"/conversation";
function say(role,text){const p=document.createElement("p");p.className="bubble "+role;p.textContent=(role==="agent"?"Assistant: ":"You: ")+text;$("dialogue").append(p);if(role==="agent")last=text}
function warning(text){$("notice").textContent=text}
async function request(url,body){
 const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json",...(token?{"X-Conversation-Token":token}:{})},body:JSON.stringify(body)});
 const data=await r.json();if(!r.ok)throw Error(data.error||"Request failed");return data
}
function show(data){next=data.question;if(data.contact_optout){$("talkFollowup").checked=false;$("talkFollowup").disabled=true;$("talkEmailWrap").hidden=true;$("talkEmail").value="";}$("step").textContent="Question "+Math.min(data.step+1,data.total)+" of "+data.total;say("agent",data.reply);
 $("answerLabel").hidden=!next;$("sendAnswer").hidden=!next;$("finishPanel").hidden=!!next;$("answer").type=next?.kind==="rating"?"number":"text";
 if(next?.kind==="rating"){$("answer").min=1;$("answer").max=5;$("answer").placeholder="1–5"}else{$("answer").placeholder="Type your reply"}$("answer").value="";
}
$("startTalk").onclick=async()=>{try{const data=await request(base,{consent:$("talkConsent").checked,transcript_consent:$("transcriptConsent").checked,model_consent:$("modelConsent").checked,speech_consent:$("speechConsent").checked});id=data.id;token=data.session_token;localSpeech=data.local_speech_opted_in;$("recordLocal").hidden=!localSpeech;$("consentPanel").hidden=true;$("talkPanel").hidden=false;show(data);warning("")}catch(e){warning(e.message)}};
async function turn(action, extra={}){if(done)return;try{const data=await request(base+"/"+id+"/turn",{action,...extra});if(action==="withdraw"){done=true;token="";$("talkPanel").hidden=true;warning(data.reply);return}if(action==="answer"||action==="correct")say("customer",String(extra.value));if(action==="guide")say("customer",extra.text||"Asked for guidance");if(action==="escalate")say("customer","Requested human review");if(action==="optout")say("customer","No contact requested");show(data);warning("")}catch(e){warning(e.message)}}
$("sendAnswer").onclick=()=>{if(!next)return;const v=$("answer").value;turn("answer",{value:next.kind==="rating"?Number(v):v})};
$("answer").addEventListener("keydown",e=>{if(e.key==="Enter")$("sendAnswer").click()});
$("correct").onclick=()=>{const v=$("correction").value.trim();if(v){turn("correct",{value:v});$("correction").value=""}}; $("optout").onclick=()=>turn("optout");
$("guide").onclick=()=>turn("guide",{text:$("answer").value.trim()||"Please explain what to do next."});$("escalate").onclick=()=>turn("escalate");
$("withdraw").onclick=()=>{if(confirm("Delete this unfinished conversation?"))turn("withdraw")};
$("listen").onclick=()=>{if(!("speechSynthesis" in window)){warning("Read-aloud unavailable on this device.");return}const voice=speechSynthesis.getVoices().find(v=>v.localService&&v.lang.toLowerCase().startsWith((navigator.language||"en").slice(0,2).toLowerCase()))||speechSynthesis.getVoices().find(v=>v.localService);if(!voice){warning("No local speech voice available; read the text instead.");return}speechSynthesis.cancel();const utter=new SpeechSynthesisUtterance(last);utter.voice=voice;speechSynthesis.speak(utter)};
async function toPcmWav(blob){
 // Decode only the locally recorded microphone clip in the browser, not customer-supplied compressed files on the server.
 const AC=window.AudioContext||window.webkitAudioContext;
 if(!AC||!window.OfflineAudioContext)throw Error("Offline audio conversion unavailable; type your answer.");
 const context=new AC();let decoded;
 try{decoded=await context.decodeAudioData(await blob.arrayBuffer())}finally{await context.close()}
 const frames=Math.min(240000,Math.floor(decoded.duration*16000));
 if(frames<1)throw Error("No microphone audio captured.");
 const off=new OfflineAudioContext(1,frames,16000),src=off.createBufferSource();
 src.buffer=decoded;src.connect(off.destination);src.start(0);
 const rendered=await off.startRendering(),samples=rendered.getChannelData(0);
 const output=new ArrayBuffer(44+samples.length*2),view=new DataView(output);
 const ascii=(offset,text)=>{for(let i=0;i<text.length;i++)view.setUint8(offset+i,text.charCodeAt(i))};
 ascii(0,"RIFF");view.setUint32(4,36+samples.length*2,true);ascii(8,"WAVE");ascii(12,"fmt ");
 view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
 view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);
 ascii(36,"data");view.setUint32(40,samples.length*2,true);
 for(let i=0;i<samples.length;i++){const n=Math.max(-1,Math.min(1,samples[i]));view.setInt16(44+i*2,n<0?n*32768:n*32767,true)}
 return new Blob([output],{type:"audio/wav"})
}
async function sendLocalAudio(blob){
 try{
   if(blob.size>8_000_000){warning("Clip too large. Use a shorter answer.");return}
   blob=await toPcmWav(blob);
   if(blob.size>520000){warning("Clip too large. Use a shorter answer.");return}
   const r=await fetch(base+"/"+id+"/transcribe",{method:"POST",headers:{"Content-Type":blob.type||"audio/webm","X-Conversation-Token":token},body:blob});
   const data=await r.json();if(!r.ok)throw Error(data.error||"Speech request failed");
   const input=next?$("answer"):$("correction");input.value=data.text;input.focus();
   warning("Offline transcription ready. Verify the text before submitting.");
 }catch(e){warning(e.message)}
}
$("recordLocal").onclick=async()=>{
 if(recording&&recording.state!=="inactive"){recording.stop();return}
 if(!localSpeech||!navigator.mediaDevices||!window.MediaRecorder){warning("Offline microphone option unavailable.");return}
 try{
    stream=await navigator.mediaDevices.getUserMedia({audio:true});const chunks=[];
    recording=new MediaRecorder(stream);recording.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
    recording.onstop=()=>{clearTimeout(recordTimer);stream.getTracks().forEach(t=>t.stop());const blob=new Blob(chunks,{type:recording.mimeType||"audio/webm"});recording=null;stream=null;$("recordLocal").textContent="Record with offline model";sendLocalAudio(blob)};
    recording.start();$("recordLocal").textContent="Stop recording";warning("Recording for offline transcription. Maximum 15 seconds.");
    recordTimer=setTimeout(()=>{if(recording&&recording.state!=="inactive")recording.stop()},15000)
 }catch(e){if(stream)stream.getTracks().forEach(t=>t.stop());warning("Local microphone unavailable; type your reply.")}
};
$("speakAnswer").onclick=()=>{
 if(!next){warning("No question is waiting.");return}
 const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!Recognition){warning("This browser does not support speech input; type an answer instead.");return}
 if(!confirm("Your browser may send microphone audio to its speech recognition service. Continue?"))return;
 try{
 const sr=new Recognition();sr.lang=navigator.language||"en-IN";sr.continuous=false;sr.interimResults=false;
 sr.onresult=e=>{$("answer").value=e.results[0][0].transcript;$("answer").focus();warning("Review your recognized answer before submitting.")};
 sr.onerror=()=>warning("Speech input unavailable. Type your answer instead.");
 sr.start();
 }catch(e){warning("Speech input unavailable. Type your answer instead.")}
};
$("talkFollowup").onchange=()=>{$("talkEmailWrap").hidden=!$("talkFollowup").checked;if(!$("talkFollowup").checked)$("talkEmail").value=""};
$("finishTalk").onclick=async()=>{if(done)return;try{const r=await request(base+"/"+id+"/finish",{followup:$("talkFollowup").checked,email:$("talkEmail").value});done=true;token="";$("talkPanel").hidden=true;if(r.revocation_token){$("revokeId").value=id;$("revokeToken").value=r.revocation_token;$("revokePanel").hidden=false}warning("Thank you. Feedback received. "+(r.followup_queued?"A follow-up task was created.":"No contact was requested."))}catch(e){warning(e.message)}};
async function revoke(idValue,tokenValue){
 if(!/^[A-Za-z0-9_-]{20,40}$/.test(idValue)){warning("Invalid conversation ID.");return}
 try{await request(base+"/"+encodeURIComponent(idValue)+"/revoke-contact",{revocation_token:tokenValue});warning("Follow-up contact revoked and suppressed in this project.");$("revokePanel").hidden=true}catch(e){warning(e.message)}
}
$("revokeContact").onclick=()=>revoke($("revokeId").value,$("revokeToken").value);
$("oldRevoke").onclick=()=>revoke($("oldRevokeId").value.trim(),$("oldRevokeToken").value.trim());
})();
