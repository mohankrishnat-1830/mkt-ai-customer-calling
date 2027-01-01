"""Optional browser UI acceptance. Requires local playwright + Chromium; no external services."""
import os,re,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
try:from playwright.sync_api import sync_playwright,expect,Error
except ImportError:sync_playwright=None
BASE=Path(__file__).resolve().parent
CHROME=os.getenv("CRM_TEST_BROWSER") or shutil.which("chromium") or shutil.which("google-chrome")
# Debian wrapper may exist in minimal containers without its actual binary.
if CHROME=="/usr/bin/chromium" and not Path("/usr/lib/chromium/chromium").is_file():CHROME=None
@unittest.skipUnless(sync_playwright and CHROME,"Local Playwright and Chromium required")
class UITest(unittest.TestCase):
 def test_dashboard_and_conversation(self):
    with tempfile.TemporaryDirectory() as d:
        db=Path(d)/"ui.sqlite3"
        argv=[sys.executable,str(BASE/"app.py"),"--db",str(db)]
        key=subprocess.check_output(argv+["create-project","ui","UI Workshop"],text=True).split(": ")[-1].strip()
        process=subprocess.Popen(argv+["serve","--port","0"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        url=re.search(r"http://[^\s]+",process.stdout.readline())[0]
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=CHROME,args=["--no-sandbox"])
                page=browser.new_page(viewport={"width":1440,"height":900})
                errs=[];page.on("pageerror",lambda e:errs.append(str(e)))
                page.on("dialog",lambda dialog:dialog.accept())
                page.goto(url)
                page.locator('[name="slug"]').fill("ui");page.locator('[name="key"]').fill(key)
                page.get_by_role("button",name="Open workspace").click()
                page.locator("#dashboard").wait_for(state="visible")
                self.assertEqual(page.locator("#viewTitle").inner_text(),"Overview")
                self.assertIn("UI Workshop",page.locator("#projectName").inner_text())
                self.assertIn("0",page.locator("#metrics").inner_text())
                # Customer submits via actual public form.
                form=browser.new_page(viewport={"width":390,"height":844});form.goto(url+"/f/ui")
                form.locator('[name="rating"][value="3"]').check()
                form.locator('[name="message"]').fill("Fictitious demo note")
                form.locator('[name="consent"]').check()
                form.locator('[name="followup"]').check()
                form.locator('[name="email"]').fill("demo@example.invalid")
                form.get_by_role("button",name="Submit feedback").click()
                form.get_by_text("Your feedback has been received",exact=False).wait_for()
                page.get_by_role("button",name="Refresh",exact=True).click()
                page.locator("#queueBadge").filter(has_text="1").wait_for()
                page.locator('[data-tab="followups"]').click()
                self.assertIn("demo@example.invalid",page.locator("#queue").inner_text())
                page.get_by_role("button",name="Complete task").click()
                page.get_by_text("No pending consented follow-up tasks.").wait_for()
                page.locator('[data-tab="inbox"]').click()
                page.locator("#filterText").fill("Fictitious")
                self.assertIn("Fictitious demo note",page.locator("#items").inner_text())
                page.get_by_role("button",name="Resolve feedback").click()
                page.locator("#items .status-badge.resolved").wait_for()
                page.locator('[data-tab="agent"]').click()
                page.locator("#addQuestion").click()
                page.locator(".question-row").last.locator("input").first.fill("Was the handoff clear?")
                page.locator("#saveSurvey").click()
                page.get_by_text("Questionnaire saved for future conversations.").wait_for()
                talk=browser.new_page(viewport={"width":390,"height":844});talk.goto(url+"/talk/ui")
                talk.locator("#talkConsent").check();talk.locator("#startTalk").click()
                talk.locator("#talkPanel").wait_for()
                self.assertIn("of 4",talk.locator("#step").inner_text())
                talk.locator("#answer").fill("4");talk.locator("#sendAnswer").click()
                talk.locator("#step").filter(has_text="Question 2").wait_for()
                talk.on("dialog",lambda dialog:dialog.accept());talk.locator("#withdraw").click()
                talk.get_by_text("unfinished conversation was deleted",exact=False).wait_for()
                # Browser dialog auto-accept only configured on operator page; handle here too.
                # If a browser suppresses the dialog, still close the disposable session.
                talk.close()
                page.locator('[data-tab="integration"]').click()
                self.assertIn("PROJECT_API_KEY",page.locator("#apiPrivate").input_value())
                # Hold one old-key audit request open during rotation. A new-key refresh must
                # supersede it, and the delayed response must not clear the new credential.
                stale=[]
                def hold_old_audit(route):
                    if not stale:
                        # Take the actual pre-rotation response snapshot, but delay its delivery.
                        stale.append((route,route.fetch()));return
                    route.continue_()
                page.route("**/api/projects/ui/audit",hold_old_audit)
                with page.expect_request(lambda req:req.url.endswith("/api/projects/ui/audit")):
                    page.get_by_role("button",name="Refresh",exact=True).click()
                page.locator("#keyConfirm").fill("rotate ui");page.get_by_role("button",name="Rotate project key").click()
                page.locator("#newKeyPanel").wait_for(state="visible")
                rotated=page.locator("#newKeyValue").input_value()
                self.assertNotEqual(rotated,key)
                self.assertEqual(page.request.get(url+"/api/projects/ui/access",headers={"Authorization":"Bearer "+key}).status,401)
                self.assertEqual(page.request.get(url+"/api/projects/ui/access",headers={"Authorization":"Bearer "+rotated}).status,200)
                expect(page.get_by_role("button",name="Dismiss",exact=True)).to_be_enabled()
                self.assertTrue(stale)
                # Try delivering the stale response only after the fresh-data refresh; the
                # app has aborted it. Resolve the interception explicitly for clean teardown.
                try:stale[0][0].fulfill(response=stale[0][1])
                except Error:pass
                page.unroute("**/api/projects/ui/audit",hold_old_audit)
                page.locator("#dismissKey").click();page.locator("#newKeyPanel").wait_for(state="hidden")
                page.locator('[data-tab="audit"]').click()
                expect(page.locator("#auditLog")).to_contain_text("key · rotated")
                for width in [1440,768,390,320]:
                    page.set_viewport_size({"width":width,"height":900})
                    for tab in ["overview","inbox","followups","agent","integration","audit"]:
                        page.locator('[data-tab="'+tab+'"]').click()
                        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2"),(width,tab,page.evaluate("document.documentElement.scrollWidth")))
                self.assertFalse(errs,errs)
                page.locator('[data-tab="integration"]').click();page.locator("#keyConfirm").fill("revoke ui")
                page.get_by_role("button",name="Revoke project access").click()
                page.locator("#loginCard").wait_for(state="visible")
                self.assertIn("Project access revoked",page.locator("#notice").inner_text())
                browser.close()
        finally:
            process.terminate();process.wait(5);process.stdout.close();process.stderr.close()
if __name__=="__main__":unittest.main()
