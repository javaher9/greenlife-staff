"""Private, isolated Rose EAGI test session. No dial, recording, SMS or appointment API."""
import collections
import contextlib
import os
from pathlib import Path
import re
import select
import signal
import socket
import sys
import threading
import time
from media_adapter import ApprovedBank, LocalASR, TestPolicy, voiced, refusal, normalized, has, RECORD_REFUSAL, FRAME, MAX_SESSION, MAX_TURNS, collect_fresh

class EagiAudio:
    """Drain caller audio on fd 3, retaining only bounded ephemeral evidence."""
    def __init__(self, fd=3):
        self.fd=fd
        self.cv=threading.Condition()
        self.frames=collections.deque()
        self.early=bytearray()
        self.heard=False
        self.playing=True
        self.closed=False
        self.stop=False
        self.thread=threading.Thread(target=self._read,daemon=True)
        self.thread.start()
    def _read(self):
        buffer=bytearray()
        try:
            while not self.stop:
                if not select.select([self.fd],[],[],.1)[0]:continue
                data=os.read(self.fd,4096)
                if not data:break
                buffer.extend(data)
                while len(buffer)>=FRAME:
                    frame=bytes(buffer[:FRAME]);del buffer[:FRAME]
                    with self.cv:
                        if self.playing:
                            if voiced(frame):self.heard=True
                            if len(self.early)<192000:self.early.extend(frame)
                        else:
                            if len(self.frames)>=150:raise RuntimeError('audio_overrun')
                            self.frames.append((time.monotonic(),frame))
                        self.cv.notify_all()
        except (OSError,ValueError,RuntimeError):pass
        finally:
            with self.cv:self.closed=True;self.frames.clear();self.cv.notify_all()
    def begin_prompt(self):
        with self.cv:
            self.ensure_active();self.playing=True;self.frames.clear();self.early.clear();self.heard=False
    def end_prompt(self):
        with self.cv:
            self.ensure_active();self.frames.clear()
            early=bytes(self.early) if self.heard else b''
            self.early.clear();self.heard=False;self.playing=False
            return time.monotonic(),early
    def ensure_active(self):
        # Caller holds condition lock or invokes without a lock.
        if self.closed or self.stop:raise EOFError('audio_closed')
    def next(self,timeout=.25):
        limit=time.monotonic()+timeout
        with self.cv:
            while True:
                self.ensure_active()
                if self.frames:return self.frames.popleft()
                left=limit-time.monotonic()
                if left<=0:raise socket.timeout
                self.cv.wait(left)
    def close(self):
        with self.cv:self.stop=True;self.frames.clear();self.early.clear();self.cv.notify_all()
        self.thread.join(.35)

class Agi:
    """Asterisk AGI command/reply framing. Never emit diagnostic text to stdout."""
    def __init__(self, stdin=sys.stdin, stdout=sys.stdout):
        self.stdin=stdin;self.stdout=stdout
        fields={}
        for i in range(100):
            line=stdin.readline(4096)
            if not line:raise EOFError('agi_header_missing')
            if not line.strip():break
            key,sep,val=line.partition(':')
            if not sep or not key.startswith('agi_'):raise ValueError('agi_header')
            fields[key]=val.strip()
        else:raise ValueError('agi_header_limit')
        # Explicit test route only; never grant permission from AGI headers.
        if fields.get('agi_context')!='greenlife-rose-eagi-owner-test' or not re.fullmatch(r'PJSIP/endpoint-2175-[0-9a-f]+',fields.get('agi_channel','')):
            raise ValueError('wrong_channel')
    def play(self,path):
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+',str(path)):raise ValueError('path')
        self.stdout.write(f'STREAM FILE "{path}" ""\n');self.stdout.flush()
        result=self.stdin.readline(4096)
        if not re.fullmatch(r'200 result=0(?: endpos=\d+)?\s*',result):raise EOFError('playback_not_completed')

def dialogue(audio,agi,asr,resolve_clip,expires, *, collector=collect_fresh):
    policy=TestPolicy('rose');deadline=min(time.monotonic()+MAX_SESSION,time.monotonic()+max(0,expires-time.time()))
    if deadline<=time.monotonic():
        audio.close()
        return 'expired_no_media'
    def check_time():
        if time.monotonic()>=deadline:raise TimeoutError('session_expired')
    prompt='test_greeting'
    try:
        for i in range(MAX_TURNS):
            if time.monotonic()>=deadline:break
            audio.begin_prompt();agi.play(resolve_clip(prompt));started,early=audio.end_prompt();check_time()
            if policy.ended:break
            text,_=asr.transcribe(early);audio.ensure_active();check_time()
            if refusal(text) or has(normalized(text),RECORD_REFUSAL):
                prompt=policy.next(text,0.,False);continue
            fresh,state,tail=collector(audio,started,deadline)
            text,_=asr.transcribe(tail);audio.ensure_active();check_time()
            if refusal(text) or has(normalized(text),RECORD_REFUSAL):
                prompt=policy.next(text,0.,False);continue
            text,confidence=asr.transcribe(fresh);audio.ensure_active();check_time()
            prompt=policy.next(text,confidence,state=='fresh')
        return 'mock_confirmed' if policy.confirmed else 'ended_no_booking'
    except (OSError,EOFError,ValueError,TimeoutError,RuntimeError):
        return 'media_closed'
    finally:audio.close()

def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--bank-root',required=True);parser.add_argument('--asr-model',required=True)
    parser.add_argument('--expires',required=True,type=int)
    args=parser.parse_args()
    if not time.time()<args.expires<=time.time()+900:return
    # SIG-HUP immediately prevents more audio/processing and clears PCM.
    signal.signal(signal.SIGHUP,lambda *_:sys.exit(0))
    agi=Agi()
    bank=ApprovedBank(args.bank_root,'rose')
    root=Path(args.bank_root).resolve()/'rose'
    # Validated reviewed manifest/PCM; bank directory is private and not modified during test.
    asr=LocalASR(args.asr_model)
    audio=EagiAudio()
    dialogue(audio,agi,asr,lambda key:root/key,args.expires)

if __name__=='__main__':main()
