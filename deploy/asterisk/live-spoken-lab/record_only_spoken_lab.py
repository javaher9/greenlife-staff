"""Record-only spoken consent + actual Rose BotFrame over disposable Local AudioSocket.
No manager, no SIP, no production route, no real caller/data, no recording file.
"""
import concurrent.futures,hashlib,json,os,socket,tempfile,threading,time
from pathlib import Path
from spoken_local_lab import SpokenLab,ask,announce_withdrawal,pcm8
from spoken_lab_support import clean_pcm,actual_fragment
from synthetic_spoken_socket_pump import FRAME,ZERO,voiced,send_pcm
from live_audiosocket_adapter import packet,read_packet
from rose_advanced import BASE,SpeechBank,Rehearsal,VoskInput,AudioRehearsal
from rose_media_bridge import BotFrame,ConsentRecorder,RecordingWitness,upsample
from spoken_consent import SpokenConsentStage,SpokenUtterance,SpokenPermissionGuard,transcribe_spoken
from test_local_asterisk_lab import wait_for

def clean_synthetic_turn(pcm):
    """Fixture cleanup only, not a production ASR/consent relaxation.
    The generated affirmative contains a residual non-speech tail after its
    complete first utterance; keep the complete first turn, replace tail with silence.
    """
    data=pcm.ljust((len(pcm)+FRAME-1)//FRAME*FRAME,b"\0")
    had=False;quiet=0
    for off in range(0,len(data),FRAME):
        f=data[off:off+FRAME]
        if voiced(f):had=True;quiet=0
        elif had:
            quiet+=1
            if quiet>=20:return data[:off+FRAME]
    if not had:raise RuntimeError("No first synthetic utterance")
    return data

def conversation(lab,case,pump,peer,uid,receipt,assets,manifest,asr,bank):
    call=lab.ids[case]
    guard=SpokenPermissionGuard(call,uid)
    assert guard.heartbeat(call,uid,time.monotonic(),control_ok=lab.ami.ping(),media_ok=True,asr_monitor_ok=True)
    recorder=ConsentRecorder(call,uid,manifest["record_notice.wav"],lambda:guard.current(time.monotonic()),consent_mode="spoken")
    assert recorder.event(RecordingWitness(call,uid,"prompt-completed",prompt_sha=manifest["record_notice.wav"]))
    assert recorder.grant_spoken(receipt,time.monotonic())
    decisions=[]
    class Obs(AudioRehearsal):
        def turn(self,pcm):
            d,out=super().turn(pcm);decisions.append((d.intent,d.clip));return d,out
    bot=BotFrame(Obs(Rehearsal(bank,lambda _: "unknown"),asr))
    executor=concurrent.futures.ThreadPoolExecutor(max_workers=1)
    pending=None;utterance=bytearray();first=None;last=None;quiet=0
    cursor=len(lab.ami.snapshot());last_ping=time.monotonic()
    hangup=False;revoked=False;sent=0;failure_reason="";max_queue=0
    def permission():
        nonlocal cursor,last_ping,pending,hangup,revoked,failure_reason
        now=time.monotonic();events=lab.ami.snapshot()
        for event in events[cursor:]:
            if event.get("Uniqueid")!=uid:continue
            if event.get("Event")=="Hangup":
                if not hangup and not revoked:recorder.event(RecordingWitness(call,uid,"Hangup"))
                hangup=True;guard.stop()
        cursor=len(events)
        if pending:
            future,t0,t1=pending
            if future.done():
                try:
                    text,conf=future.result()
                    if not guard.observe(SpokenUtterance(call,uid,"withdrawal",text,conf,t0,t1,True,None,single_remote_turn_verified=True),now):
                        failure_reason="withdrawal_or_uncertain_asr:"+str(len(conf))+":"+str(round(min(conf),3) if conf else -1)
                        revoked=True;recorder.revoke()
                except Exception:
                    failure_reason="withdrawal_asr_exception"
                    revoked=True;guard.stop();recorder.revoke()
                pending=None
            elif now-t1>1.6:
                failure_reason="withdrawal_asr_deadline"
                revoked=True;guard.stop();recorder.revoke()
        if not lab.ami.alive or pump.failed:
            failure_reason="control_or_media_failed"
            revoked=True;guard.stop();recorder.revoke()
        if now-last_ping>=.25 and not hangup:
            pong=lab.ami.ping()
            if not guard.heartbeat(call,uid,time.monotonic(),control_ok=pong,media_ok=not pump.failed,asr_monitor_ok=not revoked):
                failure_reason=failure_reason or "heartbeat_failed:"+str(pong)
            last_ping=time.monotonic()
        return guard.current(time.monotonic())
    def process_withdrawal(frame,stamp):
        nonlocal first,last,quiet,pending,revoked
        now=time.monotonic()
        if voiced(frame):
            if first is None:first=stamp
            last=stamp+.02;quiet=0
        elif first is not None:quiet+=1
        if first is not None:
            utterance.extend(frame)
            if quiet>=20 or len(utterance)>=FRAME*200:
                if pending is not None:
                    revoked=True;guard.stop();recorder.revoke()
                else:
                    t1=min(last or now,now)
                    pending=(executor.submit(transcribe_spoken,upsample(bytes(utterance)),asr.model),first,t1)
                utterance.clear();first=last=None;quiet=0
    received=bytearray();stop_reader=threading.Event();stop_peer=threading.Event();errors=[]
    def listen_peer():
        try:
            while not stop_reader.is_set():
                try:kind,data=read_packet(peer)
                except socket.timeout:continue
                if kind==0:break
                if kind!=16:raise RuntimeError("Wrong synthetic audio packet")
                received.extend(data)
                if len(received)>400000:raise RuntimeError("Synthetic capture exceeded bound")
        except (EOFError,OSError):pass
        except Exception:errors.append(True)
    def synthetic_peer():
        try:
            # A clear known utterance invokes actual Vosk→Rose intro policy.
            sample=ZERO*60+clean_synthetic_turn(pcm8(assets/"caller_areh.wav"))
            if case=="withdrawal":sample+=ZERO*120+clean_synthetic_turn(pcm8(assets/"caller_no.wav"))+ZERO*70
            else:sample+=ZERO*450
            sample=sample.ljust((len(sample)+FRAME-1)//FRAME*FRAME,b"\0")
            started=time.monotonic()
            for off in range(0,len(sample),FRAME):
                if stop_peer.is_set():return
                goal=started+off/16000
                if time.monotonic()<goal:time.sleep(goal-time.monotonic())
                if stop_peer.is_set():return
                peer.sendall(packet(16,sample[off:off+FRAME]))
            if case=="record" and not stop_peer.is_set():peer.sendall(packet(0))
        except OSError:pass
    # No earlier consent prompt or response samples may enter the recorder.
    with pump.cv:pump.queue.clear()
    rx=threading.Thread(target=listen_peer,daemon=True);rx.start()
    tx=threading.Thread(target=synthetic_peer,daemon=True);tx.start()
    deadline=time.monotonic()+25
    try:
        while time.monotonic()<deadline and permission():
            with pump.cv:max_queue=max(max_queue,len(pump.queue))
            try:stamp,incoming=pump.next(.4)
            except EOFError:break
            except socket.timeout:
                # No current media, cannot silently continue a recording.
                failure_reason="audio_timeout"
                revoked=True;guard.stop();recorder.revoke();break
            process_withdrawal(incoming,stamp)
            if not permission():break
            outgoing=bot(incoming)
            if not permission():break
            pump.send(outgoing)
            if not permission():break
            if not recorder.append(incoming,outgoing):
                failure_reason=failure_reason or "append_denied"
                revoked=True;guard.stop();recorder.revoke();break
            sent+=1
        if case=="record" and not revoked:
            wait_for(lambda:any(e.get("Event")=="Hangup" and e.get("Uniqueid")==uid for e in lab.ami.snapshot()),2)
            permission()
        else:
            stop_peer.set()
            if case=="withdrawal" and not revoked:recorder.revoke()
            pump.close()
    finally:
        stop_peer.set();stop_reader.set();tx.join(1);rx.join(1);bot.close();executor.shutdown(wait=False,cancel_futures=True)
    if errors:raise RuntimeError("Synthetic peer capture failed")
    if case=="record":
        if revoked or not hangup or sent<=0 or not any(clip=="intro" for _,clip in decisions):
            print("RECORD_CASE_DIAG",case,"revoked",revoked,"hangup",hangup,"sent_frames",sent,"decisions",[d[0] for d in decisions],"reason",failure_reason,"max_queue",max_queue,"guard_current",guard.current(time.monotonic()),"record_len",len(recorder.data),flush=True)
            raise RuntimeError("Actual synthetic Rose intro and normal Hangup not verified")
        if not actual_fragment(bytes(received),bank.pcm("intro")):
            raise RuntimeError("Actual Local peer did not receive expected Rose intro")
        data=recorder.export_ogg_opus()
        if not data.startswith(b"OggS") or not data:
            raise RuntimeError("Synthetic after-Hangup Opus missing")
        print("RECORD_ONLY_LOCAL_ASTERISK_ROSE_INTRO_AND_SPOKEN_CONSENT_OPUS_MEMORY_BYTES="+str(len(data)),flush=True)
        data=b""
    else:
        if not revoked or sent<=0 or recorder.data or recorder.export_ogg_opus():
            raise RuntimeError("Spoken withdrawal did not revoke and erase actual synthetic recording")
        print("RECORD_ONLY_LOCAL_SPOKEN_MIDCALL_WITHDRAWAL_ERASED_ALL_SYNTHETIC_FRAMES",flush=True)
    received.clear()

def main():
    os.umask(0o077)
    assets=Path(os.environ["GL_LAB_ASSETS"]);manifest=json.loads((assets/"manifest.json").read_text())
    required={k+".wav" for k in BASE}|{"record_notice.wav","withdrawal_notice.wav","caller_yes.wav","caller_no.wav","caller_ambiguous.wav","caller_areh.wav"}
    if not required<=set(manifest):raise RuntimeError("Missing record-only lab assets")
    for name in required:
        if hashlib.sha256((assets/name).read_bytes()).hexdigest()!=manifest[name]:raise RuntimeError("Asset hash mismatch")
    # Ali has approved the sound quality of this exact prompt; actual recipient consent is distinct.
    if manifest["record_notice.wav"]!="5fa6d507dbc41e402d05b01239717a984820fa1e3094b5773e84b4e20f2e1028":
        raise RuntimeError("Unexpected record notice revision")
    notice=clean_pcm(assets/"record_notice.wav");withdraw=clean_pcm(assets/"withdrawal_notice.wav")
    asr=VoskInput(Path.home()/".local/share/greenlife-voice-pilot/asr-20261223/vosk-model-small-fa-0.42")
    bank=SpeechBank({k:assets/(k+".wav") for k in BASE},{k:manifest[k+".wav"] for k in BASE})
    import math,struct
    noise=struct.pack("<16000h",*(int(4000*math.sin(i*1.393)) for i in range(16000)))
    yes,no,ambiguous=map(pcm8,[assets/"caller_yes.wav",assets/"caller_no.wav",assets/"caller_ambiguous.wav"])
    SpokenLab.CASES=("record","withdrawal","deny","ambiguous","noise")
    with tempfile.TemporaryDirectory(prefix="gl-record-spoken-") as td:
        lab=SpokenLab(Path(td))
        try:
            lab.launch()
            for case,response,positive in (("record",yes,True),("withdrawal",yes,True),("deny",no,False),("ambiguous",ambiguous,False),("noise",noise,False)):
                pump,peer,uid=lab.pair(case)
                try:
                    announce_withdrawal(pump,peer,withdraw)
                    answer=ask(pump,peer,uid,lab.ids[case],"record",notice,manifest["record_notice.wav"],response,asr,single_fixture=(case!="noise"))
                    if bool(answer.receipt)!=positive:raise RuntimeError("Unexpected spoken record consent outcome")
                    if positive:conversation(lab,case,pump,peer,uid,answer.receipt,assets,manifest,asr,bank)
                    else:print("RECORD_ONLY_LOCAL_"+case.upper()+"_NO_CONSENT_NO_RECORDING",flush=True)
                finally:peer.close();pump.close()
            print("RECORD_ONLY_LOCAL_E2E_NO_SIP_NO_MANAGER_NO_EXTERNAL_CALL_NO_AUDIO_FILES_NO_PRODUCTION_STATE",flush=True)
        except Exception:
            if lab.log.exists():
                for line in lab.log.read_text(errors="replace").splitlines()[-15:]:
                    print("RECORD_LAB_DIAGNOSTIC "+line.replace(lab.secret,"[REDACTED]").replace(str(lab.p),"[SYNTHETIC_TMP]")[:350],flush=True)
            raise
        finally:lab.close()

if __name__=="__main__":main()
