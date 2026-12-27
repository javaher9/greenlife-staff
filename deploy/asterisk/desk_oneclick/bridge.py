"""Socket-only desk originate broker. No AMI, shell, recording, or generic PBX command."""
import argparse,ipaddress,hashlib,hmac,json,os,pathlib,re,socket,socketserver,sqlite3,stat,struct,subprocess,threading,time,uuid
PHONE=re.compile(r"09[0-9]{9}\Z")
TOKEN=re.compile(r"[a-f0-9]{64}\Z")
def validate(req, key, mode, allowed, now):
    if type(req) is not dict or set(req)!={"payload","auth"}:raise ValueError("format")
    q=req["payload"]
    if type(q) is not dict or set(q)!={"phone","request_id","expires","mode"}:raise ValueError("format")
    data=json.dumps(q,sort_keys=True,separators=(",",":")).encode("ascii")
    if not isinstance(req["auth"],str) or not hmac.compare_digest(req["auth"],hmac.new(key,data,hashlib.sha256).hexdigest()):raise ValueError("auth")
    if (q["mode"]!=mode or not isinstance(q["phone"],str) or not PHONE.fullmatch(q["phone"])
        or (mode=="test" and q["phone"] not in allowed)
        or type(q["expires"]) is not int or not 0<q["expires"]-now<=15
        or not isinstance(q["request_id"],str) or str(uuid.UUID(q["request_id"]))!=q["request_id"]):raise ValueError("scope")
    return q
def reserve(path,payload,now):
    with sqlite3.connect(path,timeout=2,isolation_level=None) as db:
        db.execute("CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, created REAL NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM attempts WHERE created>? LIMIT 1",(now-60,)).fetchone():db.rollback();raise ValueError("busy")
        try:db.execute("INSERT INTO attempts VALUES(?,?)",(payload["request_id"],now))
        except sqlite3.IntegrityError:db.rollback();raise ValueError("duplicate") from None
        db.commit()
def command(phone):
    if not PHONE.fullmatch(phone):raise ValueError("phone")
    return "channel originate PJSIP/62149 extension "+phone+"@banafshe-test-only"
class PBX:
    def __init__(self,desk_ip):
        self.desk_ip=desk_ip
        h=pathlib.Path.home();self.a=h/".local/greenlife-voip-native-20261222/usr/sbin/asterisk"
        self.m=h/".local/greenlife-sip-service-20261222/etc/asterisk.conf"
        self.d=h/".local/greenlife-banafshe-desk-62149/etc/asterisk.conf"
    def pid(self,unit):
        return int(subprocess.check_output(["systemctl","--user","show",unit,"-p","MainPID","--value"],text=True,timeout=2))
    def start(self,p):
        mp=self.pid("greenlife-sip.service");dp=self.pid("greenlife-banafshe-desk.service")
        if not mp or not dp or mp==dp:raise ValueError("service")
        e=dict(x.split(b"=",1) for x in pathlib.Path("/proc",str(mp),"environ").read_bytes().split(b"\0") if b"=" in x)
        lib=e.get(b"LD_LIBRARY_PATH",b"").decode()
        if not lib:raise ValueError("library")
        env={**os.environ,"LD_LIBRARY_PATH":lib}
        def cli(cfg,cmd):return subprocess.check_output([str(self.a),"-C",str(cfg),"-rx",cmd],env=env,text=True,stderr=subprocess.STDOUT,timeout=3)
        # Never modify configuration or take down other channels.
        if any("0 active channels" not in cli(cfg,"core show channels count") for cfg in (self.m,self.d)):raise ValueError("active call")
        if not re.search(r"(?m)^\s*Contact:\s+62149/sip:62149@"+re.escape(self.desk_ip)+r"(?::[0-9]+)?(?:[;\s]|$)",cli(self.d,"pjsip show contacts")):raise ValueError("phone not registered")
        r=cli(self.m,"pjsip show registrations")
        if not all(re.search(r"reg-"+n+r"/[^\n]*\bRegistered\b",r) for n in ("2149","2175","2184")):raise ValueError("registration")
        if self.pid("greenlife-sip.service")!=mp or self.pid("greenlife-banafshe-desk.service")!=dp:raise ValueError("changed PID")
        if int(time.time())>=p["expires"]:raise ValueError("expired")
        # CLI may block until phone answers. Queue one process, no retry; the
        # application's success response means request launched, never answered.
        proc=subprocess.Popen([str(self.a),"-C",str(self.d),"-rx",command(p["phone"])],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        threading.Thread(target=proc.wait,daemon=True).start()
        return {"status":"queued"}
class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        if hasattr(socket,"SO_PEERCRED"):
            _,uid,_=struct.unpack("3i",self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid not in (0,os.getuid()):return
        self.connection.settimeout(3)
        try:
            raw=self.rfile.readline(2049)
            if not raw.endswith(b"\n") or len(raw)>2048:raise ValueError("format")
            now=time.time();p=validate(json.loads(raw),self.server.key,self.server.mode,self.server.allowed,now)
            reserve(self.server.db,p,now)
            result=self.server.pbx.start(p)
        except (ValueError,OSError,subprocess.SubprocessError,sqlite3.Error):result={"status":"unconfirmed"}
        self.wfile.write(json.dumps(result,separators=(",",":")).encode()+b"\n")
def serve(config_path,socket_path):
    conf=pathlib.Path(config_path);sock=pathlib.Path(socket_path)
    if conf.is_symlink() or conf.stat().st_uid!=os.getuid() or conf.stat().st_mode&0o077:raise RuntimeError("private config required")
    c=json.loads(conf.read_text())
    if set(c)!={"token","mode","test_phone_numbers","desk_ip"} or not TOKEN.fullmatch(c["token"]) or c["mode"] not in ("test","live"):raise ValueError("config")
    desk_ip=ipaddress.IPv4Address(c["desk_ip"])
    if not any(desk_ip in ipaddress.IPv4Network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):raise ValueError("desk IP must be private")
    phones=c["test_phone_numbers"]
    if not isinstance(phones,list) or (c["mode"]=="test" and (not 1<=len(phones)<=2 or any(not isinstance(n,str) or not PHONE.fullmatch(n) for n in phones))) or (c["mode"]=="live" and phones):raise ValueError("allowlist")
    parent=sock.parent
    if parent.is_symlink() or parent.stat().st_uid!=os.getuid() or parent.stat().st_mode&0o077:raise RuntimeError("private socket directory required")
    if sock.exists() or sock.is_symlink():
        if sock.is_symlink() or not stat.S_ISSOCK(sock.lstat().st_mode):raise RuntimeError("unsafe socket")
        with socket.socket(socket.AF_UNIX) as cprobe:
            try:cprobe.connect(str(sock))
            except ConnectionRefusedError:sock.unlink()
            else:raise RuntimeError("already running")
    os.umask(0o077)
    with socketserver.UnixStreamServer(str(sock),Handler) as server:
        os.chmod(sock,0o600);server.key=bytes.fromhex(c["token"]);server.mode=c["mode"];server.allowed=set(phones)
        server.db=conf.with_name("attempts.sqlite3");server.pbx=PBX(str(desk_ip))
        try:server.serve_forever(poll_interval=.5)
        finally:sock.unlink(missing_ok=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--config",required=True);p.add_argument("--socket",required=True);a=p.parse_args();serve(a.config,a.socket)
