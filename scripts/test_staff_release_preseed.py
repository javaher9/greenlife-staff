import hashlib
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path
from staff_release_preseed import stage,check_zip_size,check_zip_member

R='a'*40
DATA=b'synthetic transport'
D=hashlib.sha256(DATA).hexdigest()

class PreseedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.root=root/'stage';self.target=root/'transport';self.target.mkdir(mode=0o700)
    def marker(self):
        self.root.mkdir(mode=0o700,exist_ok=True);p=self.root/f'{R}.wait';p.write_text(R+'\n');p.chmod(0o600);return p
    def seed(self,data=DATA):
        p=self.root/f'{D}.zip';p.write_bytes(data);p.chmod(0o600);return p
    def test_absence_preserves_stock_download(self):
        self.assertFalse(stage(self.root,R,D,self.target));self.root.mkdir(mode=0o700);self.seed();self.assertFalse(stage(self.root,R,D,self.target));self.assertFalse((self.target/'image.zip').exists())
    def test_exact_owner_marker_digest(self):
        self.marker();self.seed();self.assertTrue(stage(self.root,R,D,self.target));self.assertEqual((self.target/'image.zip').read_bytes(),DATA)
    def test_wrong_digest_no_target(self):
        self.marker();self.seed(b'wrong');
        with self.assertRaises(ValueError):stage(self.root,R,D,self.target)
        self.assertFalse((self.target/'image.zip').exists())
    def test_symlink_and_permissions_hold(self):
        self.marker();source=self.seed();source.unlink();source.symlink_to(self.root/f'{R}.wait')
        with self.assertRaises(OSError):stage(self.root,R,D,self.target)
        source.unlink();self.seed().chmod(0o644)
        with self.assertRaises(ValueError):stage(self.root,R,D,self.target)
    def test_timeout_and_marker_mismatch(self):
        marker=self.marker()
        with self.assertRaises(TimeoutError):stage(self.root,R,D,self.target,wait_seconds=0)
        marker.write_text('other')
        with self.assertRaises(ValueError):stage(self.root,R,D,self.target)
    def test_partial_name_not_consumed(self):
        self.marker();(self.root/f'{D}.zip.part').write_bytes(DATA)
        with self.assertRaises(TimeoutError):stage(self.root,R,D,self.target,wait_seconds=0)
    def test_hardlink_rejected_and_existing_target_untouched(self):
        self.marker();source=self.seed();os.link(source,self.root/'second')
        with self.assertRaises(ValueError):stage(self.root,R,D,self.target)
        (self.root/'second').unlink();dest=self.target/'image.zip';dest.write_bytes(b'old')
        with self.assertRaises(FileExistsError):stage(self.root,R,D,self.target)
        self.assertEqual(dest.read_bytes(),b'old')

    def test_transport_directory_symlink_rejected(self):
        self.marker();self.seed();alias=self.target.parent/'alias';alias.symlink_to(self.target,target_is_directory=True)
        with self.assertRaises(OSError):stage(self.root,R,D,alias)
        self.assertFalse((self.target/'image.zip').exists())
    def test_relative_fd_survives_transport_path_swap(self):
        self.marker();original=self.target.parent/'original';called=False
        def swap(_):
            nonlocal called
            if not called:
                self.target.rename(original);self.target.mkdir(mode=0o700);self.seed();called=True
        self.assertTrue(stage(self.root,R,D,self.target,sleep=swap));self.assertEqual((original/'image.zip').read_bytes(),DATA)
        self.assertFalse((self.target/'image.zip').exists());self.assertEqual((original/'image.zip').stat().st_mode&0o777,0o600)
    def test_fallback_zip_size_and_exact_bounded_member(self):
        z=self.target/'sample.zip'
        with zipfile.ZipFile(z,'w') as archive:archive.writestr('staff-image.tar.gz',DATA)
        check_zip_size(z)
        with zipfile.ZipFile(z) as archive:
            self.assertEqual(check_zip_member(archive).file_size,len(DATA))
            with patch('staff_release_preseed.MAX_INNER_BYTES',1),self.assertRaises(ValueError):check_zip_member(archive)
        with patch('staff_release_preseed.MAX_ZIP_BYTES',1),self.assertRaises(ValueError):check_zip_size(z)
        with zipfile.ZipFile(z,'a') as archive:archive.writestr('unexpected',b'no')
        with zipfile.ZipFile(z) as archive,self.assertRaises(ValueError):check_zip_member(archive)

if __name__=='__main__':unittest.main()
