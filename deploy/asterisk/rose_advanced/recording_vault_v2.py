"""Private encrypted Opus vault prototype. Synthetic test mode only.

No web route, browser link, live feed, or external storage provisioned. Future
Staff caller must supply server-authenticated owner policy and current access
checks; never construct the actor from user-submitted role/id fields.
"""
from __future__ import annotations
import json,os,re,stat,threading,time,uuid,fcntl
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_OPUS_BYTES=2*1024*1024
MAX_RETENTION=7*24*60*60
MAX_ARCHIVE_BYTES=1024**3
MIN_FREE_BYTES=5*1024**3
MIN_FREE_PERCENT=10
WRITE_HEADROOM=64*1024
class AccessDenied(Exception):pass

@dataclass(frozen=True)
class AuthenticatedOwner:
    """Created by future trusted Staff auth wrapper, policy rechecks active session."""
    subject:str
    session_handle:object

class PrivateRecordingVault:
    def __init__(self,directory:Path,key:bytes,authorize,*,retention_seconds=MAX_RETENTION,mode="disabled",clock=time.time,audit=None,max_archive_bytes=MAX_ARCHIVE_BYTES,min_free_bytes=MIN_FREE_BYTES,min_free_percent=MIN_FREE_PERCENT):
        if mode!="synthetic":raise ValueError("real storage disabled")
        if type(key)is not bytes or len(key)!=32 or not callable(authorize):raise ValueError("key/policy unavailable")
        if type(retention_seconds)is not int or not 1<=retention_seconds<=MAX_RETENTION:raise ValueError("retention out of bounds")
        if type(max_archive_bytes)is not int or not 1<=max_archive_bytes<=MAX_ARCHIVE_BYTES:raise ValueError("archive limit out of bounds")
        if type(min_free_bytes)is not int or min_free_bytes<MIN_FREE_BYTES:raise ValueError("free reserve out of bounds")
        if type(min_free_percent)is not int or not MIN_FREE_PERCENT<=min_free_percent<=100:raise ValueError("free reserve out of bounds")
        self.max_archive_bytes=max_archive_bytes;self.min_free_bytes=min_free_bytes;self.min_free_percent=min_free_percent
        self.dir=Path(directory);self.key=key;self.policy=authorize;self.clock=clock;self.retention=retention_seconds
        self.audit=audit if callable(audit) else lambda event,call_id:None;self.lock=threading.RLock()
        # Caller creates an isolated private directory; never broaden rights automatically.
        self._directory_check()
    def _directory_check(self):
        st=self.dir.lstat()
        if not stat.S_ISDIR(st.st_mode) or self.dir.is_symlink() or st.st_mode&0o077 or st.st_uid!=os.getuid():
            raise AccessDenied("private vault unavailable")
    @contextmanager
    def _writer_lock(self):
        # Serialize capacity checks and writes across calls/processes on the same
        # local vault. Never use a network filesystem for this prototype.
        self._directory_check()
        fd=os.open(self.dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
    def _capacity_snapshot(self,size):
        # Count all entries, including stale temp files. Only authenticated
        # recordings in this owner's private vault are eligible for rotation.
        fs=os.statvfs(self.dir);block=max(fs.f_frsize,4096)
        additional=((size+block-1)//block)*block+WRITE_HEADROOM
        free=fs.f_bavail*fs.f_frsize
        reserve=max(self.min_free_bytes,(fs.f_blocks*fs.f_frsize*self.min_free_percent+99)//100)
        entries=[]
        for path in self.dir.iterdir():
            try:st=path.lstat()
            except FileNotFoundError:continue
            if not stat.S_ISREG(st.st_mode):raise AccessDenied("unexpected vault entry")
            entries.append((path,st,max(st.st_size,st.st_blocks*512,block)))
        return additional,free,reserve,fs.f_favail,entries
    def _capacity_check(self,size,owner_id):
        additional,free,reserve,inodes,entries=self._capacity_snapshot(size)
        used=sum(row[2] for row in entries)
        if additional>self.max_archive_bytes:raise AccessDenied("recording archive limit")
        if used+additional<=self.max_archive_bytes and free-additional>=reserve and inodes!=0:return
        # First construct a feasible deletion plan. Do not delete any recording
        # if the current write cannot fit even after rotating eligible history.
        plan=[]
        for path,st,allocated in sorted(entries,key=lambda row:(row[1].st_mtime_ns,row[0].name)):
            if not re.fullmatch(r"[0-9a-f]{32}\.sealed",path.name) or st.st_nlink!=1 or st.st_uid!=os.getuid() or st.st_mode&0o077:continue
            call_id=uuid.UUID(hex=path.stem)
            try:obj,_=self._read_encrypted(call_id)
            except AccessDenied:continue
            if obj["owner"]!=owner_id:continue
            plan.append((call_id,path,st))
            used-=allocated;free+=st.st_blocks*512;inodes+=1
            if used+additional<=self.max_archive_bytes and free-additional>=reserve and inodes!=0:break
        if used+additional>self.max_archive_bytes:raise AccessDenied("recording archive limit")
        if free-additional<reserve or inodes==0:raise AccessDenied("recording storage reserve")
        for call_id,path,old in plan:
            # A path must still refer to the original eligible file.
            try:current=path.lstat()
            except FileNotFoundError:continue
            if (current.st_dev,current.st_ino,current.st_mtime_ns,current.st_size,current.st_nlink)!=(old.st_dev,old.st_ino,old.st_mtime_ns,old.st_size,old.st_nlink):
                raise AccessDenied("vault entry changed")
            self.revoke_internal(call_id)
            self.audit("rotated",call_id)
        # Other applications may consume disk space concurrently; retain the
        # reserve even when rolling archive cleanup is not enough.
        additional,free,reserve,inodes,entries=self._capacity_snapshot(size)
        if sum(row[2] for row in entries)+additional>self.max_archive_bytes:raise AccessDenied("recording archive limit")
        if free-additional<reserve or inodes==0:raise AccessDenied("recording storage reserve")
    def _path(self,call_uuid):
        if not isinstance(call_uuid,uuid.UUID):raise AccessDenied("invalid recording")
        return self.dir/(call_uuid.hex+".sealed")
    def _allowed(self,actor,call_id,operation,owner):
        # authorize is trusted server integration, default deny on error; do not expose public route.
        if not isinstance(actor,AuthenticatedOwner) or actor.subject!=owner:return False
        try:return self.policy(actor,call_id,operation,owner) is True
        except Exception:return False
    @staticmethod
    def _aad(call_uuid):return b"greenlife-rose-record-v2:"+call_uuid.bytes
    def _read_encrypted(self,call_uuid):
        self._directory_check();path=self._path(call_uuid)
        try:
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            with os.fdopen(fd,"rb") as f:
                st=os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or st.st_size>MAX_OPUS_BYTES+8192:
                    raise AccessDenied("recording unavailable")
                raw=f.read(MAX_OPUS_BYTES+8193)
            if len(raw)<28:raise AccessDenied("recording unavailable")
            decoded=AESGCM(self.key).decrypt(raw[:12],raw[12:],self._aad(call_uuid))
            meta,opus=decoded.split(b"\n",1)
            obj=json.loads(meta)
            if set(obj)!={"owner","expires","mode"} or obj["mode"]!="synthetic" or not isinstance(obj["owner"],str):
                raise AccessDenied("recording unavailable")
            if type(obj["expires"]) not in {int,float} or not opus.startswith(b"OggS") or len(opus)>MAX_OPUS_BYTES:
                raise AccessDenied("recording unavailable")
            return obj,opus
        except (OSError,ValueError,TypeError,KeyError,AccessDenied) as exc:
            raise AccessDenied("recording unavailable") from None
        except Exception:raise AccessDenied("recording unavailable") from None
    def seal_synthetic(self,call_uuid,owner_id,opus):
        if type(owner_id)is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",owner_id):
            raise ValueError("invalid owner")
        if type(opus)is not bytes or not opus.startswith(b"OggS") or len(opus)>MAX_OPUS_BYTES:raise ValueError("invalid Opus")
        with self.lock,self._writer_lock():
            self._directory_check();path=self._path(call_uuid)
            if path.exists() or path.is_symlink():raise AccessDenied("duplicate recording")
            meta=json.dumps({"owner":owner_id,"expires":self.clock()+self.retention,"mode":"synthetic"},separators=(",",":")).encode()
            nonce=os.urandom(12);enc=nonce+AESGCM(self.key).encrypt(nonce,meta+b"\n"+opus,self._aad(call_uuid))
            self._capacity_check(len(enc),owner_id)
            tmp=self.dir/("."+uuid.uuid4().hex+".tmp")
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            linked=False
            try:
                with os.fdopen(fd,"wb") as f:f.write(enc);f.flush();os.fsync(f.fileno())
                # Atomic link refuses existing target including symlink (no overwrite).
                os.link(tmp,path,follow_symlinks=False);linked=True
                dfd=os.open(self.dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:os.fsync(dfd)
                finally:os.close(dfd)
                self.audit("sealed",call_uuid)
            except Exception:
                if linked:path.unlink(missing_ok=True)
                raise
            finally:tmp.unlink(missing_ok=True)
    def read(self,actor,call_uuid):
        with self.lock:
            obj,opus=self._read_encrypted(call_uuid)
            if self.clock()>=obj["expires"]:
                self.revoke_internal(call_uuid);raise AccessDenied("recording unavailable")
            if not self._allowed(actor,call_uuid,"read",obj["owner"]):
                self.audit("read_denied",call_uuid);raise AccessDenied("recording unavailable")
            self.audit("read",call_uuid);return opus
    def delete(self,actor,call_uuid):
        with self.lock:
            obj,_=self._read_encrypted(call_uuid)
            if not self._allowed(actor,call_uuid,"delete",obj["owner"]):
                self.audit("delete_denied",call_uuid);raise AccessDenied("recording unavailable")
            self.revoke_internal(call_uuid)
    def revoke_internal(self,call_uuid):
        """Trusted per-call revocation only; do not bind this method to HTTP."""
        with self.lock:
            self._directory_check();path=self._path(call_uuid)
            if path.exists() or path.is_symlink():
                path.unlink()
                dfd=os.open(self.dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:os.fsync(dfd)
                finally:os.close(dfd)
                self.audit("deleted",call_uuid)
    def purge_expired(self):
        """Private retention cleanup entry point. Real scheduler not configured."""
        removed=0
        with self.lock:
            self._directory_check()
            for p in self.dir.glob("*.sealed"):
                try:
                    call_id=uuid.UUID(hex=p.stem);obj,_=self._read_encrypted(call_id)
                    if self.clock()>=obj["expires"]:
                        self.revoke_internal(call_id);removed+=1
                except (ValueError,AccessDenied):continue
        return removed
