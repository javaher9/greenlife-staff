"""CI-only bridge from real Local Asterisk PCM to private Staff browser fixture.

Run inside the same isolated Asterisk container as the existing synthetic lab.
The exported bundle is temporary, encrypted synthetic-only media and a random
test key, never a GitHub artifact, production credential, or patient recording.
"""
import json,os,tempfile,threading,time,uuid
from pathlib import Path
from unittest.mock import patch
from combined_asterisk_local_lab import (
    SpokenLab,Ami,Manager,UnixWorker,Relay,server_factory,run_case,denied,
    RECORD_SHA,WITHDRAWAL_SHA,
)
from recording_vault_v2 import PrivateRecordingVault,AuthenticatedOwner,WRITE_HEADROOM


def local_pass(root,vault,owner,assistant,withdraw=False):
    root.mkdir(mode=0o700)
    lab=SpokenLab(root)
    relay=Relay(enabled=True)
    wt=uuid.uuid4().hex+uuid.uuid4().hex;mt=uuid.uuid4().hex+uuid.uuid4().hex
    Server,Handler=server_factory(relay,wt,mt)
    sock=str(root/"relay.sock")
    service=Server(sock,Handler);os.chmod(sock,0o600)
    thread=threading.Thread(target=service.serve_forever,daemon=True);thread.start()
    try:
        # The private CLI socket may exist just before loopback AMI has bound.
        # Retry the same disposable instance's connection, never originate or
        # relaunch a second Asterisk process.
        def ready_ami(port,secret):
            deadline=time.monotonic()+4
            while True:
                try:return Ami(port,secret)
                except ConnectionRefusedError:
                    if time.monotonic()>=deadline:raise
                    time.sleep(.05)
        with patch("combined_asterisk_local_lab.Ami",ready_ami):
            lab.launch()
        manager=Manager(sock,mt);worker=UnixWorker(sock,wt)
        with patch("recording_v2.NOTICE_SHA",RECORD_SHA),patch("recording_v2.WITHDRAWAL_SHA",WITHDRAWAL_SHA):
            run_case(lab,"record",worker,manager,vault,owner,assistant=assistant)
            if withdraw:
                run_case(lab,"withdraw",worker,manager,vault,owner,assistant=assistant)
                denied(lambda:vault.read(owner,lab.ids["withdraw"]))
        assert manager.exchange("available",{})==[]
        return lab.ids["record"],lab.ids["withdraw"] if withdraw else None
    finally:
        lab.close();service.shutdown();service.server_close();thread.join(2)


def private_write(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:f.write(data)


def main():
    os.umask(0o077)
    assert os.environ.get("GL_SYNTHETIC_LOCAL_ONLY")=="1"
    bundle=Path(os.environ["GL_SYNTHETIC_PHASE4_BUNDLE"])
    assert bundle.is_absolute() and bundle.is_dir() and not bundle.is_symlink()
    st=bundle.stat();assert st.st_uid==os.getuid() and st.st_mode&0o077==0
    assert not tuple(bundle.iterdir())
    vd=bundle/"vault";vd.mkdir(mode=0o700)
    key=os.urandom(32);owner=AuthenticatedOwner("42",object())
    # Keep exactly one allocated short fixture plus headroom in the ring.
    block=max(os.statvfs(vd).f_frsize,4096);events=[]
    vault=PrivateRecordingVault(vd,key,lambda actor,*_:actor is owner,
        mode="synthetic",max_archive_bytes=block+WRITE_HEADROOM,
        audit=lambda event,call:events.append((event,call)))
    with tempfile.TemporaryDirectory(prefix="p4-local-") as d:
        root=Path(d)
        old,withdrawn=local_pass(root/"a",vault,owner,"rose",withdraw=True)
        assert vault.read(owner,old).startswith(b"OggS")
        new,_=local_pass(root/"b",vault,owner,"yasaman")
        assert ("rotated",old) in events
        assert sorted(p.name for p in vd.iterdir())==[new.hex+".sealed"]
        denied(lambda:vault.read(owner,old))
        denied(lambda:vault.read(owner,withdrawn))
        assert vault.read(owner,new).startswith(b"OggS")
    # Only CI runner's private temporary mount; not an uploaded artifact.
    private_write(bundle/"key.fixture",key)
    private_write(bundle/"manifest.json",json.dumps({"mode":"synthetic-local-only",
        "current":str(new),"rotated":str(old),"withdrawn":str(withdrawn)},separators=(",",":")).encode())
    print("ACTUAL_LOCAL_OPUS_RING_ROTATED_OLD_AND_WITHDRAWAL_NOT_SAVED; READY_FOR_STAFF_BROWSER",flush=True)

if __name__=="__main__":main()
