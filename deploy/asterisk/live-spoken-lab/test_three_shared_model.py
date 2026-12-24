"""Bounded shared local classifier benchmark; synthetic text only, no SIP or patient data."""
import os,time,signal,subprocess as S,urllib.request,statistics
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from rose_advanced import LocalIntent
from test_local_asterisk_lab import free_port,wait_for
from faq_no_record_one_shot import base
def main():
    r=base/"brain-4b-20261223"; rt=r/"runtime/llama-b13655"
    port=free_port()
    proc=S.Popen(["nice","-n","15",str(rt/"llama-server"),"--host","127.0.0.1","--port",str(port),"-m",str(r/"Qwen3-4B-Q4_K_M.gguf"),"-c","6144","-t","6","-np","3","--jinja"],env=dict(os.environ,LD_LIBRARY_PATH=str(rt)),cwd=r,stdin=S.DEVNULL,stdout=S.DEVNULL,stderr=S.DEVNULL,start_new_session=True)
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def ready():
            if proc.poll() is not None:raise RuntimeError("shared model exited")
            try:
                with opener.open(f"http://127.0.0.1:{port}/health",timeout=.5) as x:return x.status==200
            except OSError:return False
        wait_for(ready,45)
        cases=[("سلام وقت بخیر","greeting"),("برای لاغری چه روش هایی دارید","services"),("چطور وقت ملاقات بگیرم","appointment"),
               ("هزینه تقریبی چقدر است","cost"),("دیگر با من تماس نگیرید","optout"),("دارو با چه مقدار مصرف کنم","medical"),
               ("رمز حساب شخصی من را می خواهید","privacy"),("میخواهم با یک همکار صحبت کنم","handoff"),("آب و هوای استانبول چطور است","unknown")]
        # The initial prompt encoding across three cold slots may outlast the short
        # voice-turn timeout. Prewarm before opening any dispatch queue.
        barrier=Barrier(3)
        def warm(pair):
            text,expected=pair
            barrier.wait(5)
            return LocalIntent(port,timeout=8)(text)
        with ThreadPoolExecutor(max_workers=3) as ex:
            warmup=list(ex.map(warm,cases[:3]))
        print("COLD_WARMUP_INTENTS", warmup,flush=True)
        time.sleep(1)
        results=[]
        for offset in range(0,len(cases),3):
            b=Barrier(3)
            def worker(pair):
                prompt,expected=pair
                model=LocalIntent(port,timeout=8)
                b.wait(5);start=time.monotonic();actual=model(prompt);elapsed=time.monotonic()-start
                return expected,actual,elapsed
            with ThreadPoolExecutor(max_workers=3) as e:
                batch=list(e.map(worker,cases[offset:offset+3]))
            results.extend(batch)
            print("SYNTHETIC_BATCH",offset//3+1,[(a,b,round(t,2)) for a,b,t in batch],flush=True)
        n=sum(a==b for a,b,t in results); lats=[t for a,b,t in results]
        print(f"THREE_SHARED_MODEL_RESULTS={n}/{len(results)} MAX_SECONDS={max(lats):.2f} MEDIAN_SECONDS={statistics.median(lats):.2f}",flush=True)
        if n!=len(results):raise RuntimeError("classification mismatch or timeout")
        print("SHARED_MODEL_THREE_PARALLEL_TEXT_PASS_NO_SIP_NO_BOOKING",flush=True)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=5)
            except S.TimeoutExpired:proc.kill();proc.wait(timeout=3)
        print("TEMP_SHARED_CLASSIFIER_STOPPED",flush=True)
if __name__=="__main__": main()
