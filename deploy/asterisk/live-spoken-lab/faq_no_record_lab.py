"""No-recording, no-manager FAQ multi-turn Local Asterisk rehearsal only.
No SIP drivers, caller data, recording/transcript or production change.
"""
import collections, hashlib, json, os, socket, subprocess as S, threading, time
import urllib.request, tempfile, sys
from pathlib import Path
from spoken_local_lab import SpokenLab,pcm8
from test_local_asterisk_lab import wait_for,free_port
from synthetic_spoken_socket_pump import FRAME,ZERO,voiced
from live_audiosocket_adapter import packet,read_packet
from rose_advanced import SpeechBank,BASE,DRAFT,Rehearsal,LocalIntent,VoskInput,AudioRehearsal
from rose_media_bridge import BotFrame

def trim_fixture(pcm):
    pcm=pcm.ljust((len(pcm)+FRAME-1)//FRAME*FRAME,b"\0")
    had=False;quiet=0
    for off in range(0,len(pcm),FRAME):
        frame=pcm[off:off+FRAME]
        if voiced(frame):had=True;quiet=0
        elif had:
            quiet+=1
            if quiet>=20:return pcm[:off+FRAME]
    if not had:raise RuntimeError("No synthetic utterance")
    return pcm

def signature(pcm):
    for offset in range(0,len(pcm)-FRAME*4,FRAME):
        sig=pcm[offset:offset+FRAME*4]
        if all(voiced(sig[k:k+FRAME]) for k in range(0,len(sig),FRAME)):return sig
    raise RuntimeError("No distinct expected reply signature")

class Qwen:
    def __init__(self,p):
        root=Path.home()/".local/share/greenlife-voice-pilot/brain-4b-20261223"
        runtime=root/"runtime/llama-b13655"; exe=runtime/"llama-server";model=root/"Qwen3-4B-Q4_K_M.gguf"
        if not exe.is_file() or not model.is_file():raise RuntimeError("Approved local model unavailable")
        self.port=free_port();self.log=p/"temporary-qwen.log";self.calls=0
        with self.log.open("wb") as log:
            self.proc=S.Popen(["nice","-n","15",str(exe),"--host","127.0.0.1","--port",str(self.port),"-m",str(model),"-c","2048","-t","6","-np","1","--jinja"],env=dict(os.environ,LD_LIBRARY_PATH=str(runtime)),cwd=root,stdin=S.DEVNULL,stdout=log,stderr=S.STDOUT,start_new_session=True)
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def ready():
            if self.proc.poll() is not None:raise RuntimeError("Temporary local classifier startup failed")
            try:
                with opener.open(f"http://127.0.0.1:{self.port}/health",timeout=.5) as response:
                    return response.status==200
            except OSError:return False
        try:wait_for(ready,45)
        except Exception:self.close();raise
        self.intent=LocalIntent(self.port,timeout=5)
    def classify(self,text):
        self.calls+=1
        return self.intent(text)
    def close(self):
        if hasattr(self,"proc") and self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=5)
            except S.TimeoutExpired:self.proc.kill();self.proc.wait(3)

def run(lab,assets,bank,asr,qwen):
    lab.CASES=("faq",)
    pump,peer,uid=lab.pair("faq")
    pump.end()
    decisions=[]
    class Obs(AudioRehearsal):
        def turn(self,pcm):
            d,out=super().turn(pcm);decisions.append((d.intent,d.clip));return d,out
    brain=Rehearsal(bank,qwen.classify,training_review=True,prior_interest_verified=False,question_collection_consent=False)
    bot=BotFrame(Obs(brain,asr))
    stop=threading.Event();send_queue=collections.deque();lock=threading.Lock();matches=set();errors=[]
    expected=("greetings","intro","price_initial","unknown","decline")
    signatures={k:signature(bank.pcm(k)) for k in expected}
    # A bounded synthetic assertion window, not a recording and not an audio artifact.
    def read_peer():
        rolling=b""
        try:
            while not stop.is_set():
                try:kind,data=read_packet(peer)
                except socket.timeout:continue
                if kind==0:return
                if kind!=16:raise RuntimeError("unexpected Local peer packet")
                rolling=(rolling+data)[-FRAME*12:]
                with lock:
                    for key,sig in signatures.items():
                        if sig in rolling:matches.add(key)
        except (OSError,EOFError):pass
        except Exception:errors.append("peer_receive")
        finally:rolling=b""
    def send_peer():
        tick=time.monotonic()
        try:
            while not stop.is_set():
                with lock:frame=send_queue.popleft() if send_queue else ZERO
                peer.sendall(packet(16,frame))
                tick=max(tick+.02,time.monotonic())
                if tick>time.monotonic():time.sleep(tick-time.monotonic())
        except OSError:pass
    def enqueue(name):
        raw=trim_fixture(pcm8(assets/(name+".wav")))
        with lock:
            if send_queue:raise RuntimeError("Conversation fixture overlap")
            send_queue.extend(raw[i:i+FRAME] for i in range(0,len(raw),FRAME))
    def matched(name):
        with lock:return name in matches
    def queue_empty():
        with lock:return not send_queue
    started=time.monotonic();phase=0;phase_at=started
    rx=threading.Thread(target=read_peer,daemon=True);tx=threading.Thread(target=send_peer,daemon=True);rx.start();tx.start()
    try:
        while time.monotonic()-started<75:
            if phase==0 and matched("greetings") and queue_empty():
                enqueue("caller_yes");phase=1;phase_at=time.monotonic()
            elif phase==1 and matched("intro") and queue_empty():
                enqueue("caller_cost_advanced");phase=2;phase_at=time.monotonic()
            elif phase==2 and matched("price_initial") and queue_empty():
                enqueue("caller_ambiguous");phase=3;phase_at=time.monotonic()
            elif phase==3 and matched("unknown") and queue_empty():
                enqueue("caller_no");phase=4;phase_at=time.monotonic()
            if phase==4 and bot.closing_ready and matched("decline"):
                print("NO_RECORD_LOCAL_FAQ_ACTUAL_VOSK_ROSE_4_TURNS_AND_OPT_OUT_VERIFIED",flush=True)
                break
            if time.monotonic()-phase_at>16:
                print("FAQ_LOCAL_PHASE_DIAG",phase,"decisions",[(d,c) for d,c in decisions],"matched",sorted(matches),"semantic_calls",qwen.calls,flush=True)
                raise RuntimeError("Expected synthetic FAQ reply did not reach actual Local peer")
            if errors or pump.failed:raise RuntimeError("Synthetic media unavailable")
            try:_,frame=pump.next(.5)
            except (EOFError,socket.timeout):raise RuntimeError("Unexpected synthetic media stop")
            outgoing=bot(frame)
            if type(outgoing) is not bytes or len(outgoing)!=FRAME:raise RuntimeError("Invalid BotFrame")
            pump.send(outgoing)
        if phase!=4 or not bot.closing_ready or not matched("decline"):raise RuntimeError("Conversation did not complete")
        if qwen.calls<1:raise RuntimeError("No actual semantic classifier call observed")
        print("FAQ_LOCAL_SEMANTIC_CALLS="+str(qwen.calls),flush=True)
        print("FAQ_LOCAL_EXPECTED_CLIPS="+",".join(sorted(matches)),flush=True)
        print("NO_RECORD_NO_MONITOR_NO_MANAGER_NO_SIP_NO_EXTERNAL_CALL_NO_PRIVATE_DATA",flush=True)
    finally:
        stop.set();pump.close();peer.close();bot.close();rx.join(1);tx.join(1)

def pcm8(path):
    import subprocess
    r=subprocess.run(["ffmpeg","-nostdin","-v","error","-i",str(path),"-ac","1","-ar","8000","-f","s16le","pipe:1"],capture_output=True,timeout=15)
    if r.returncode or not r.stdout:raise RuntimeError("Synthetic fixture conversion failed")
    return r.stdout

def main():
    os.umask(0o077)
    assets=Path(os.environ["GL_LAB_ASSETS"]);manifest=json.loads((assets/"manifest.json").read_text())
    required={k+".wav" for k in BASE|DRAFT}|{"caller_yes.wav","caller_cost_advanced.wav","caller_ambiguous.wav","caller_no.wav"}
    if not required<=set(manifest):raise RuntimeError("Missing FAQ-only assets")
    for name in required:
        if hashlib.sha256((assets/name).read_bytes()).hexdigest()!=manifest[name]:raise RuntimeError("Asset digest mismatch")
    bank=SpeechBank({k:assets/(k+".wav") for k in BASE|DRAFT},{k:manifest[k+".wav"] for k in BASE|DRAFT})
    asr=VoskInput(Path.home()/".local/share/greenlife-voice-pilot/asr-20261223/vosk-model-small-fa-0.42")
    with tempfile.TemporaryDirectory(prefix="gl-faq-no-record-") as td:
        SpokenLab.CASES=("faq",)
        lab=SpokenLab(Path(td));qwen=None
        try:
            qwen=Qwen(Path(td));lab.launch();run(lab,assets,bank,asr,qwen)
        finally:
            lab.close()
            if qwen:qwen.close()
            print("FAQ_LOCAL_TEMP_SERVICES_STOPPED",flush=True)
if __name__=="__main__":main()
