import os,tempfile,unittest,uuid,threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from recording_vault_v2 import PrivateRecordingVault,AccessDenied,AuthenticatedOwner,MIN_FREE_BYTES

class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.owner=AuthenticatedOwner("42",object())
        self.clock=100
        self.payload=b"OggS"+b"a"*100000
    def vault(self,cap=180000):
        return PrivateRecordingVault(self.path,b"x"*32,lambda actor,*_:actor is self.owner,
            mode="synthetic",max_archive_bytes=cap,clock=lambda:self.clock,retention_seconds=10)
    def test_quota_rotates_oldest_and_retains_newest(self):
        v=self.vault(285000);a,b,c=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
        v.seal_synthetic(a,"42",self.payload)
        os.utime(self.path/(a.hex+".sealed"),(100,100))
        v.seal_synthetic(b,"42",self.payload)
        os.utime(self.path/(b.hex+".sealed"),(200,200))
        v.seal_synthetic(c,"42",self.payload)
        with self.assertRaises(AccessDenied):v.read(self.owner,a)
        self.assertEqual(v.read(self.owner,b),self.payload)
        self.assertEqual(v.read(self.owner,c),self.payload)
        self.assertEqual(len(list(self.path.iterdir())),2)
    def test_oversize_preserves_existing_archive(self):
        v=self.vault();a=uuid.uuid4()
        v.seal_synthetic(a,"42",self.payload)
        with self.assertRaisesRegex(AccessDenied,"archive limit"):
            v.seal_synthetic(uuid.uuid4(),"42",b"OggS"+b"x"*200000)
        self.assertEqual(v.read(self.owner,a),self.payload)
    def test_other_owner_and_corrupt_files_not_evicted(self):
        v=self.vault();a=uuid.uuid4()
        v.seal_synthetic(a,"43",self.payload)
        with self.assertRaisesRegex(AccessDenied,"archive limit"):
            v.seal_synthetic(uuid.uuid4(),"42",self.payload)
        self.assertTrue((self.path/(a.hex+".sealed")).exists())
        v.revoke_internal(a)
        (self.path/(a.hex+".sealed")).write_bytes(b"invalid"*15000)
        with self.assertRaisesRegex(AccessDenied,"archive limit"):
            v.seal_synthetic(uuid.uuid4(),"42",self.payload)
        self.assertTrue((self.path/(a.hex+".sealed")).exists())
    def test_impossible_disk_reserve_preserves_archive(self):
        v=self.vault();a=uuid.uuid4();v.seal_synthetic(a,"42",self.payload)
        fake=SimpleNamespace(f_frsize=4096,f_bavail=MIN_FREE_BYTES//4096-1024,f_blocks=1024**3//4096*20,f_favail=100)
        with patch("recording_vault_v2.os.statvfs",return_value=fake):
            with self.assertRaisesRegex(AccessDenied,"storage reserve"):v.seal_synthetic(uuid.uuid4(),"42",self.payload)
        self.assertEqual(v.read(self.owner,a),self.payload)
    def test_low_space_blocks_without_temp(self):
        v=self.vault()
        fake=SimpleNamespace(f_frsize=4096,f_bavail=MIN_FREE_BYTES//4096,f_blocks=1024**3//4096*20,f_favail=100)
        with patch("recording_vault_v2.os.statvfs",return_value=fake):
            with self.assertRaisesRegex(AccessDenied,"storage reserve"):v.seal_synthetic(uuid.uuid4(),"42",self.payload)
        self.assertEqual(list(self.path.iterdir()),[])
    def test_percent_reserve(self):
        v=self.vault()
        fake=SimpleNamespace(f_frsize=4096,f_bavail=6*1024**3//4096,f_blocks=100*1024**3//4096,f_favail=100)
        with patch("recording_vault_v2.os.statvfs",return_value=fake):
            with self.assertRaisesRegex(AccessDenied,"storage reserve"):v.seal_synthetic(uuid.uuid4(),"42",self.payload)
    def test_concurrent_writers_share_quota(self):
        vs=[self.vault(),self.vault()];barrier=threading.Barrier(2);results=[]
        def run(v):
            barrier.wait()
            try:v.seal_synthetic(uuid.uuid4(),"42",self.payload);results.append("sealed")
            except AccessDenied:results.append("denied")
        ts=[threading.Thread(target=run,args=(v,)) for v in vs]
        for t in ts:t.start()
        for t in ts:t.join(5)
        self.assertCountEqual(results,["sealed","sealed"])
        self.assertEqual(len(list(self.path.iterdir())),1)
    def test_stale_temp_counts(self):
        v=self.vault()
        (self.path/".leftover.tmp").write_bytes(b"x"*100000)
        with self.assertRaisesRegex(AccessDenied,"archive limit"):v.seal_synthetic(uuid.uuid4(),"42",self.payload)
        self.assertEqual(len(list(self.path.iterdir())),1)
if __name__=="__main__":unittest.main()
