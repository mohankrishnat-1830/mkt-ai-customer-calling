"""HTTP acceptance and security checks; all addresses/data fictitious."""
import csv,io,json,os,re,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
BASE=Path(__file__).resolve().parent

class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.db=Path(cls.tmp.name)/"test.sqlite3"
        def create(slug):
            return subprocess.check_output([sys.executable,str(BASE/"app.py"),"--db",str(cls.db),"create-project",slug,slug],text=True).split(": ")[-1].strip()
        cls.a=create("alpha");cls.b=create("beta");cls.g=create("gamma");cls.d=create("delta");cls.e=create("epsilon");cls.z=create("zeta")
        cls.proc=subprocess.Popen([sys.executable,str(BASE/"app.py"),"--db",str(cls.db),"serve","--port","0"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        line=cls.proc.stdout.readline();cls.url=re.search(r"http://[^\s]+",line)[0]
    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate();cls.proc.wait(5);cls.proc.stdout.close();cls.proc.stderr.close();cls.tmp.cleanup()
    def call(self,path,method="GET",body=None,key=None,session=None,extra=None,want=200):
        headers={"Content-Type":"application/json",**(extra or {})}
        if key:headers["Authorization"]="Bearer "+key
        if session:headers["X-Conversation-Token"]=session
        req=Request(self.url+path,method=method,headers=headers,data=None if body is None else json.dumps(body).encode())
        try:r=urlopen(req,timeout=5)
        except HTTPError as e:r=e
        with r:
            raw=r.read();self.assertEqual(r.status,want,(path,raw))
            return json.loads(raw) if "application/json" in r.headers.get("Content-Type","") else raw.decode("utf-8-sig")
    def test_a_health_and_pages(self):
        self.assertFalse(self.call("/health")["automatic_outreach"])
        self.assertIn("PulseDesk",self.call("/"))
        self.assertIn("Guided customer conversation",self.call("/talk/alpha"))
        self.assertIn("speechSynthesis",self.call("/conversation.js"))
        self.assertEqual(self.call("/api/public/alpha")["slug"],"alpha")
    def test_b_consent_validation_and_csv(self):
        p="/api/public/alpha/feedback"
        self.call(p,"POST",{"rating":5},want=400)
        self.call(p,"POST",{"rating":True,"consent":True},want=400)
        self.call(p,"POST",{"rating":5,"consent":True,"email":"test@example.invalid"},want=400)
        self.call(p,"POST",{"rating":5,"consent":True,"followup":True},want=400)
        self.call(p,"POST",{"rating":5,"consent":True},extra={"Origin":"https://untrusted.invalid"},want=403)
        result=self.call(p,"POST",{"rating":4,"consent":True,"message":"  =1+2","followup":True,"email":"tester@example.invalid"},want=201)
        id=result["id"];self.assertTrue(result["followup_queued"])
        self.call("/api/projects/alpha/feedback",key=self.b,want=401)
        self.call("/api/projects/alpha/feedback",want=401)
        self.assertEqual(self.call("/api/projects/alpha/queue",key=self.a)[0]["id"],id)
        self.assertEqual(self.call("/api/projects/beta/feedback",key=self.b),[])
        self.call("/api/projects/beta/feedback/"+id,"PATCH",{"status":"resolved"},key=self.b,want=404)
        report=self.call("/api/projects/alpha/export",key=self.a)
        self.assertEqual(list(csv.DictReader(io.StringIO(report)))[0]["message"],"'=1+2")
        self.call("/api/projects/alpha/feedback/"+id,"PATCH",{"followup_state":"cancelled"},key=self.a)
        self.call("/api/projects/alpha/feedback/"+id,"PATCH",{"followup_state":"pending"},key=self.a,want=400)
        self.assertEqual(self.call("/api/projects/alpha/queue",key=self.a),[])
        self.call("/api/projects/alpha/feedback/"+id,"DELETE",key=self.a)
    def test_c_conversation_configuration_consent_and_tenant(self):
        p="/api/projects/alpha/survey"
        self.call(p,"PATCH",{"questions":[]},key=self.a,want=400)
        q=[{"id":"rating","kind":"rating","text":"Rate us 1 to 5"},{"id":"comments","kind":"text","text":"What should improve?"}]
        self.call(p,"PATCH",{"questions":q,"guidance":"Wait for a team member."},key=self.b,want=401)
        self.call(p,"PATCH",{"questions":q,"guidance":"Wait for a team member."},key=self.a)
        self.assertEqual(self.call(p,key=self.a)["questions"],q)
        self.assertNotEqual(self.call("/api/projects/beta/survey",key=self.b)["questions"],q)
        base="/api/public/alpha/conversation"
        self.call(base,"POST",{"transcript_consent":True},want=400)
        start=self.call(base,"POST",{"consent":True,"transcript_consent":True},want=201)
        self.assertIn("scripted",start["disclosure"])
        id,token=start["id"],start["session_token"];turn=base+"/"+id+"/turn";finish=base+"/"+id+"/finish"
        self.call(turn,"POST",{"value":5},session="wrong",want=401)
        self.call("/api/public/beta/conversation/"+id+"/turn","POST",{"value":5},session=token,want=401)
        self.call(finish,"POST",{},session=token,want=409)
        self.call(turn,"POST",{"value":9},session=token,want=400)
        self.assertIn("Wait for a team member",self.call(turn,"POST",{"action":"guide","text":"Help"},session=token)["reply"])
        self.assertTrue(self.call(turn,"POST",{"value":2},session=token)["escalation_requested"])
        self.call(turn,"POST",{"value":"Improve delivery"},session=token)
        self.call(finish,"POST",{"email":"test@example.invalid"},session=token,want=400)
        result=self.call(finish,"POST",{"followup":True,"email":"test@example.invalid"},session=token)
        fid=result["id"];self.assertTrue(result["escalation_flag"]);self.assertTrue(result["followup_queued"])
        self.call(finish,"POST",{},session=token,want=401)
        detail=self.call("/api/projects/alpha/conversation/"+fid,key=self.a)
        self.assertEqual(detail["structured_answers"],{"rating":2,"comments":"Improve delivery"})
        self.assertTrue(detail["transcript"]);self.assertEqual(detail["engine"],"deterministic")
        self.call("/api/projects/beta/conversation/"+fid,key=self.b,want=404)
        self.assertEqual(self.call("/api/projects/alpha/stats",key=self.a)["pending"],1)
        self.call("/api/projects/alpha/feedback/"+fid,"DELETE",key=self.a)
        self.call("/api/projects/alpha/conversation/"+fid,key=self.a,want=404)
    def test_d_no_transcript_withdraw(self):
        base="/api/public/alpha/conversation"
        start=self.call(base,"POST",{"consent":True},want=201)
        t=start["session_token"];id=start["id"];turn=base+"/"+id+"/turn"
        self.call(turn,"POST",{"value":5},session=t)
        self.assertEqual(self.call(turn,"POST",{"action":"withdraw"},session=t)["state"],"withdrawn")
        self.call(turn,"POST",{"action":"guide"},session=t,want=401)
        start=self.call(base,"POST",{"consent":True},want=201)
        t=start["session_token"];id=start["id"];turn=base+"/"+id+"/turn"
        self.call(turn,"POST",{"value":5},session=t)
        self.call(turn,"POST",{"action":"escalate"},session=t)
        self.call(turn,"POST",{"value":"Good"},session=t)
        result=self.call(base+"/"+id+"/finish","POST",{"followup":False},session=t)
        detail=self.call("/api/projects/alpha/conversation/"+result["id"],key=self.a)
        self.assertIsNone(detail["transcript"]);self.assertTrue(detail["escalation_requested"]);self.assertFalse(result["followup_queued"])
    def test_e_rate_limit(self):
        p="/api/public/beta/feedback"
        for _ in range(12):self.call(p,"POST",{"rating":5,"consent":True},want=201)
        self.call(p,"POST",{"rating":5,"consent":True},want=429)
    def test_f_key_rotation(self):
        new=subprocess.check_output([sys.executable,str(BASE/"app.py"),"--db",str(self.db),"rotate-key","alpha"],text=True).split(": ")[-1].strip()
        self.call("/api/projects/alpha/stats",key=self.a,want=401)
        self.assertGreaterEqual(self.call("/api/projects/alpha/stats",key=new)["total"],1)

    def test_g_kannada_english_correction_and_contact_optout(self):
        slug="gamma";key=self.g
        self.call("/api/projects/"+slug+"/survey","PATCH",{"questions":[
            {"id":"rating","kind":"rating","text":"Rate 1–5"},
            {"id":"delivery","kind":"text","text":"How was delivery?"},
            {"id":"other","kind":"text","text":"Anything else?"}],"guidance":"Ask our support team."},key=key)
        base="/api/public/"+slug+"/conversation"
        start=self.call(base,"POST",{"consent":True,"transcript_consent":True},want=201)
        cid,t=start["id"],start["session_token"];turn=base+"/"+cid+"/turn";finish=base+"/"+cid+"/finish"
        self.call(turn,"POST",{"value":2},session=t)
        old=self.call(turn,"POST",{"value":"Delivery was ten days late. Packaging damaged."},session=t)
        self.assertEqual(old["structured_facts"]["delivery_delay_days"],10)
        corrected=self.call(turn,"POST",{"value":"ಎರಡು ದಿನ late, ಹತ್ತು ಅಲ್ಲ"},session=t)
        self.assertEqual(corrected["step"],2) # correction does NOT consume next question
        self.assertEqual(corrected["structured_facts"]["delivery_delay_days"],2)
        self.assertIn("Corrected",corrected["reply"])
        self.call(turn,"POST",{"value":"two days late, not ten"},session=t)
        self.call(turn,"POST",{"action":"escalate"},session=t)
        self.call(turn,"POST",{"value":"Please improve tracking"},session=t)
        result=self.call(finish,"POST",{"followup":True,"email":"suppression@example.invalid"},session=t)
        self.assertTrue(result["followup_queued"])
        self.assertEqual(result["structured_facts"]["delivery_delay_days"],2)
        fid=result["id"];detail=self.call("/api/projects/"+slug+"/conversation/"+fid,key=key)
        self.assertEqual(detail["structured_answers"]["delivery"],"Delivery was 2 days late. Packaging damaged.")
        self.assertEqual(detail["structured_facts"]["delivery_delay_days"],2)
        self.assertTrue(detail["escalation_requested"])
        self.assertTrue(any("ten days late" in x["text"] for x in detail["transcript"])) # preserved audit only with consent
        record=self.call("/api/projects/"+slug+"/feedback",key=key)[0]
        self.assertNotIn("ten days",record["message"])
        self.assertNotIn("10 days",record["message"])
        self.assertIn("2 days late",record["message"])
        self.assertEqual(self.call("/api/projects/"+slug+"/stats",key=key)["human_review"],1)
        revoke=base+"/"+cid+"/revoke-contact"
        self.call(revoke,"POST",{"revocation_token":"invalid"},want=401)
        self.call("/api/public/delta/conversation/"+cid+"/revoke-contact","POST",{"revocation_token":result["revocation_token"]},want=401)
        self.call(revoke,"POST",{"revocation_token":result["revocation_token"]})
        self.call(revoke,"POST",{"revocation_token":result["revocation_token"]}) # idempotent
        self.assertEqual(self.call("/api/projects/"+slug+"/queue",key=key),[])
        record=self.call("/api/projects/"+slug+"/feedback",key=key)[0]
        self.assertIsNone(record["email"]);self.assertFalse(record["followup"])
        self.assertEqual(record["followup_state"],"cancelled")
        self.assertTrue(self.call("/api/projects/"+slug+"/conversation/"+fid,key=key)["contact_optout"])
        # No re-enqueue using a case-changed address in this project, but separate tenant is isolated.
        body={"rating":4,"consent":True,"followup":True,"email":"SUPPRESSION@example.invalid"}
        self.call("/api/public/"+slug+"/feedback","POST",body,want=409)
        self.call("/api/public/delta/feedback","POST",body,want=201)
        start=self.call(base,"POST",{"consent":True},want=201);cid,t=start["id"],start["session_token"]
        turn=base+"/"+cid+"/turn";finish=base+"/"+cid+"/finish"
        self.call(turn,"POST",{"value":4},session=t)
        self.call(turn,"POST",{"value":"Everything fine"},session=t)
        no_contact=self.call(turn,"POST",{"value":"don't call me"},session=t)
        self.assertTrue(no_contact["contact_optout"])
        self.assertEqual(no_contact["step"],2)
        self.call(turn,"POST",{"value":"No complaint"},session=t)
        self.call(finish,"POST",{"followup":True,"email":"another@example.invalid"},session=t,want=409)
        self.assertFalse(self.call(finish,"POST",{"followup":False},session=t)["followup_queued"])
    def test_h_offline_speech_requires_consent_and_local_model(self):
        base="/api/public/delta/conversation"
        start=self.call(base,"POST",{"consent":True},want=201)
        def raw(path,token,want):
            req=Request(self.url+path,method="POST",headers={"Content-Type":"audio/wav","X-Conversation-Token":token},data=b"fictitious audio")
            try:r=urlopen(req,timeout=5)
            except HTTPError as e:r=e
            with r:self.assertEqual(r.status,want,r.read())
        raw(base+"/"+start["id"]+"/transcribe",start["session_token"],403)
        start=self.call(base,"POST",{"consent":True,"speech_consent":True},want=201)
        self.assertFalse(start["local_speech_opted_in"])
        raw(base+"/"+start["id"]+"/transcribe",start["session_token"],503)

    def test_i_project_access_key_lifecycle_and_audit(self):
        base="/api/projects/epsilon"
        info=self.call(base+"/access",key=self.e)
        self.assertEqual(info["key_scope"],"project-admin")
        self.assertTrue(info["key_active"]);self.assertFalse(info["automatic_outreach"])
        self.assertNotIn("key_hash",info);self.assertNotIn("api_key",info)
        self.call(base+"/keys/rotate","POST",{"confirmation":"rotate epsilon"},key=self.g,want=401)
        self.call(base+"/keys/rotate","POST",{"confirmation":"rotate gamma"},key=self.e,want=400)
        result=self.call(base+"/keys/rotate","POST",{"confirmation":"rotate epsilon"},key=self.e)
        new=result["api_key"];self.assertNotEqual(new,self.e);self.assertTrue(result["active"])
        self.call(base+"/stats",key=self.e,want=401)
        stats=self.call(base+"/stats",key=new)
        self.assertEqual(stats["usage"]["total_sessions"],0)
        events=self.call(base+"/audit",key=new)
        self.assertEqual(events[0]["operation"],"key.rotated")
        self.assertNotIn(new,json.dumps(events))
        self.call("/api/projects/gamma/audit",key=new,want=401)
        self.call(base+"/keys/revoke","POST",{"confirmation":"revoke epsilon"},key=new)
        self.call(base+"/access",key=new,want=401)
        # Public intake is intentionally unaffected by admin credential rotation/revocation.
        self.call("/api/public/epsilon/feedback","POST",{"rating":5,"consent":True,"message":"Sample"},want=201)
        recover=subprocess.check_output([sys.executable,str(BASE/"app.py"),"--db",str(self.db),"rotate-key","epsilon"],text=True).split(": ")[-1].strip()
        self.assertEqual(self.call(base+"/stats",key=recover)["total"],1)
        self.assertEqual([x["operation"] for x in self.call(base+"/audit",key=recover)][:3],["key.rotated","key.revoked","key.rotated"])

    def test_j_direct_form_contact_revocation(self):
        base="/api/public/zeta/feedback"
        body={"rating":4,"consent":True,"followup":True,"email":"direct@example.invalid","message":"Synthetic feedback"}
        result=self.call(base,"POST",body,want=201)
        fid=result["id"];token=result["revocation_token"];self.assertTrue(token)
        self.call(base+"/"+fid+"/revoke-contact","POST",{"revocation_token":"invalid"},want=401)
        self.call("/api/public/epsilon/feedback/"+fid+"/revoke-contact","POST",{"revocation_token":token},want=401)
        self.call(base+"/"+fid+"/revoke-contact","POST",{"revocation_token":token})
        self.call(base+"/"+fid+"/revoke-contact","POST",{"revocation_token":token})
        self.assertEqual(self.call("/api/projects/zeta/queue",key=self.z),[])
        self.call(base,"POST",body,want=409)
        # Reviewing a revoked-contact record must not revive or require contact.
        patch=self.call("/api/projects/zeta/feedback/"+fid,"PATCH",{"status":"reviewed"},key=self.z)
        self.assertEqual(patch["followup_state"],"cancelled")
        self.call("/api/projects/zeta/feedback/"+fid,"PATCH",{"followup_state":"pending"},key=self.z,want=400)
        events=self.call("/api/projects/zeta/audit",key=self.z)
        self.assertEqual(sum(x["operation"]=="contact.opted-out" for x in events),1)
        self.assertNotIn("direct@example.invalid",json.dumps(events))

if __name__=="__main__":unittest.main()
