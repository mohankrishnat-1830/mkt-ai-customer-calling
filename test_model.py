"""Mock local transport checks; no actual Ollama installation or internet."""
import json,os,threading,unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import local_model
class Handler(BaseHTTPRequestHandler):
    mode="ok"; captured=None
    def log_message(self,*args):pass
    def do_POST(self):
        Handler.captured=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if Handler.mode=="redirect":
            self.send_response(302);self.send_header("Location","http://unreachable.invalid/");self.end_headers();return
        response=json.dumps({"response":"Please ask our project team." if Handler.mode=="ok" else ["invalid"]}).encode()
        self.send_response(200);self.send_header("Content-Length",str(len(response)));self.end_headers();self.wfile.write(response)
class ModelTest(unittest.TestCase):
    def test_loopback_and_safe_fallback(self):
        with patch.dict(os.environ,{"CRM_OLLAMA_MODEL":""}):self.assertIsNone(local_model.assist("guidance","question"))
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        try:
            with patch.dict(os.environ,{"CRM_OLLAMA_MODEL":"test-model","CRM_OLLAMA_PORT":str(server.server_port)}):
                Handler.mode="ok";self.assertEqual(local_model.assist("approved","question"),"Please ask our project team.")
                self.assertEqual(Handler.captured["model"],"test-model")
                self.assertFalse(Handler.captured["stream"])
                Handler.mode="invalid";self.assertIsNone(local_model.assist("approved","question"))
                Handler.mode="redirect";self.assertIsNone(local_model.assist("approved","question"))
        finally:
            server.shutdown();server.server_close();t.join()
if __name__=="__main__":unittest.main()
