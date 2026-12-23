"""Local-channel media test only. No telephone numbers, calls, transfers, or SMS."""
import sys,os,json,time,select,struct,math,pathlib
from vosk import Model,KaldiRecognizer,SetLogLevel
sys.path.insert(0,os.environ["GL_LAB"])
from pilot_response_gate_v2 import PilotGate
SetLogLevel(-1)
env={}
for line in sys.stdin:
    if not line.strip(): break
    key,_,val=line.partition(":")
    env[key]=val.strip()
assert env.get("agi_channel","").startswith("Local/"),"Lab only"
case,assistant=sys.argv[1:3]
assert case in ("caller_hello","caller_handoff") and assistant in ("rose","davoodi")
# Reading solely fd 3 (actual received PCM from other Local leg), not fixture files.
m=Model(os.environ["VOSK_MODEL_PATH"])
rec=KaldiRecognizer(m,16000)
previous=None
parts=[]
start=time.monotonic()
last_speech=None
first_speech=None
pcm_bytes=0
while time.monotonic()-start<10:
    ready,_,_=select.select([3],[],[],0.1)
    if not ready:
        if last_speech is not None and time.monotonic()-last_speech>0.8: break
        continue
    audio=os.read(3,3200)
    if not audio: break
    if len(audio)%2: audio=audio[:-1]
    if not audio: continue
    pcm_bytes+=len(audio)
    samples=struct.unpack('<%dh'%(len(audio)//2),audio)
    if math.sqrt(sum(v*v for v in samples)/len(samples))>100:
        t=time.monotonic()
        if first_speech is None:first_speech=t
        last_speech=t
    upsampled=[]
    for v in samples:
        if previous is None: previous=v
        upsampled.extend(((previous+v)//2,v))
        previous=v
    converted=struct.pack('<%dh'%len(upsampled),*upsampled)
    if rec.AcceptWaveform(converted):parts.append(json.loads(rec.Result()).get("text",""))
    if last_speech is not None and time.monotonic()-last_speech>0.8:break
parts.append(json.loads(rec.FinalResult()).get("text",""))
transcript=" ".join(parts).strip()
gate=PilotGate()
if case=="caller_handoff": gate.respond("بفرمایید")
reply=gate.respond(transcript)
expected={"caller_hello":"hello","caller_handoff":"handoff_confirm"}[case]
# An unexpected transcript must never trigger a real transfer or message.
valid=pcm_bytes>8000 and first_speech is not None and reply==expected and not gate.transfer_requested and not gate.sms_consent
if not valid: reply="clarify"
p=pathlib.Path(os.environ["PILOT_BANK_ROOT"])/(assistant+"-20261223")/(reply+".wav")
assert p.is_file()
delay=time.monotonic()-(last_speech or start)
print('STREAM FILE '+str(p.with_suffix(""))+' ""',flush=True)
response=sys.stdin.readline().strip()
ok=valid and response.startswith("200 result=0")
with open(os.environ["PILOT_AGI_RESULT"],"a") as f:
    f.write(json.dumps({"case":case,"assistant":assistant,"received_pcm_bytes":pcm_bytes,"transcript":transcript,"reply":reply,"end_speech_to_reply_s":round(delay,3),"stream_result":response,"pass":ok},ensure_ascii=False)+"\n")
sys.exit(0 if ok else 2)
