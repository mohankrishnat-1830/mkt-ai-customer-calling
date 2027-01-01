"""Security/retention regressions against a real loopback HTTP listener.
No real customer data, calls, provider accounts or external network.
"""
import csv,hashlib,hmac,http.client,io,json,os,re,sqlite3,subprocess,sys,tempfile,time,unittest,wave,threading
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import local_speech
BASE=Path(__file__).resolve().parent
class Pilot(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/"pilot.sqlite3"
        self.keys={}
        for project in ("alpha","beta"):
            self.keys[project]=self.cli("create-project",project,project).split(": ")[-1].strip()
        self.start()
    def cli(self,*args):
        return subprocess.check_output([sys.executable,str(BASE/"app.py"),"--db",str(self.db),*args],text=True).strip()
    def start(self,extra_env=None):
        self.proc=subprocess.Popen([sys.executable,str(BASE/"app.py"),"--db",str(self.db),"serve","--port","0"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env={**os.environ,**(extra_env or {})})
        line=self.proc.stdout.readline();self.url=re.search(r"http://[^\s]+",line)[0]
        self.port=int(self.url.rsplit(":",1)[1])
    def stop(self):
        if self.proc.poll() is None:self.proc.terminate();self.proc.wait(5)
        self.stdout_tail=self.proc.stdout.read();self.stderr=self.proc.stderr.read()
        self.proc.stdout.close();self.proc.stderr.close()
    def tearDown(self):
        self.stop();self.tmp.cleanup()
    def call(self,path,method="GET",body=None,key=None,token=None,extra=None,want=200,raw=None):
        headers={"Content-Type":"application/json",**(extra or {})}
        if key:headers["Authorization"]="Bearer "+key
        if token:headers["X-Conversation-Token"]=token
        req=Request(self.url+path,method=method,headers=headers,data=raw if raw is not None else (None if body is None else json.dumps(body).encode()))
        try:r=urlopen(req,timeout=5)
        except HTTPError as e:r=e
        with r:
            content=r.read();self.assertEqual(r.status,want,(path,content))
            self.assertEqual(r.headers["Cache-Control"],"no-store")
            return json.loads(content)
    def raw_http(self,method,path,headers,body=b""):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=5)
        conn.putrequest(method,path,skip_host=True);[conn.putheader(k,v) for k,v in headers];conn.endheaders(body)
        response=conn.getresponse();status=response.status;response.read();conn.close();return status
    def test_host_origin_framing_and_duplicate_json(self):
        self.call("/health",extra={"Host":"untrusted.invalid:"+str(self.port)},want=421)
        self.call("/api/projects/alpha/access",key=self.keys["alpha"],extra={"Origin":"http://untrusted.invalid"},want=403)
        self.call("/api/projects/alpha/access",key=self.keys["alpha"],extra={"Origin":"https://127.0.0.1:"+str(self.port)},want=403)
        self.call("/api/projects/alpha/access",key=self.keys["alpha"],extra={"Origin":self.url})
        path="/api/public/alpha/feedback"
        self.call(path,"POST",raw=b'{"rating":5,"consent":false,"consent":true}',want=400)
        self.call(path,"POST",raw=b'{"rating":NaN,"consent":true}',want=400)
        h="127.0.0.1:"+str(self.port)
        self.assertEqual(self.raw_http("GET","/health",[("Host",h),("Host",h)]),421)
        self.assertEqual(self.raw_http("POST",path,[("Host",h),("Content-Type","application/json"),("Content-Length","2"),("Content-Length","2")],b"{}"),400)
        self.assertEqual(self.raw_http("POST",path,[("Host",h),("Content-Type","application/json"),("Transfer-Encoding","chunked")],b"0\r\n\r\n"),400)
        self.call(path,"POST",{"rating":4,"consent":True},want=201)
    def test_restart_persistent_api_and_submission_quota(self):
        path="/api/public/alpha/feedback"
        for _ in range(12):self.call(path,"POST",{"rating":4,"consent":True},want=201)
        self.call(path,"POST",{"rating":4,"consent":True},want=429)
        with sqlite3.connect(self.db) as c:
            peer=c.execute("SELECT client_key FROM rate_log LIMIT 1").fetchone()[0]
            self.assertRegex(peer,r"^[0-9a-f]{64}$")
            secret=c.execute("SELECT value FROM service_settings WHERE name='rate_secret'").fetchone()[0]
            self.assertEqual(peer,hmac.new(bytes.fromhex(secret),b"127.0.0.1",hashlib.sha256).hexdigest())
        self.stop();self.start()
        self.call(path,"POST",{"rating":4,"consent":True},want=429)
        self.call("/api/public/beta/feedback","POST",{"rating":5,"consent":True},want=201)
        # Broad limiter is persisted and counts failed authentication attempts.
        if time.time()%60>57:time.sleep(3.1) # avoid a minute boundary in the deterministic limiter assertion
        with sqlite3.connect(self.db) as c:
            bucket=int(time.time())//60
            c.execute("INSERT OR REPLACE INTO request_limits VALUES(?,?,?)",(peer,bucket,239))
        self.call("/api/projects/alpha/access",key="not-valid",want=401)
        self.call("/api/projects/alpha/access",key=self.keys["alpha"],want=429)
        self.call("/health") # health is intentionally outside the broad API quota
    def test_turn_cap_after_natural_correction_and_idempotent_optout(self):
        base="/api/public/alpha/conversation"
        self.call("/api/projects/alpha/survey","PATCH",{"questions":[{"id":"rating","kind":"rating","text":"Rate"},{"id":"delivery","kind":"text","text":"Delivery?"},{"id":"other","kind":"text","text":"Other?"}],"guidance":"Contact team."},key=self.keys["alpha"])
        start=self.call(base,"POST",{"consent":True,"transcript_consent":True},want=201)
        t=start["session_token"];id=start["id"];turn=base+"/"+id+"/turn"
        self.call(turn,"POST",{"value":4},token=t);self.call(turn,"POST",{"value":"10 days late"},token=t)
        for _ in range(28):self.call(turn,"POST",{"value":"two days late, not ten"},token=t)
        self.call(turn,"POST",{"value":"two days late, not ten"},token=t,want=429)
        self.call(turn,"POST",{"action":"guide","text":"a"},token=t,want=429)
        self.call(turn,"POST",{"action":"optout"},token=t)
        for _ in range(3):self.call(turn,"POST",{"action":"optout"},token=t)
        self.call(turn,"POST",{"value":"Please improve tracking."},token=t)
        finished=self.call(base+"/"+id+"/finish","POST",{"followup":False},token=t)
        detail=self.call("/api/projects/alpha/conversation/"+finished["id"],key=self.keys["alpha"])
        self.assertEqual(detail["structured_facts"]["delivery_delay_days"],2)
        self.assertTrue(detail["contact_optout"])
        with sqlite3.connect(self.db) as c:
            exchanges,turns=c.execute("SELECT exchanges,turns FROM conversations WHERE id=?",(id,)).fetchone()
            self.assertEqual(exchanges,32);self.assertEqual(len(json.loads(turns)),65)
    def test_local_guidance_does_not_hold_writer_lock_or_overwrite_new_turn(self):
        entered=threading.Event();release=threading.Event()
        class ModelHandler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]));entered.set();release.wait(4)
                response=b'{"response":"Mock local guidance; no model called."}'
                self.send_response(200);self.send_header("Content-Length",str(len(response)));self.end_headers()
                try:self.wfile.write(response)
                except OSError:pass
        model=ThreadingHTTPServer(("127.0.0.1",0),ModelHandler)
        worker=threading.Thread(target=model.serve_forever,daemon=True);worker.start()
        self.stop();self.start({"CRM_OLLAMA_MODEL":"test-model","CRM_OLLAMA_PORT":str(model.server_port)})
        base="/api/public/alpha/conversation"
        try:
            start=self.call(base,"POST",{"consent":True,"model_consent":True},want=201)
            t=start["session_token"];turn=base+"/"+start["id"]+"/turn"
            with ThreadPoolExecutor(max_workers=2) as pool:
                waiting=pool.submit(self.call,turn,"POST",{"action":"guide","text":"How do I continue?"},token=t,want=409)
                self.assertTrue(entered.wait(2))
                try:
                    # This write must commit while inference remains deliberately blocked.
                    answered=pool.submit(self.call,turn,"POST",{"value":4},token=t)
                    self.assertEqual(answered.result(timeout=2)["step"],1)
                finally:release.set()
                self.assertIn("changed",waiting.result(timeout=5)["error"])
            self.assertEqual(self.call(turn,"POST",{"value":"Fine"},token=t)["step"],2)
        finally:
            release.set();model.shutdown();model.server_close();worker.join(5)
    def test_retention_delete_scope_and_redacted_logs(self):
        p="/api/public/alpha/feedback"
        email="synthetic@example.invalid";message="synthetic not real customer";key=self.keys["alpha"]
        a=self.call(p,"POST",{"rating":4,"consent":True,"followup":True,"email":email,"message":message},want=201)
        b=self.call("/api/public/beta/feedback","POST",{"rating":4,"consent":True,"message":"Other project"},want=201)
        base="/api/public/alpha/conversation"
        start=self.call(base,"POST",{"consent":True,"transcript_consent":True},want=201)
        # Expire unfinished customer data and age completed records to test explicit retention.
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE conversations SET expires=? WHERE id=?",(int(time.time())-2,start["id"]))
            c.execute("UPDATE feedback SET created_at=? WHERE id IN (?,?)",(int(time.time())-8*86400,a["id"],b["id"]))
        report=json.loads(self.cli("cleanup-expired"))
        self.assertEqual(report["unfinished_sessions_removed"],1)
        with sqlite3.connect(self.db) as c:self.assertIsNone(c.execute("SELECT id FROM conversations WHERE id=?",(start["id"],)).fetchone())
        dry=json.loads(self.cli("purge-feedback","alpha","--older-than-days","7"))
        self.assertEqual(dry,{"dry_run":True,"eligible_feedback":1})
        self.assertEqual(self.call("/api/projects/alpha/stats",key=key)["total"],1)
        self.call(p+"/"+a["id"]+"/revoke-contact","POST",{"revocation_token":a["revocation_token"]})
        listed=json.loads(self.cli("list-projects"))
        self.assertEqual([item["slug"] for item in listed],["alpha","beta"])
        self.assertNotIn(key,json.dumps(listed));self.assertNotIn("key_hash",json.dumps(listed))
        result=json.loads(self.cli("purge-feedback","alpha","--older-than-days","7","--confirm","PURGE alpha"))
        self.assertEqual(result,{"dry_run":False,"deleted_feedback":1})
        self.assertEqual(self.call("/api/projects/alpha/stats",key=key)["total"],0)
        self.assertEqual(self.call("/api/projects/beta/stats",key=self.keys["beta"])["total"],1)
        self.call(p,"POST",{"rating":4,"consent":True,"followup":True,"email":email},want=409)
        with sqlite3.connect(self.db) as c:
            self.assertIsNone(c.execute("SELECT * FROM contact_revoke_tokens WHERE feedback_id=?",(a["id"],)).fetchone())
            audit=json.dumps(c.execute("SELECT operation,target FROM admin_audit").fetchall())
            self.assertNotIn(email,audit);self.assertNotIn(message,audit);self.assertNotIn(key,audit)
        self.stop()
        self.assertNotIn(email,self.stderr+self.stdout_tail);self.assertNotIn(message,self.stderr+self.stdout_tail);self.assertNotIn(key,self.stderr+self.stdout_tail)
        self.start()
class PCMTest(unittest.TestCase):
    def wav(self,rate=16000,channels=1,width=2,frames=100):
        f=io.BytesIO()
        with wave.open(f,"wb") as w:w.setnchannels(channels);w.setsampwidth(width);w.setframerate(rate);w.writeframes(b"\0"*(frames*channels*width))
        return f.getvalue()
    def test_pcm_audio_guard(self):
        good=self.wav()
        self.assertEqual(len(local_speech.pcm_bytes(good,"audio/wav")),200)
        self.assertIsNone(local_speech.pcm_bytes(good,"audio/webm"))
        self.assertIsNone(local_speech.pcm_bytes(self.wav(rate=48000),"audio/wav"))
        self.assertIsNone(local_speech.pcm_bytes(self.wav(channels=2),"audio/wav"))
        self.assertIsNone(local_speech.pcm_bytes(self.wav(width=1),"audio/wav"))
        self.assertIsNone(local_speech.pcm_bytes(self.wav(frames=240001),"audio/wav"))
        self.assertIsNone(local_speech.pcm_bytes(good[:-8],"audio/wav"))
        self.assertIsNone(local_speech.pcm_bytes(b"RIFF"+b"x"*20,"audio/wav"))
if __name__=="__main__":unittest.main()
