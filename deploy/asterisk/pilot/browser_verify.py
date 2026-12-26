"""Disposable, synthetic browser test; never a production call or credential.
Uses actual browser Web Audio + in-process consent relay, not a Staff auth test.
"""
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from live_media_relay import Relay, Denied
from live_media_relay_server import dispatch
from playwright.sync_api import sync_playwright
import base64, json, threading, os

relay=Relay(enabled=True)
call=relay.open_call(assistant="rose")
cid, lease=call["call_id"],call["worker_lease"]
stop=threading.Event()
frame=base64.b64encode(b"\x01\x01"*160).decode()
stats={"mic_posts":0,"dispatches":0}
root=Path(__file__).resolve().parents[3]
html=(root/"core/templates/core/phone_live_pilot.html").read_text()
html=html.replace('{% extends "core/base.html" %}{% load static %}',"").replace("{% block content %}","").replace("{% endblock %}","").replace("{% url 'phone_live_pilot_exchange' %}","/exchange").replace("{% csrf_token %}",'<input name="csrfmiddlewaretoken" value="local-test">').replace("{% url 'phone_assistant_desk' %}","/").replace("{% static 'core/phone-live-pilot.js' %}","/phone-live-pilot.js")
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        body=(root/"core/static/core/phone-live-pilot.js").read_bytes() if self.path=="/phone-live-pilot.js" else html.encode()
        self.send_response(200); self.send_header("Content-Type","application/javascript" if self.path.endswith(".js") else "text/html; charset=utf-8"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        obj=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path!="/exchange" or self.headers.get("X-CSRFToken")!="local-test":
            self.send_error(403);return
        a,p=obj["action"],obj["params"]
        if a != "available":
            p["manager"]="42"
        stats["dispatches"]+=1
        if p.get("mic"): stats["mic_posts"]+=1
        try:
            result=dispatch(relay,"manager",a,p)
            payload=json.dumps(result).encode(); code=200
        except Denied:
            payload=b'{"ok":false}';code=403
        self.send_response(code);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)
def frames():
    while not stop.wait(.02):
        try:relay.worker_exchange(cid,lease,[frame])
        except Denied:return
srv=ThreadingHTTPServer(("127.0.0.1",0),Handler)
threading.Thread(target=srv.serve_forever,daemon=True).start()
threading.Thread(target=frames,daemon=True).start()
try:
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True, executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None)
        page=browser.new_page()
        page.add_init_script("""window.__sourceStarts=0;window.__sourceStops=0;window.__micRequests=0;window.__sampleVerified=false;
            const start=AudioBufferSourceNode.prototype.start;
            AudioBufferSourceNode.prototype.start=function(...a){window.__sourceStarts++;if(this.buffer && this.buffer.length===160 && Math.abs(this.buffer.getChannelData(0)[0]-257/32768)<1e-6)window.__sampleVerified=true;return start.apply(this,a)};
            const stop=AudioBufferSourceNode.prototype.stop;
            AudioBufferSourceNode.prototype.stop=function(...a){window.__sourceStops++;return stop.apply(this,a)};
            if(navigator.mediaDevices){const gum=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);navigator.mediaDevices.getUserMedia=(...a)=>{window.__micRequests++;return gum(...a)}}""")
        page.goto(f"http://127.0.0.1:{srv.server_port}")
        page.locator("#voice-list").click()
        page.wait_for_function("document.querySelector('#voice-state').textContent.includes('موجود نیست')",timeout=6000)
        assert page.get_by_role("button",name="گوش دادن زنده").count()==0
        relay.consent(cid,lease,"listen",True,"listen-v1")
        page.locator("#voice-list").click()
        page.get_by_role("button",name="گوش دادن زنده").click()
        page.wait_for_function("window.__sourceStarts >= 3",timeout=6000)
        assert page.evaluate("window.__micRequests")==0 and stats["mic_posts"]==0
        assert page.evaluate("window.__sampleVerified")
        start_count=page.evaluate("window.__sourceStarts")
        relay.consent(cid,lease,"listen",False,"listen-v1")
        page.wait_for_function("document.querySelector('#voice-stop').disabled && document.querySelector('#voice-state').textContent.includes('قطع')",timeout=6000)
        after=page.evaluate("window.__sourceStarts")
        page.wait_for_timeout(300)
        assert page.evaluate("window.__sourceStarts")==after
        assert page.evaluate("window.__micRequests")==0
        print(f"BROWSER_AUDIO_PIPELINE_PASS: actual Web Audio sources={start_count}, no mic requests, revoke stopped future playback, no pre-consent call")
        browser.close()
finally:
    stop.set();srv.shutdown()
