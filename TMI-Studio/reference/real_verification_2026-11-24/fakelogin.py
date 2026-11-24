import http.server, sys
P1 = b"""<html><head><title>Fake Login</title></head><body><h1>Fake Local Login</h1>
<form method=post action=/otp><input name=username id=username autocomplete=username placeholder=Username>
<input type=password name=password id=password autocomplete=current-password><button type=submit>Sign in</button></form></body></html>"""
P2 = b"""<html><head><title>Verify</title></head><body><h1>Enter code</h1>
<form method=post action=/done><input name=otp id=otp autocomplete=one-time-code inputmode=numeric placeholder="Verification code"><button type=submit>Verify</button></form></body></html>"""
P3 = b"<html><head><title>Dashboard</title></head><body><h1>Welcome, you are logged in</h1></body></html>"
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, b):
        self.send_response(200); self.send_header("Content-Type","text/html"); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self._send(P1)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n).decode()
        open(sys.argv[2], "a").write(self.path + " " + body + "\n")
        self._send(P2 if self.path == "/otp" else P3)
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
