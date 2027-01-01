"""Consent-first, deterministic conversation engine.
No automatic dialing, external LLM, audio recording, or real-time phone transport.
"""
import hashlib,hmac,json,secrets,time
import local_model
import corrections
import local_speech
DEFAULT=[
 {"id":"rating","kind":"rating","text":"How would you rate your experience from 1 to 5?"},
 {"id":"positive","kind":"text","text":"What did we do well?"},
 {"id":"improve","kind":"text","text":"What should we improve?"}
]
DEFAULT_GUIDE="Thank you for sharing your experience. I can collect feedback and flag a concern for the team. Please never share passwords, payment information, or other sensitive details."

def setup(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS surveys (
      project TEXT PRIMARY KEY REFERENCES projects(slug), questions TEXT NOT NULL, guidance TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS conversations (
      id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(slug), token_hash TEXT NOT NULL,
      started INTEGER NOT NULL, expires INTEGER NOT NULL, transcript_consent INTEGER NOT NULL, model_consent INTEGER NOT NULL DEFAULT 0,
      state TEXT NOT NULL, step INTEGER NOT NULL, exchanges INTEGER NOT NULL DEFAULT 0, answers TEXT NOT NULL, turns TEXT NOT NULL,
      survey TEXT NOT NULL, guidance TEXT NOT NULL, escalation INTEGER NOT NULL,
      contact_optout INTEGER NOT NULL DEFAULT 0, revocation_hash TEXT, speech_consent INTEGER NOT NULL DEFAULT 0, speech_requests INTEGER NOT NULL DEFAULT 0,
      feedback_id TEXT REFERENCES feedback(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS conversation_project ON conversations(project,state,started);
    CREATE TABLE IF NOT EXISTS suppression (
      project TEXT NOT NULL REFERENCES projects(slug),
      contact_hash TEXT NOT NULL, revoked_at INTEGER NOT NULL,
      PRIMARY KEY(project,contact_hash)
    );
    CREATE TABLE IF NOT EXISTS suppression_secrets (
      project TEXT PRIMARY KEY REFERENCES projects(slug), salt TEXT NOT NULL
    );
    """)
    # Additive migration for earlier local installs.
    cols={r[1] for r in c.execute("PRAGMA table_info(conversations)")}
    for col,typ in (("contact_optout","INTEGER NOT NULL DEFAULT 0"),("revocation_hash","TEXT"),("speech_consent","INTEGER NOT NULL DEFAULT 0"),("speech_requests","INTEGER NOT NULL DEFAULT 0")):
        if col not in cols:c.execute("ALTER TABLE conversations ADD COLUMN "+col+" "+typ)
def contact_hash(c,slug,email):
    row=c.execute("SELECT salt FROM suppression_secrets WHERE project=?",(slug,)).fetchone()
    if not row:
        salt=secrets.token_hex(32)
        c.execute("INSERT OR IGNORE INTO suppression_secrets VALUES(?,?)",(slug,salt))
        row=c.execute("SELECT salt FROM suppression_secrets WHERE project=?",(slug,)).fetchone()
    return hmac.new(bytes.fromhex(row[0]),email.strip().casefold().encode(),hashlib.sha256).hexdigest()
def suppress(c,slug,email):
    key=contact_hash(c,slug,email)
    c.execute("INSERT OR IGNORE INTO suppression VALUES(?,?,?)",(slug,key,int(time.time())))
    # Apply to every pending consented record for the same contact within THIS project.
    for row in c.execute("SELECT id,email FROM feedback WHERE project=? AND email IS NOT NULL",(slug,)).fetchall():
        if hmac.compare_digest(key,contact_hash(c,slug,row["email"])):
            c.execute("UPDATE feedback SET email=NULL,followup=0,followup_state='cancelled',due_at=NULL WHERE project=? AND id=?",(slug,row["id"]))
            c.execute("UPDATE conversations SET contact_optout=1 WHERE project=? AND feedback_id=?",(slug,row["id"]))
def suppressed(c,slug,email):
    return bool(c.execute("SELECT 1 FROM suppression WHERE project=? AND contact_hash=?",(slug,contact_hash(c,slug,email))).fetchone())
def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()
def config(c,slug):
    row=c.execute("SELECT questions,guidance FROM surveys WHERE project=?",(slug,)).fetchone()
    return {"questions":json.loads(row["questions"]),"guidance":row["guidance"]} if row else {"questions":DEFAULT,"guidance":DEFAULT_GUIDE}
def configure(c,slug,body):
    from app import ApiError
    q=body.get("questions");g=body.get("guidance",DEFAULT_GUIDE)
    if not isinstance(q,list) or not 1<=len(q)<=10 or not isinstance(g,str) or not 1<=len(g.strip())<=500:
        raise ApiError(400,"Provide 1–10 questions and guidance of 1–500 characters")
    seen=set();n=[]
    for item in q:
        if not isinstance(item,dict):raise ApiError(400,"Invalid question")
        i,k,t=item.get("id"),item.get("kind"),item.get("text")
        if not isinstance(i,str) or not i.isidentifier() or len(i)>30 or i in seen or k not in ["text","rating"] or not isinstance(t,str) or not 1<=len(t.strip())<=250:
            raise ApiError(400,"Invalid or duplicate question id, kind or text")
        seen.add(i);n.append({"id":i,"kind":k,"text":t.strip()})
    if sum(i["kind"]=="rating" for i in n)!=1:raise ApiError(400,"Include exactly one rating question")
    c.execute("INSERT INTO surveys VALUES(?,?,?) ON CONFLICT(project) DO UPDATE SET questions=excluded.questions,guidance=excluded.guidance",(slug,json.dumps(n),g.strip()))
    return config(c,slug)
def output(row,reply=None):
    q=json.loads(row["survey"])
    return {"id":row["id"],"state":row["state"],"step":row["step"],"total":len(q),"escalation_requested":bool(row["escalation"]),"contact_optout":bool(row["contact_optout"]),"structured_facts":corrections.structured(json.loads(row["answers"])),"question":q[row["step"]] if row["state"]=="active" and row["step"]<len(q) else None,"reply":reply or (q[row["step"]]["text"] if row["state"]=="active" and row["step"]<len(q) else "Thank you.")}
def start(c,slug,body,client_key):
    from app import ApiError,project,RATE_WINDOW,RATE_LIMIT
    project(c,slug)
    if body.get("consent") is not True:raise ApiError(400,"Consent to collect structured feedback is required")
    transcript=body.get("transcript_consent",False)
    if type(transcript) is not bool:raise ApiError(400,"Transcript consent must be boolean")
    model_consent=body.get("model_consent",False)
    if type(model_consent) is not bool:raise ApiError(400,"Local model consent must be boolean")
    speech_consent=body.get("speech_consent",False)
    if type(speech_consent) is not bool:raise ApiError(400,"Local speech consent must be boolean")
    now=int(time.time());c.execute("BEGIN IMMEDIATE")
    c.execute("DELETE FROM conversations WHERE state='active' AND expires<?",(now,))
    c.execute("DELETE FROM rate_log WHERE created<?",(now-RATE_WINDOW,))
    if c.execute("SELECT COUNT(*) FROM rate_log WHERE project=? AND client_key=? AND created>=?",(slug,client_key,now-RATE_WINDOW)).fetchone()[0]>=RATE_LIMIT:
        raise ApiError(429,"Please wait before starting another conversation")
    c.execute("INSERT INTO rate_log VALUES(?,?,?)",(slug,client_key,now))
    p=config(c,slug);id=secrets.token_urlsafe(18);token=secrets.token_urlsafe(32)
    first=p["questions"][0]["text"];turns=[{"role":"agent","text":first}] if transcript else []
    c.execute("""INSERT INTO conversations(id,project,token_hash,started,expires,transcript_consent,model_consent,speech_consent,state,step,answers,turns,survey,guidance,escalation)
     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(id,slug,token_hash(token),now,now+1800,int(transcript),int(model_consent),int(speech_consent),"active",0,"{}",json.dumps(turns),json.dumps(p["questions"]),p["guidance"],0))
    row=c.execute("SELECT * FROM conversations WHERE id=?",(id,)).fetchone()
    return {**output(row),"session_token":token,"transcript_stored":transcript,"local_model_opted_in":bool(model_consent and local_model.enabled()),"local_speech_opted_in":bool(speech_consent and local_speech.enabled()),"disclosure":"Automated scripted questionnaire, not a human or an external AI model. No call or audio recording."}
def session(c,slug,id,token,active=True):
    from app import ApiError
    row=c.execute("SELECT * FROM conversations WHERE project=? AND id=?",(slug,id)).fetchone()
    if not isinstance(token,str) or len(token)>200:raise ApiError(401,"Invalid session")
    expected=row["token_hash"] if row else "0"*64
    if not hmac.compare_digest(expected,token_hash(token)) or not row:raise ApiError(401,"Invalid session")
    if active and (row["state"]!="active" or row["expires"]<=int(time.time())):raise ApiError(409,"Conversation closed or expired")
    return row
def turn(c,slug,id,body,token):
    from app import ApiError
    action=body.get("action","answer")
    # Optional model inference runs without a SQLite write lock. Re-check authorization and turn
    # version after inference so a competing correction, opt-out or withdrawal is not overwritten.
    draft_result=None;draft_version=None
    preliminary=body.get("text","")
    if action=="guide" and isinstance(preliminary,str) and 1<=len(preliminary.strip())<=500 and len(preliminary)<=500 and not corrections.OPT_OUT.search(preliminary):
        candidate=session(c,slug,id,token)
        if candidate["model_consent"] and candidate["exchanges"]<30 and local_model.enabled():
            draft_version=candidate["exchanges"]
            draft_result=local_model.assist(candidate["guidance"],preliminary)
    c.execute("BEGIN IMMEDIATE")
    row=session(c,slug,id,token,active=action!="withdraw")
    if action=="withdraw":
        if row["state"]!="active":raise ApiError(409,"Conversation already completed")
        c.execute("DELETE FROM conversations WHERE id=?",(id,))
        return {"state":"withdrawn","reply":"Your unfinished conversation was deleted."}
    if action not in ["answer","guide","escalate","correct","optout"]:raise ApiError(400,"Invalid action")
    q=json.loads(row["survey"]);step=row["step"];answers=json.loads(row["answers"]);turns=json.loads(row["turns"])
    esc=bool(row["escalation"]);transcript=bool(row["transcript_consent"]);optout=bool(row["contact_optout"])
    source="deterministic"
    text=body.get("value",body.get("text",""))
    if isinstance(text,str) and len(text)<=500:
        if corrections.OPT_OUT.search(text):action="optout"
        elif action=="answer" and corrections.NEG.search(text) and corrections.delay(text) is not None and any(corrections.delay(v) is not None for v in answers.values()):action="correct"
    # Apply the cap AFTER interpreting a natural-language correction/opt-out. Remaining
    # questionnaire answers can finish (max 10); withdrawal/first opt-out always work.
    if row["exchanges"]>=30 and action not in {"answer","optout"}:
        raise ApiError(429,"Conversation turn limit reached; answer remaining questions, withdraw or finish.")
    if action=="optout" and optout:
        return {**output(row,"Your contact opt-out is already active. No follow-up will be queued."),"response_source":"deterministic"}
    if action=="optout":
        optout=True
        reply="Understood. We will not queue any follow-up contact for this conversation. You may continue with feedback or withdraw. "+(q[step]["text"] if step<len(q) else "Finish when ready.")
        if transcript:turns.extend([{"role":"customer","text":str(text)[:500] or "Contact opt-out"},{"role":"agent","text":reply}])
    elif action=="correct":
        if not isinstance(text,str) or len(text)>500:raise ApiError(400,"Correction must be text of at most 500 characters")
        revised=corrections.update(answers,text,body.get("question_id"))
        if not revised:raise ApiError(409,"I could not identify one existing delay to correct; specify its question or restate the correction.")
        target,value,n=revised
        answers[target]=value
        esc=esc or bool(corrections.HUMAN.search(text))
        reply=f"Corrected. Your recorded delivery delay is {n} {'day' if n==1 else 'days'} late; the earlier number is no longer in the structured note. "+(q[step]["text"] if step<len(q) else "Finish when ready.")
        if transcript:turns.extend([{"role":"customer","text":text},{"role":"agent","text":reply}])
    elif action=="guide":
        text=body.get("text","")
        if not isinstance(text,str) or len(text)>500:raise ApiError(400,"Guidance request too long")
        if draft_version is not None and row["exchanges"]!=draft_version:
            raise ApiError(409,"Conversation changed while local guidance was preparing; retry.")
        draft=draft_result if row["model_consent"] and text.strip() else None
        if draft:
            source="local_model_draft"
            reply="Local AI draft; verify with our team: "+draft+" "
        else: reply=row["guidance"]+" "
        reply+=(q[step]["text"] if step<len(q) else "Finish when you are ready.")
        if transcript:turns.extend([{"role":"customer","text":text},{"role":"agent","text":reply}])
    elif action=="escalate":
        esc=True;reply="A human-review flag will be attached when you finish. To receive contact, separately request follow-up and provide an email. "+(q[step]["text"] if step<len(q) else "Finish when ready.")
        if transcript:turns.extend([{"role":"customer","text":"Requested human review"},{"role":"agent","text":reply}])
    else:
        if step>=len(q):raise ApiError(409,"All questions answered; finish feedback")
        current=q[step];value=body.get("value")
        if current["kind"]=="rating":
            if type(value) is not int or not 1<=value<=5:raise ApiError(400,"Rating must be 1–5")
            if value<=2:esc=True
        else:
            if not isinstance(value,str) or len(value.strip())>500:raise ApiError(400,"Text answer must be at most 500 characters")
            value=value.strip()
            # Explicit deterministic rule; not an inference about a person's emotions.
            if corrections.HUMAN.search(value):esc=True
            value=corrections.normalize_answer(value)
        answers[current["id"]]=value;step+=1
        reply=("Thank you. "+q[step]["text"]) if step<len(q) else "Thank you for answering. You can optionally request follow-up, then finish."
        if transcript:turns.extend([{"role":"customer","text":str(value)},{"role":"agent","text":reply}])
    # Turn count independently bounds exchanges even without transcripts.
    c.execute("UPDATE conversations SET step=?,exchanges=exchanges+1,answers=?,turns=?,escalation=?,contact_optout=? WHERE id=?",(step,json.dumps(answers),json.dumps(turns),int(esc),int(optout),id))
    return {**output(c.execute("SELECT * FROM conversations WHERE id=?",(id,)).fetchone(),reply),"response_source":source}
def finish(c,slug,id,body,token):
    from app import ApiError,EMAIL
    c.execute("BEGIN IMMEDIATE");row=session(c,slug,id,token)
    q=json.loads(row["survey"]);answers=json.loads(row["answers"])
    if row["step"]!=len(q):raise ApiError(409,"Answer all questions first")
    followup=body.get("followup",False);email=body.get("email","")
    if type(followup) is not bool or not isinstance(email,str) or len(email)>254:raise ApiError(400,"Invalid contact options")
    email=email.strip()
    if followup and not EMAIL.fullmatch(email):raise ApiError(400,"Valid email required")
    if email and not followup:raise ApiError(400,"Contact consent required")
    if row["contact_optout"] and followup:raise ApiError(409,"This conversation has opted out of follow-up contact.")
    if followup and suppressed(c,slug,email):raise ApiError(409,"This contact is opted out; finish without providing contact details.")
    rating=next(answers[i["id"]] for i in q if i["kind"]=="rating")
    message="\n".join(i["text"]+" — "+str(answers[i["id"]]) for i in q if i["kind"]=="text")
    if row["escalation"]:message="[Human review required]\n"+message
    now=int(time.time());feedback=secrets.token_urlsafe(18)
    c.execute("""INSERT INTO feedback(id,project,rating,message,email,followup,consent_at,created_at,status,followup_state,due_at)
    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(feedback,slug,rating,message,email or None,int(followup),row["started"],now,"new","pending" if followup else "none",now+86400 if followup else None))
    revocation=secrets.token_urlsafe(32) if followup else None
    c.execute("UPDATE conversations SET state='finished',feedback_id=?,token_hash='',revocation_hash=? WHERE id=?",(feedback,token_hash(revocation) if revocation else None,id))
    return {"status":"received","id":feedback,"followup_queued":followup,"escalation_flag":bool(row["escalation"]),"transcript_saved":bool(row["transcript_consent"]),"revocation_token":revocation,"structured_facts":corrections.structured(answers)}
def revoke_contact(c,slug,id,body):
    from app import ApiError,audit
    c.execute("BEGIN IMMEDIATE")
    token=body.get("revocation_token","")
    row=c.execute("SELECT * FROM conversations WHERE project=? AND id=? AND state='finished'",(slug,id)).fetchone()
    if not isinstance(token,str) or len(token)>200:raise ApiError(401,"Invalid opt-out token")
    expected=(row["revocation_hash"] or "0"*64) if row else "0"*64
    if not row or not hmac.compare_digest(expected,token_hash(token)):raise ApiError(401,"Invalid opt-out token")
    item=c.execute("SELECT email FROM feedback WHERE project=? AND id=?",(slug,row["feedback_id"])).fetchone()
    if item and item["email"]:
        suppress(c,slug,item["email"]);audit(c,slug,"contact.opted-out",row["feedback_id"])
    c.execute("UPDATE conversations SET contact_optout=1 WHERE id=?",(id,))
    return {"status":"opted_out","followup_queued":False}
def transcribe(c,slug,id,token,audio,mime):
    from app import ApiError
    row=session(c,slug,id,token)
    if not row["speech_consent"]:raise ApiError(403,"Local microphone consent required")
    if not local_speech.enabled():raise ApiError(503,"No offline speech model configured; type your answer.")
    if local_speech.pcm_bytes(audio,mime) is None:raise ApiError(400,"Audio must be uncompressed 16 kHz mono 16-bit PCM WAV, at most 15 seconds")
    text=local_speech.transcribe(audio,mime)
    # Withdrawal during local inference must discard the result.
    session(c,slug,id,token)
    if text is None:raise ApiError(503,"Local speech recognition unavailable; type your answer.")
    return {"text":text,"source":"installed_local_whisper","review_before_submit":True}

def details(c,slug,feedback_id):
    from app import ApiError
    row=c.execute("SELECT * FROM conversations WHERE project=? AND feedback_id=? AND state='finished'",(slug,feedback_id)).fetchone()
    if not row:raise ApiError(404,"No linked conversation")
    return {"engine":"deterministic","questionnaire":json.loads(row["survey"]),"structured_answers":json.loads(row["answers"]),"structured_facts":corrections.structured(json.loads(row["answers"])),"contact_optout":bool(row["contact_optout"]),"transcript":json.loads(row["turns"]) if row["transcript_consent"] else None,"transcript_consent":bool(row["transcript_consent"]),"escalation_requested":bool(row["escalation"])}
