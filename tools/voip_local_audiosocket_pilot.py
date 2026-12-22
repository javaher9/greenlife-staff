"""Single-call local AudioSocket pilot. No CRM writes, no recording, no external API.
Only binds loopback and accepts the one supplied UUID. Not a production agent.
"""
import argparse
import asyncio
import math
import re
import struct
import uuid
import wave
import io
import os
from pathlib import Path

PCM = 0x10
HANGUP = 0
UUID = 1
FRAME = 320
GREETING = "سلام، من مانا، دستیار صوتی آزمایشی گرین لایف هستم. صدای من رو واضح می شنوین؟"
REPEAT = "ببخشید، درست متوجه نشدم. لطفاً یک بار دیگه بگین."
BYE = "ممنون از همکاری شما. این تماس فقط یک آزمایش صوتی بود. روزتون بخیر."

def packet(kind, data=b""):
    if not 0 <= kind <= 255 or len(data)>65535:
        raise ValueError("invalid packet")
    return struct.pack("!BH",kind,len(data))+data

async def frame(reader, timeout):
    hdr=await asyncio.wait_for(reader.readexactly(3),timeout)
    kind,n=struct.unpack("!BH",hdr)
    if n>16000:
        raise ValueError("oversize packet")
    return kind, await asyncio.wait_for(reader.readexactly(n),timeout)

def rms(raw):
    x=struct.unpack("<"+"h"*(len(raw)//2),raw)
    return math.sqrt(sum(i*i for i in x)/max(1,len(x)))

def reply(text):
    text=text.translate(str.maketrans("يك‌","یک "))
    text=" ".join(re.sub(r"[^\w\s]", " ",text).split())
    if not text:
        return REPEAT,False
    if re.search(r"خداحافظ|تموم کن|قطع کن|زنگ نزن|تماس نگیر",text):
        return BYE,True
    if re.search(r"اسم|کی هستی|کیه",text):
        return "من مانا، دستیار صوتی آزمایشی گرین لایف هستم. این تماس فقط برای تست صداست.",False
    if re.search(r"^بله\b|^آره\b|می شنوم|واضح",text) and not re.search(r"نه|نیست|نمی شنوم",text):
        return "خیلی ممنون. خوشحالم صدای من رو می شنوین. حالا برای بررسی کیفیت تماس، دوست دارین یک سوال ساده از من بپرسین؟",False
    if re.search(r"خوبی|حالت",text):
        return "ممنونم، من یک دستیار صوتی هستم. داریم کیفیت این تماس رو امتحان می کنیم.",False
    return REPEAT,False

def resample(samples,src,dst):
    if len(samples)<2: return []
    out=[]
    for i in range(int(len(samples)*dst/src)):
        x=i*src/dst;j=min(int(x),len(samples)-2);f=x-j
        out.append(round(samples[j]*(1-f)+samples[j+1]*f))
    return out

class LocalModels:
    def __init__(self,voice,asr):
        from piper import PiperVoice, SynthesisConfig
        from faster_whisper import WhisperModel
        self.voice=PiperVoice.load(str(voice))
        self.cfg=SynthesisConfig(length_scale=1.03,noise_scale=.55)
        self.asr=WhisperModel(str(asr),device="cpu",compute_type="int8",cpu_threads=2,local_files_only=True)
    def speak(self,text):
        b=io.BytesIO()
        with wave.open(b,"wb") as w:
            self.voice.synthesize_wav(text,w,syn_config=self.cfg)
        b.seek(0)
        with wave.open(b,"rb") as w:
            if w.getnchannels()!=1 or w.getsampwidth()!=2: raise ValueError("unexpected audio")
            rate=w.getframerate();n=w.getnframes()
            if n>rate*25: raise ValueError("long speech")
            s=struct.unpack("<"+"h"*n,w.readframes(n))
        x=resample(s,rate,8000)
        return struct.pack("<"+"h"*len(x),*x)
    def hear(self,raw):
        import numpy as np
        samples=np.frombuffer(raw,dtype="<i2").astype(np.float32)/32768
        if len(samples)<800: return ""
        samples=np.interp(np.arange(len(samples)*2)*.5,np.arange(len(samples)),samples).astype(np.float32)
        segments,_=self.asr.transcribe(samples,language="fa",beam_size=3,
            condition_on_previous_text=False,log_prob_threshold=-1,no_speech_threshold=.6)
        return " ".join(s.text.strip() for s in segments if s.avg_logprob>=-1)

async def play(writer,pcm,interrupt):
    for pos in range(0,len(pcm),FRAME):
        if interrupt.is_set(): break
        writer.write(packet(PCM,pcm[pos:pos+FRAME].ljust(FRAME,b"\0")))
        await writer.drain()
        await asyncio.sleep(.02)

async def collect(reader,interrupt,timeout=12,listen_enabled=None):
    buf=b"";frames=[];pre=[];active=0;silent=0;started=False
    end=asyncio.get_running_loop().time()+timeout
    while asyncio.get_running_loop().time()<end:
        try: kind,data=await frame(reader,max(.05,end-asyncio.get_running_loop().time()))
        except asyncio.TimeoutError: break
        if kind==HANGUP: raise EOFError
        if kind!=PCM: continue
        # Ignore caller-side echo while our own prompt is playing; still observe hangup.
        if listen_enabled is not None and not listen_enabled.is_set():
            buf=b"";pre=[];active=0
            continue
        if len(data)%2: raise ValueError("unaligned PCM")
        buf+=data
        while len(buf)>=FRAME:
            block,buf=buf[:FRAME],buf[FRAME:]
            audible=rms(block)>=500
            if not started:
                active=active+1 if audible else 0
                pre.append(block);pre=pre[-5:]
                if active>=4:
                    started=True;interrupt.set();frames.extend(pre)
                continue
            frames.append(block)
            silent=0 if audible else silent+1
            if silent>=25 or len(frames)>=325:
                return b"".join(frames)
    return b"".join(frames) if started else b""

async def call(reader,writer,models,approved_uuid,result):
    try:
        kind,data=await frame(reader,3)
        if kind!=UUID or len(data)!=16 or uuid.UUID(bytes=data)!=approved_uuid:
            return
        result["authorized"]=True
        prompt=GREETING
        missed=0
        for turn in range(3):
            stop=asyncio.Event()
            listening=asyncio.Event()
            playable=await asyncio.wait_for(asyncio.to_thread(models.speak,prompt),12)
            listener=asyncio.create_task(collect(reader,stop,timeout=12+len(playable)/16000,listen_enabled=listening))
            try:
                await play(writer,playable,stop)
                # Let the far-end echo settle briefly before accepting a new utterance.
                await asyncio.sleep(.12)
                listening.set()
                spoken=await listener
            finally:
                if not listener.done():
                    listener.cancel()
                    await asyncio.gather(listener,return_exceptions=True)
            heard=await asyncio.wait_for(asyncio.to_thread(models.hear,spoken),12) if spoken else ""
            result["turns"]=turn+1
            heard=heard.strip()
            if not heard:
                missed+=1
                if missed>=2:break
                prompt=REPEAT
                continue
            missed=0
            result["recognized"]+=1
            prompt,done=reply(heard)
            if done:break
            # Never discard the last answer just because the turn budget was reached.
            if turn==2:
                await play(writer,await asyncio.wait_for(asyncio.to_thread(models.speak,prompt),12),asyncio.Event())
        await play(writer,await asyncio.wait_for(asyncio.to_thread(models.speak,BYE),12),asyncio.Event())
    except (EOFError,asyncio.IncompleteReadError,asyncio.TimeoutError,ConnectionError,ValueError):
        result["ended_early"]=True
    finally:
        try:
            writer.write(packet(HANGUP));await writer.drain()
        except (ConnectionError,OSError): pass
        writer.close()
        await asyncio.gather(writer.wait_closed(),return_exceptions=True)

async def selftest():
    key=uuid.uuid4()
    class Fake:
        def speak(self,t):
            return struct.pack("<h",1000)*1600
        def hear(self,r):
            return "خداحافظ" if len(r)>0 else ""
    outcome={"authorized":False,"turns":0,"recognized":0}
    done=asyncio.Event()
    async def handle(r,w):
        await call(r,w,Fake(),key,outcome)
        done.set()
    server=await asyncio.start_server(handle,"127.0.0.1",0)
    port=server.sockets[0].getsockname()[1]
    async with server:
        r,w=await asyncio.open_connection("127.0.0.1",port)
        w.write(packet(UUID,key.bytes));await w.drain()
        assert (await frame(r,2))[0]==PCM
        # Frames while the assistant is talking are ignored (possible echo).
        w.write(packet(PCM,struct.pack("<h",1800)*160)*8+packet(PCM,b"\0"*320)*27)
        await w.drain()
        await asyncio.sleep(.6)
        # A fresh utterance after playback is accepted.
        w.write(packet(PCM,struct.pack("<h",1800)*160)*8+packet(PCM,b"\0"*320)*27)
        await w.drain()
        while True:
            k,_=await frame(r,5)
            if k==HANGUP:break
        w.close();await w.wait_closed()
        await asyncio.wait_for(done.wait(),5)
    assert outcome["authorized"] and outcome["recognized"]==1
    assert reply("دیگه تماس نگیر")[1]
    assert not reply("")[1]
    print("Synthetic framing, playback echo guard and one recognized turn passed.")

async def serve(args):
    allowed=sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0,set(allowed[:min(2,len(allowed))]))
    models=LocalModels(args.voice,args.asr)
    key=uuid.UUID(args.uuid)
    done=asyncio.Event()
    result={"authorized":False,"turns":0,"recognized":0}
    busy=False
    async def handle(r,w):
        nonlocal busy
        if busy:
            w.close();await w.wait_closed();return
        busy=True
        try: await asyncio.wait_for(call(r,w,models,key,result),70)
        except asyncio.TimeoutError: w.close()
        finally: done.set()
    server=await asyncio.start_server(handle,"127.0.0.1",args.port)
    print("Pilot loopback ready.",flush=True)
    try:
        async with server: await asyncio.wait_for(done.wait(),90)
    finally:
        server.close();await server.wait_closed()
    print("Pilot turns:",result["turns"],"recognized:",result["recognized"],flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--selftest",action="store_true")
    p.add_argument("--voice",type=Path)
    p.add_argument("--asr",type=Path)
    p.add_argument("--uuid")
    p.add_argument("--port",type=int)
    args=p.parse_args()
    if args.selftest:asyncio.run(selftest())
    elif all([args.voice,args.asr,args.uuid,args.port]) and 1024<=args.port<=65535:
        asyncio.run(serve(args))
    else:p.error("provide one approved UUID, loopback port, and both local models")
