from __future__ import annotations
import argparse
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import sys
import conversation

if __name__ == "__main__": sys.modules["app"] = sys.modules[__name__]
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote

BASE = Path(__file__).resolve().parent
DB = Path(os.environ.get("CRM_DB", str(BASE / "crm.sqlite3")))
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")
EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{1,63}$")
STATES = {"new", "reviewed", "resolved"}
MAX_BODY = 12_000
RATE_LIMIT = 12
RATE_WINDOW = 900

class ApiError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message

def hashkey(key):
    return hashlib.sha256(key.encode()).hexdigest()

def init():
    DB.parent.mkdir(parents=True, exist_ok=True)
    # The DB contains volunteered customer information. Restrict its filesystem permissions.
    if not DB.exists():
        fd = os.open(DB, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    os.chmod(DB, 0o600)
    with sqlite3.connect(DB) as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS projects (slug TEXT PRIMARY KEY, name TEXT NOT NULL, key_hash TEXT NOT NULL, key_active INTEGER NOT NULL DEFAULT 1, key_changed_at INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS feedback (
          id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(slug), rating INTEGER NOT NULL,
          message TEXT NOT NULL, email TEXT, followup INTEGER NOT NULL DEFAULT 0,
          consent_at INTEGER NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'new',
          followup_state TEXT NOT NULL DEFAULT 'none', due_at INTEGER,
          CHECK(rating BETWEEN 1 AND 5), CHECK(followup IN (0,1)),
          CHECK(status IN ('new','reviewed','resolved')), CHECK(followup_state IN ('none','pending','done','cancelled'))
        );
        CREATE INDEX IF NOT EXISTS feedback_project ON feedback(project,created_at);
        CREATE TABLE IF NOT EXISTS rate_log (project TEXT NOT NULL, client_key TEXT NOT NULL, created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS rate_lookup ON rate_log(project,client_key,created);
        CREATE TABLE IF NOT EXISTS admin_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL REFERENCES projects(slug),
          operation TEXT NOT NULL, target TEXT, at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS audit_project ON admin_audit(project,at);
        CREATE TABLE IF NOT EXISTS contact_revoke_tokens (
          feedback_id TEXT PRIMARY KEY REFERENCES feedback(id) ON DELETE CASCADE,
          project TEXT NOT NULL REFERENCES projects(slug), token_hash TEXT NOT NULL
        );
        """)
        cols={r[1] for r in c.execute("PRAGMA table_info(projects)")}
        if "key_active" not in cols:c.execute("ALTER TABLE projects ADD COLUMN key_active INTEGER NOT NULL DEFAULT 1")
        if "key_changed_at" not in cols:c.execute("ALTER TABLE projects ADD COLUMN key_changed_at INTEGER NOT NULL DEFAULT 0")
        conversation.setup(c)
@contextmanager
def db():
    c=sqlite3.connect(DB, timeout=10)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
def create_project(slug, name):
    if not SLUG.fullmatch(slug) or not (1<=len(name)<=80):
        raise ValueError("Use 2–50 lowercase letters/digits/hyphens, and a name of at most 80 chars.")
    key="cf_" + secrets.token_urlsafe(32)
    with db() as c:
        c.execute("INSERT INTO projects(slug,name,key_hash,key_changed_at) VALUES(?,?,?,?)",(slug,name,hashkey(key),int(time.time())))
        audit(c,slug,"project.created")
    return key
def project(c, slug):
    row=c.execute("SELECT slug,name,key_hash FROM projects WHERE slug=?",(slug,)).fetchone()
    if row is None:
        raise ApiError(404,"Project not found")
    return row
def auth(c,slug,header):
    # Unauthenticated requests cannot use the authenticated namespace to enumerate slugs.
    if not header.startswith("Bearer ") or len(header)>200:
        raise ApiError(401,"Project API key required")
    p=c.execute("SELECT slug,name,key_hash,key_active,key_changed_at FROM projects WHERE slug=?",(slug,)).fetchone()
    stored = p["key_hash"] if p else "0"*64
    supplied = hashkey(header.removeprefix("Bearer "))
    if not hmac.compare_digest(stored, supplied) or not p or not p["key_active"]:
        raise ApiError(401,"Invalid project credentials")
    return p
def audit(c,slug,operation,target=None):
    # Administrative events only; never include contact addresses, raw keys, transcripts or payloads.
    c.execute("INSERT INTO admin_audit(project,operation,target,at) VALUES(?,?,?,?)",(slug,operation,target,int(time.time())))
def change_key(c,slug,operation):
    key="cf_"+secrets.token_urlsafe(32)
    active=operation=="rotate"
    if not c.execute("UPDATE projects SET key_hash=?,key_active=?,key_changed_at=? WHERE slug=?",(hashkey(key),int(active),int(time.time()),slug)).rowcount:
        raise ApiError(404,"Project not found")
    audit(c,slug,"key.rotated" if active else "key.revoked")
    return {"active":active,**({"api_key":key} if active else {})}
def access(c,p):
    return {"slug":p["slug"],"name":p["name"],"key_active":bool(p["key_active"]),"key_changed_at":p["key_changed_at"] or None,
            "key_scope":"project-admin","public_feedback_active":True,"automatic_outreach":False,
            "local_model_configured":conversation.local_model.enabled(),"local_speech_configured":conversation.local_speech.enabled()}
def require_text(value, max_len, name):
    if not isinstance(value,str):
        raise ApiError(400,name+" must be text")
    value=value.strip()
    if len(value)>max_len:
        raise ApiError(400,name+" too long")
    return value
def submit(c, slug, body, client_key):
    p=project(c,slug)
    if type(body.get("rating")) is not int or not 1<=body["rating"]<=5:
        raise ApiError(400,"Rating must be an integer from 1 to 5")
    if body.get("consent") is not True:
        raise ApiError(400,"Explicit feedback storage consent is required")
    message=require_text(body.get("message",""),2000,"Message")
    followup=body.get("followup",False)
    if type(followup) is not bool:
        raise ApiError(400,"Follow-up consent must be boolean")
    email=require_text(body.get("email",""),254,"Email")
    if followup and not EMAIL.fullmatch(email):
        raise ApiError(400,"A valid email is required when requesting follow-up")
    if email and not followup:
        raise ApiError(400,"Contact details may only be provided with follow-up consent")
    now=int(time.time())
    c.execute("BEGIN IMMEDIATE")
    if followup and conversation.suppressed(c,slug,email):raise ApiError(409,"This contact is opted out; submit anonymously without requesting contact.")
    c.execute("DELETE FROM rate_log WHERE created < ?",(now-RATE_WINDOW,))
    count=c.execute("SELECT COUNT(*) FROM rate_log WHERE project=? AND client_key=? AND created>=?",(slug,client_key,now-RATE_WINDOW)).fetchone()[0]
    if count>=RATE_LIMIT:
        raise ApiError(429,"Please wait before submitting again")
    c.execute("INSERT INTO rate_log VALUES(?,?,?)",(slug,client_key,now))
    item_id=secrets.token_urlsafe(18)
    # Queue tasks only when both explicit contact consent and a usable address are present.
    c.execute("""INSERT INTO feedback
        (id,project,rating,message,email,followup,consent_at,created_at,status,followup_state,due_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (item_id,p["slug"],body["rating"],message,email or None,int(followup),now,now,
         "new","pending" if followup else "none",now+86400 if followup else None))
    revoke_token=secrets.token_urlsafe(32) if followup else None
    if revoke_token:c.execute("INSERT INTO contact_revoke_tokens VALUES(?,?,?)",(item_id,slug,hashkey(revoke_token)))
    return {"id":item_id,"status":"received","followup_queued":followup,"revocation_token":revoke_token}
def revoke_direct(c,slug,feedback_id,body):
    c.execute("BEGIN IMMEDIATE")
    token=body.get("revocation_token","")
    row=c.execute("SELECT t.token_hash,f.email FROM contact_revoke_tokens t JOIN feedback f ON t.feedback_id=f.id WHERE t.project=? AND f.project=? AND f.id=?",(slug,slug,feedback_id)).fetchone()
    if not isinstance(token,str) or len(token)>200:raise ApiError(401,"Invalid opt-out token")
    expected=row["token_hash"] if row else "0"*64
    if not hmac.compare_digest(expected,hashkey(token)) or not row:raise ApiError(401,"Invalid opt-out token")
    if row["email"]:
        conversation.suppress(c,slug,row["email"])
        audit(c,slug,"contact.opted-out",feedback_id)
    return {"status":"opted_out","followup_queued":False}
def rows(c,slug,queue=False):
    sql="SELECT * FROM feedback WHERE project=?"
    if queue: sql+=" AND followup_state='pending'"
    sql+=" ORDER BY "+("due_at ASC,created_at ASC" if queue else "created_at DESC")+",id LIMIT 1000"
    return [dict(r) for r in c.execute(sql,(slug,))]
def csvsafe(value):
    if value is None:return ""
    if isinstance(value,str):
        # Spreadsheet formula injection via leading spaces/control characters too.
        checked=value.lstrip(" \t\r\n\v\f\ufeff")
        if value.startswith(("\t","\r","\n")) or checked.startswith(("=","+","-","@")):
            return "'"+value
    return value
def export(c,slug):
    buf=io.StringIO()
    fields=["id","rating","message","email","followup","created_at","consent_at","status","followup_state","due_at"]
    w=csv.writer(buf,lineterminator="\r\n")
    w.writerow(fields)
    for item in rows(c,slug):
        w.writerow([csvsafe(item[k]) for k in fields])
    return buf.getvalue().encode("utf-8-sig")
def stats(c,slug):
    r=c.execute("""SELECT COUNT(*) AS total, COALESCE(AVG(rating),0) AS average,
        COALESCE(SUM(status='new'),0) AS new, COALESCE(SUM(status='reviewed'),0) AS reviewed,
        COALESCE(SUM(status='resolved'),0) AS resolved,
        COALESCE(SUM(followup_state='pending'),0) AS pending,
        COALESCE(SUM(followup_state='pending' AND due_at<?),0) AS overdue
        FROM feedback WHERE project=?""",(int(time.time()),slug)).fetchone()
    result=dict(r);result["average"]=round(result["average"],2)
    result["human_review"]=c.execute("""SELECT COUNT(*) FROM conversations co JOIN feedback f ON co.feedback_id=f.id WHERE co.project=? AND co.escalation=1 AND f.status!='resolved'""",(slug,)).fetchone()[0]
    usage=c.execute("""SELECT COUNT(*) AS total_sessions, COALESCE(SUM(state='finished'),0) AS completed_sessions,
      COALESCE(SUM(state='active' AND expires>=?),0) AS active_sessions,
      COALESCE(SUM(state='finished' AND transcript_consent=1),0) AS consented_transcripts,
      COALESCE(SUM(speech_requests),0) AS retained_session_speech_requests
      FROM conversations WHERE project=?""",(int(time.time()),slug)).fetchone()
    result["usage"]=dict(usage)
    result["usage"]["suppressed_contacts"]=c.execute("SELECT COUNT(*) FROM suppression WHERE project=?",(slug,)).fetchone()[0]
    result["ratings"]={str(i):0 for i in range(1,6)}
    for n,count in c.execute("SELECT rating,COUNT(*) FROM feedback WHERE project=? GROUP BY rating",(slug,)):
        result["ratings"][str(n)]=count
    return result
def change(c,slug,item_id,body):
    item=c.execute("SELECT * FROM feedback WHERE project=? AND id=?",(slug,item_id)).fetchone()
    if not item: raise ApiError(404,"Feedback not found")
    status=body.get("status",item["status"])
    followup_state=body.get("followup_state",item["followup_state"])
    if not isinstance(status,str) or status not in STATES:
        raise ApiError(400,"Invalid status")
    if not isinstance(followup_state,str) or followup_state not in {"pending","done","cancelled","none"}:
        raise ApiError(400,"Invalid follow-up state")
    if not item["followup"] and followup_state!=item["followup_state"]:
        raise ApiError(400,"No follow-up consent")
    if item["followup"] and followup_state=="none":
        raise ApiError(400,"Use cancelled instead")
    if item["followup_state"] in {"cancelled","done"} and followup_state!=item["followup_state"]:
        raise ApiError(400,"Closed follow-up cannot be reopened")
    c.execute("UPDATE feedback SET status=?,followup_state=? WHERE project=? AND id=?",(status,followup_state,slug,item_id))
    if status!=item["status"]:audit(c,slug,"feedback."+status,item_id)
    if followup_state!=item["followup_state"]:audit(c,slug,"followup."+followup_state,item_id)
    return {"id":item_id,"status":status,"followup_state":followup_state}

# Ephemeral privacy-preserving throttle salt. Persistent feedback is independent of this salt.
RATE_SALT = secrets.token_bytes(32)
class Handler(BaseHTTPRequestHandler):
    server_version="FeedbackCRM/0.3"
    sys_version=""
    def log_message(self,*args):pass # Never put URLs, credentials or customer content into access logs.
    def reply(self,status,data,content_type="application/json; charset=utf-8",extra=None):
        if isinstance(data,(dict,list)):data=json.dumps(data,ensure_ascii=False).encode()
        if isinstance(data,str):data=data.encode()
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers()
        if self.command!="HEAD":self.wfile.write(data)
    def read_json(self):
        if self.headers.get("Content-Type","").split(";")[0].strip()!="application/json":
            raise ApiError(415,"Content-Type must be application/json")
        try: n=int(self.headers.get("Content-Length","0"))
        except ValueError: raise ApiError(400,"Invalid length")
        if not 1<=n<=MAX_BODY:
            raise ApiError(413,"Request body missing or too large")
        try: b=json.loads(self.rfile.read(n))
        except (ValueError,UnicodeError):raise ApiError(400,"Invalid JSON")
        if not isinstance(b,dict):raise ApiError(400,"JSON object required")
        return b
    def do_GET(self):self.dispatch()
    def do_POST(self):self.dispatch()
    def do_PATCH(self):self.dispatch()
    def do_DELETE(self):self.dispatch()
    def dispatch(self):
        try:self.route()
        except ApiError as e:self.reply(e.status,{"error":e.message})
        except (sqlite3.Error, OSError):
            self.reply(503,{"error":"Service temporarily unavailable"})
    def route(self):
        path=urlparse(self.path).path
        method=self.command
        if method=="GET" and path=="/health":
            return self.reply(200,{"status":"ok","mode":"local","automatic_outreach":False})
        if method=="GET" and path in ["/","/style.css","/app.js","/conversation.js"]:
            f={"/":"index.html","/style.css":"style.css","/app.js":"app.js","/conversation.js":"conversation.js"}[path]
            typ={"index.html":"text/html","style.css":"text/css","app.js":"text/javascript","conversation.js":"text/javascript"}[f]
            return self.reply(200,(BASE/f).read_bytes(),typ+"; charset=utf-8")
        m=re.fullmatch(r"/(?:f|talk)/([a-z0-9-]{2,50})",path)
        if method=="GET" and m:
            with db() as c:project(c,m[1])
            return self.reply(200,(BASE/"index.html").read_bytes(),"text/html; charset=utf-8")
        m=re.fullmatch(r"/api/public/([a-z0-9-]{2,50})(/feedback)?",path)
        if m:
            slug=m[1]
            with db() as c:
                if method=="GET" and not m[2]:
                    p=project(c,slug)
                    return self.reply(200,{"slug":p["slug"],"name":p["name"]})
                if method=="POST" and m[2]:
                    header=self.headers.get("Origin")
                    # Browser-origin requests must match the server's Host; app clients omit Origin.
                    if header and urlparse(header).netloc!=self.headers.get("Host"):
                        raise ApiError(403,"Cross-origin browser request rejected")
                    body=self.read_json()
                    ck=hmac.new(RATE_SALT,self.client_address[0].encode(),hashlib.sha256).hexdigest()
                    result=submit(c,slug,body,ck)
                    c.commit()
                    return self.reply(201,result)
        m=re.fullmatch(r"/api/public/([a-z0-9-]{2,50})/feedback/([A-Za-z0-9_-]{20,40})/revoke-contact",path)
        if m and method=="POST":
            origin=self.headers.get("Origin")
            if origin and urlparse(origin).netloc!=self.headers.get("Host"):raise ApiError(403,"Cross-origin browser request rejected")
            body=self.read_json()
            with db() as c:
                result=revoke_direct(c,m[1],m[2],body);c.commit();return self.reply(200,result)
        m=re.fullmatch(r"/api/public/([a-z0-9-]{2,50})/conversation(?:/([A-Za-z0-9_-]{20,40})/(turn|finish|revoke-contact|transcribe))?",path)
        if m and method=="POST":
            slug,item,operation=m.groups()
            origin=self.headers.get("Origin")
            if origin and urlparse(origin).netloc!=self.headers.get("Host"):raise ApiError(403,"Cross-origin browser request rejected")
            with db() as c:
                if operation=="transcribe":
                    token=self.headers.get("X-Conversation-Token","")
                    # Check scope and explicit consent before reading potentially sensitive audio.
                    row=conversation.session(c,slug,item,token)
                    if not row["speech_consent"]:raise ApiError(403,"Local microphone consent required")
                    if not conversation.local_speech.enabled():raise ApiError(503,"Offline speech model not configured; type your answer")
                    mime=self.headers.get("Content-Type","")
                    if mime.split(";",1)[0] not in ("audio/webm","audio/ogg","audio/wav","audio/mp4"):raise ApiError(415,"Unsupported audio format")
                    try:n=int(self.headers.get("Content-Length","0"))
                    except ValueError:raise ApiError(400,"Invalid length")
                    if not 1<=n<=8_000_000:raise ApiError(413,"Local audio clip too large")
                    c.execute("BEGIN IMMEDIATE")
                    if not c.execute("UPDATE conversations SET speech_requests=speech_requests+1 WHERE id=? AND speech_requests<20 AND state='active'",(item,)).rowcount:raise ApiError(429,"Speech request limit reached")
                    c.commit()
                    audio=self.rfile.read(n)
                    result=conversation.transcribe(c,slug,item,token,audio,mime)
                    return self.reply(200,result)
                body=self.read_json()
                if operation=="revoke-contact":
                    result=conversation.revoke_contact(c,slug,item,body);c.commit();return self.reply(200,result)
                if not operation:
                    ck=hmac.new(RATE_SALT,self.client_address[0].encode(),hashlib.sha256).hexdigest()
                    result=conversation.start(c,slug,body,ck);c.commit();return self.reply(201,result)
                token=self.headers.get("X-Conversation-Token","")
                result=(conversation.turn if operation=="turn" else conversation.finish)(c,slug,item,body,token)
                c.commit();return self.reply(200,result)
        m=re.fullmatch(r"/api/projects/([a-z0-9-]{2,50})/(access|audit|keys/(rotate|revoke))",path)
        if m:
            slug,resource,operation=m.groups()
            with db() as c:
                if method=="POST":c.execute("BEGIN IMMEDIATE")
                p=auth(c,slug,self.headers.get("Authorization",""))
                if resource=="access" and method=="GET":return self.reply(200,access(c,p))
                if resource=="audit" and method=="GET":
                    events=[dict(r) for r in c.execute("SELECT operation,target,at FROM admin_audit WHERE project=? ORDER BY id DESC LIMIT 100",(slug,))]
                    return self.reply(200,events)
                if method=="POST" and operation:
                    body=self.read_json()
                    if body.get("confirmation")!=operation+" "+slug:raise ApiError(400,"Explicit confirmation required")
                    result=change_key(c,slug,operation);c.commit();return self.reply(200,result)
        m=re.fullmatch(r"/api/projects/([a-z0-9-]{2,50})/(survey|conversation/([A-Za-z0-9_-]{20,40}))",path)
        if m:
            slug,resource,feedback_id=m.groups()
            with db() as c:
                if method=="PATCH":c.execute("BEGIN IMMEDIATE")
                auth(c,slug,self.headers.get("Authorization",""))
                if resource=="survey":
                    if method=="GET":return self.reply(200,conversation.config(c,slug))
                    if method=="PATCH":
                        result=conversation.configure(c,slug,self.read_json());audit(c,slug,"survey.updated");c.commit();return self.reply(200,result)
                elif method=="GET":return self.reply(200,conversation.details(c,slug,feedback_id))
        m=re.fullmatch(r"/api/projects/([a-z0-9-]{2,50})/(stats|feedback|queue|export|feedback/([A-Za-z0-9_-]{20,40}))",path)
        if m:
            slug,resource,item_id=m.groups()
            with db() as c:
                if method in {"PATCH","DELETE"}:c.execute("BEGIN IMMEDIATE")
                auth(c,slug,self.headers.get("Authorization",""))
                if method=="GET":
                    if resource=="stats":return self.reply(200,stats(c,slug))
                    if resource in {"feedback","queue"}:return self.reply(200,rows(c,slug,resource=="queue"))
                    if resource=="export":return self.reply(200,export(c,slug),"text/csv; charset=utf-8",{"Content-Disposition":'attachment; filename="feedback.csv"'})
                if method=="PATCH" and item_id:
                    # Serialize changes so a concurrent request cannot revive a cancelled contact.
                    result=change(c,slug,item_id,self.read_json());c.commit();return self.reply(200,result)
                if method=="DELETE" and item_id:
                    result=c.execute("DELETE FROM feedback WHERE project=? AND id=?",(slug,item_id))
                    if not result.rowcount:raise ApiError(404,"Feedback not found")
                    audit(c,slug,"feedback.deleted",item_id);c.commit();return self.reply(200,{"deleted":True})
        raise ApiError(404,"Not found")
def main():
    global DB
    p=argparse.ArgumentParser(description="Local Customer Feedback CRM")
    p.add_argument("--db",type=Path,default=DB)
    sub=p.add_subparsers(dest="cmd",required=True)
    proj=sub.add_parser("create-project");proj.add_argument("slug");proj.add_argument("name")
    run=sub.add_parser("serve");run.add_argument("--port",type=int,default=8080)
    rotate=sub.add_parser("rotate-key");rotate.add_argument("slug")
    revoke=sub.add_parser("revoke-key");revoke.add_argument("slug")
    a=p.parse_args();DB=a.db;init()
    if a.cmd=="create-project":
        try:print("Project API key (save privately; shown once): "+create_project(a.slug,a.name))
        except (ValueError,sqlite3.IntegrityError) as e:p.error(str(e))
    elif a.cmd in {"rotate-key","revoke-key"}:
        try:
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                result=change_key(c,a.slug,"rotate" if a.cmd=="rotate-key" else "revoke")
            print("New project API key (save privately): "+result["api_key"] if result["active"] else "Project API key revoked.")
        except ApiError as e:p.error(e.message)
    else:
        # Deliberate local default. Exposing this development server publicly is unsupported.
        server=ThreadingHTTPServer(("127.0.0.1",a.port),Handler)
        print("Local Feedback CRM at http://127.0.0.1:"+str(server.server_port),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:server.server_close()
if __name__=="__main__":main()
