"""Disabled-by-default real-media pilot; never originates, transfers, sends or records.

This entrypoint is for an approved Asterisk outbound pilot context only.
It is NOT enabled by copying this file, and cannot be used for inbound routes.
No transcript/audio is stored or emitted. The outcome is a local AGI variable,
not proof of a booking, transfer, SMS or actual attempt.
"""
import json, math, os, pathlib, select, struct, sys, time
from vosk import Model, KaldiRecognizer, SetLogLevel
from pilot_response_gate_v2 import PilotGate, normalize, contains
SetLogLevel(-1)

def read_environment():
    env={}
    for line in sys.stdin:
        if not line.strip(): break
        name,_,value=line.partition(":")
        env[name]=value.strip()
    return env

def agi(cmd):
    print(cmd, flush=True)
    line=sys.stdin.readline().strip()
    if not line.startswith("200 result="):
        raise RuntimeError("AGI command failed")
    return line

def prompt(bank, key):
    allowed={"greetings","hello","intro","offer","ask_city","callback","decline","clarify","handoff_confirm"}
    # SMS and transfer execution are deliberately not implemented here.
    if key not in allowed: key="clarify"
    path=bank/(key+".wav")
    if not path.is_file():raise RuntimeError("Missing local prompt")
    return agi('STREAM FILE '+str(path.with_suffix(""))+' ""').startswith("200 result=0")

def drain():
    for _ in range(500):
        ready,_,_=select.select([3],[],[],0)
        if not ready:break
        if not os.read(3,3200):break

def listen(model):
    rec=KaldiRecognizer(model,16000)
    previous=None; parts=[]; began=time.monotonic(); voice=None; first=None
    while time.monotonic()-began<8:
        ready,_,_=select.select([3],[],[],0.1)
        if not ready:
            if voice is not None and time.monotonic()-voice>.8:break
            continue
        audio=os.read(3,3200)
        if not audio:break
        if len(audio)%2:audio=audio[:-1]
        if not audio:continue
        samples=struct.unpack("<%dh"%(len(audio)//2),audio)
        if math.sqrt(sum(v*v for v in samples)/len(samples))>100:
            voice=time.monotonic()
            if first is None:first=voice
        result=[]
        for v in samples:
            if previous is None:previous=v
            result.extend(((previous+v)//2,v));previous=v
        if rec.AcceptWaveform(struct.pack("<%dh"%len(result),*result)):
            parts.append(json.loads(rec.Result()).get("text",""))
        if voice is not None and time.monotonic()-voice>.8:break
    if first is None:return ""
    parts.append(json.loads(rec.FinalResult()).get("text",""))
    return " ".join(parts).strip()

def main():
    env=read_environment()
    # Deliberate runtime gates. Never use this for incoming/public calls.
    if os.environ.get("GL_VOICE_HUMAN_PILOT_ENABLED")!="1" or env.get("agi_context")!="greenlife-voice-outbound-pilot":
        return 3
    if not env.get("agi_channel","").startswith("PJSIP/"):
        return 3
    if len(sys.argv)!=2 or sys.argv[1] not in ("rose","davoodi"):return 3
    assistant=sys.argv[1]
    root=pathlib.Path(os.environ["PILOT_BANK_ROOT"])
    bank=root/(assistant+"-20261223")
    model=Model(os.environ["VOSK_MODEL_PATH"])
    gate=PilotGate()
    outcome="review"
    if not prompt(bank,"greetings"):return 2
    drain()
    # Bounded, fixed script; no full conversational LLM or barge-in claim.
    for _ in range(5):
        text=listen(model)
        reply=gate.respond(text)
        if not reply:break
        if gate.transfer_requested:
            outcome="interested"
            break # no transfer occurs; review by authorized operator only
        if gate.sms_consent:
            break # no message is sent
        if reply=="sms_offer":
            # SMS consent is not requested when the transport is not connected.
            break
        if not prompt(bank,reply):break
        if gate.state=="ended":
            if reply=="decline" and (gate.do_not_call or "نه" in normalize(text).split() or contains(normalize(text),("علاقه ندارم","نمی خوام","نمیخوام","نمی خواهم"))):outcome="declined"
            break
        drain()
    agi("SET VARIABLE GL_VOICE_OUTCOME "+outcome)
    if gate.do_not_call:agi("SET VARIABLE GL_VOICE_OPTOUT 1")
    return 0

if __name__=="__main__":
    try:sys.exit(main())
    except (OSError,RuntimeError,KeyError,ValueError):sys.exit(2)
