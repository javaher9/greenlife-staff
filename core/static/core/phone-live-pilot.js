(() => {
  "use strict";
  const root = document.getElementById("voice-live-pilot");
  if (!root) return;
  const state = document.getElementById("voice-state");
  const calls = document.getElementById("voice-calls");
  const list = document.getElementById("voice-list");
  const stopButton = document.getElementById("voice-stop");
  const token = root.querySelector("[name=csrfmiddlewaretoken]").value;
  let current = null, pending = false;
  const pace = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function api(action, params = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 2000);
    try {
      const response = await fetch(root.dataset.endpoint, {
        method:"POST", credentials:"same-origin", cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRFToken":token},
        body:JSON.stringify({action,params}), signal:controller.signal
      });
      if (!response.ok) throw new Error("unavailable");
      const body = await response.json();
      if (body.ok !== true) throw new Error("unavailable");
      return body.result;
    } finally { clearTimeout(timeout); }
  }
  function status(text) { state.textContent = text; }
  function clearAudio(session) {
    if (session.input) session.input.getTracks().forEach(track => track.stop());
    if (session.processor) { session.processor.onaudioprocess = null; session.processor.disconnect(); }
    if (session.source) session.source.disconnect();
    for (const node of session.playing) { try { node.stop(); } catch (_) {} }
    session.playing.clear(); session.frames.length = 0; session.partial.length = 0;
    if (session.ctx.state !== "closed") session.ctx.close().catch(() => {});
  }
  async function stop(text = "خروج از تماس انجام شد.") {
    const session = current;
    if (!session) return;
    current = null;
    clearAudio(session);
    stopButton.disabled = true;
    list.disabled = false;
    calls.textContent = "";
    status(text);
    try { await api("disconnect", {call_id:session.id,key:session.key}); } catch (_) {}
  }
  function play(session, frames) {
    if (current !== session || !Array.isArray(frames) || frames.length > 12) throw new Error("invalid media");
    const now = session.ctx.currentTime;
    if (session.nextPlay > now + .24) {
      // Fail closed instead of retaining a long queue of delayed call audio.
      throw new Error("excessive media delay");
    }
    session.nextPlay = Math.max(now + .025, session.nextPlay);
    for (const frame of frames) {
      const raw = atob(frame);
      if (raw.length !== 320) throw new Error("invalid media");
      const buffer = session.ctx.createBuffer(1,160,8000);
      const out = buffer.getChannelData(0);
      for (let i=0;i<160;i++) {
        const sample = raw.charCodeAt(i*2) | raw.charCodeAt(i*2+1)<<8;
        out[i] = ((sample&32768) ? sample-65536 : sample)/32768;
      }
      const source = session.ctx.createBufferSource();
      source.buffer=buffer; source.connect(session.ctx.destination);
      session.playing.add(source);
      source.onended=()=>session.playing.delete(source);
      source.start(session.nextPlay); session.nextPlay += .02;
    }
  }
  function capture(session) {
    const ctx = session.ctx;
    const source = session.source = ctx.createMediaStreamSource(session.input);
    const processor = session.processor = ctx.createScriptProcessor(2048,1,1);
    const quiet = ctx.createGain(); quiet.gain.value=0;
    source.connect(processor); processor.connect(quiet); quiet.connect(ctx.destination);
    // Continuous rational-rate phase across audio callbacks. Average samples
    // in each 8 kHz interval (anti-aliasing for common 48/44.1 kHz rates).
    let phase=0, sum=0, samples=0;
    processor.onaudioprocess = event => {
      if(current!==session || session.mode!=="join") return;
      const inData = event.inputBuffer.getChannelData(0);
      for (const input of inData) {
        sum += input; samples++; phase += 8000;
        if(phase < ctx.sampleRate) continue;
        phase -= ctx.sampleRate;
        const sample = Math.max(-32768,Math.min(32767,Math.round(sum/samples*32767)));
        sum = samples = 0;
        session.partial.push(String.fromCharCode(sample&255,(sample>>8)&255));
        if(session.partial.length===160) {
          session.frames.push(btoa(session.partial.join("")));
          session.partial.length=0;
          if(session.frames.length>12) session.frames.shift();
        }
      }
    };
  }
  async function pump(session) {
    while (current===session) {
      try {
        const params={call_id:session.id,key:session.key};
        if(session.mode==="join" && session.frames.length) params.mic=session.frames.splice(0,12);
        const data=await api("exchange",params);
        if(current!==session) break;
        if(!data || data.mode!==session.mode) throw new Error("lease changed");
        play(session,data.frames);
      } catch (_) {
        if(current===session) await stop("پخش و میکروفون قطع شدند؛ ارتباط یا رضایت دیگر معتبر نیست.");
        return;
      }
      await pace(70);
    }
  }
  async function connect(id,mode) {
    if(current || pending || document.hidden) return;
    pending=true; list.disabled=true; calls.textContent="";
    let ctx, credentials, session;
    try {
      ctx=new AudioContext();
      await ctx.resume();
      credentials=await api("connect",{call_id:id,mode});
      if(!credentials || credentials.mode!==mode || document.hidden) throw new Error("unavailable");
      session={id,key:credentials.manager_key,mode,ctx,frames:[],partial:[],playing:new Set(),nextPlay:0};
      current=session; stopButton.disabled=false;
      pump(session);
      if(mode==="join") {
        status("منتظر اجازه میکروفون؛ صدای شما هنوز ارسال نمی‌شود.");
        if(!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("microphone unavailable");
        const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true},video:false});
        if(current!==session) { stream.getTracks().forEach(t=>t.stop()); return; }
        session.input=stream; capture(session);
      }
      status(mode==="listen"?"در حال گوش دادن؛ میکروفون بسته است.":"ورود مجاز به مکالمه؛ میکروفون باز است.");
    } catch (_) {
      if(current===session && session) await stop("اتصال مجاز برقرار نشد.");
      else {
        if(ctx && ctx.state!=="closed") await ctx.close().catch(()=>{});
        if(credentials) await api("disconnect",{call_id:id,key:credentials.manager_key}).catch(()=>{});
        status("اتصال مجاز برقرار نشد.");list.disabled=false;
      }
    } finally {pending=false;}
  }
  list.addEventListener("click",async()=>{
    if(current || pending) return;
    calls.textContent=""; list.disabled=true;
    try {
      const available=await api("available");
      if(!Array.isArray(available)) throw new Error("unavailable");
      status(available.length?"فقط تماس دارای رضایت نمایش داده می‌شود.":"تماس مجاز زنده موجود نیست.");
      available.forEach((call,index)=>{
        const section=document.createElement("div");
        const names={rose:"رز",yasaman:"یاسمن",camellia:"کاملیا",davoodi:"داوودی"};
        section.textContent=(names[call.assistant]||"دستیار")+" · تماس آزمایشی "+(index+1)+" ";
        for(const [mode,cap,caption] of [["listen","can_listen","گوش دادن زنده"],["join","can_join","ورود مستقیم به مکالمه"]]) {
          const btn=document.createElement("button"); btn.type="button";btn.textContent=caption;
          btn.disabled=call[cap]!==true;
          btn.onclick=()=>connect(call.call_id,mode);
          section.append(btn);
        }
        calls.append(section);
      });
    } catch (_) { status("پل آزمایشی صوتی در دسترس نیست؛ اتصالی برقرار نشد."); }
    finally {list.disabled=false;}
  });
  stopButton.addEventListener("click",()=>stop());
  document.addEventListener("visibilitychange",()=>{ if(document.hidden) stop(); });
  window.addEventListener("pagehide",()=>stop());
})();
