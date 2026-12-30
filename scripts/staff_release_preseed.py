"""Optional owner-only release ZIP staging. No live filesystem writes or network.

CLI root is fixed; a missing marker preserves ordinary stock artifact download.
All actual release identity and backup/health gates remain in stock deploy.yml.
"""
import argparse
import hashlib
import os
import re
import stat
import sys
import time
from pathlib import Path

ROOT=Path('/home/ubuntu/greenlife-release-preseed')
WAIT_SECONDS=900
MARKER_MAX_AGE=7200
MAX_ZIP_BYTES=2_000_000_000
MAX_INNER_BYTES=2_000_000_000
HEX40=re.compile(r'[0-9a-f]{40}\Z')
HEX64=re.compile(r'[0-9a-f]{64}\Z')


def _private_regular(st,uid):
    return stat.S_ISREG(st.st_mode) and st.st_uid==uid and st.st_nlink==1 and not (stat.S_IMODE(st.st_mode)&0o077)


def _private_dir(st,uid):
    return stat.S_ISDIR(st.st_mode) and st.st_uid==uid and stat.S_IMODE(st.st_mode)==0o700


def _open_file(dfd,name,uid):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dfd)
    if not _private_regular(os.fstat(fd),uid):
        os.close(fd);raise ValueError('staging file must be owner-only regular and single-link')
    return fd


def check_zip_size(path):
    info=Path(path).lstat()
    if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=MAX_ZIP_BYTES:
        raise ValueError('invalid transport ZIP size or type')


def check_zip_member(archive):
    members=archive.infolist()
    if len(members)!=1 or members[0].filename!='staff-image.tar.gz' or not 0<members[0].file_size<=MAX_INNER_BYTES:
        raise ValueError('unexpected artifact ZIP member or size')
    return members[0]


def stage(root,revision,digest,transport,*,wait_seconds=WAIT_SECONDS,clock=time.monotonic,sleep=time.sleep,wall=time.time):
    if not HEX40.fullmatch(revision) or not HEX64.fullmatch(digest):raise ValueError('invalid revision or digest')
    uid=os.geteuid()
    tfd=os.open(transport,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        if not _private_dir(os.fstat(tfd),uid):raise ValueError('private transport directory required')
        return _stage(root,revision,digest,tfd,uid,wait_seconds,clock,sleep,wall)
    finally:os.close(tfd)


def _stage(root,revision,digest,tfd,uid,wait_seconds,clock,sleep,wall):
    try:dfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    except FileNotFoundError:return False
    try:
        if not _private_dir(os.fstat(dfd),uid):raise ValueError('private staging directory required')
        marker=f'{revision}.wait'
        try:mfd=_open_file(dfd,marker,uid)
        except FileNotFoundError:return False
        with os.fdopen(mfd,'rb') as mf:
            age=wall()-os.fstat(mf.fileno()).st_mtime
            if not 0<=age<=MARKER_MAX_AGE or mf.read(128) not in (revision.encode(),revision.encode()+b'\n'):
                raise ValueError('invalid or stale exact-release marker')
        # Explicit marker authorizes bounded waiting only, not a release or any live data change.
        deadline=clock()+wait_seconds
        while True:
            try:fd=_open_file(dfd,f'{digest}.zip',uid);break
            except FileNotFoundError:
                if clock()>=deadline:raise TimeoutError('owner-staged release did not arrive; no live changes')
                sleep(min(5,max(0,deadline-clock())))
        dest='image.zip';created=False
        try:
            with os.fdopen(fd,'rb') as source:
                if not 0<os.fstat(source.fileno()).st_size<=MAX_ZIP_BYTES:raise ValueError('invalid ZIP size')
                h=hashlib.sha256();count=0
                target_fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=tfd)
                created=True
                with os.fdopen(target_fd,'wb') as target:
                    for chunk in iter(lambda:source.read(1024*1024),b''):
                        count+=len(chunk)
                        if count>MAX_ZIP_BYTES:raise ValueError('ZIP size limit exceeded')
                        h.update(chunk);target.write(chunk)
                if h.hexdigest()!=digest:raise ValueError('uploaded artifact digest mismatch')
            return True
        except BaseException:
            if created:os.unlink(dest,dir_fd=tfd)
            raise
    finally:os.close(dfd)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('revision');parser.add_argument('digest');parser.add_argument('transport');args=parser.parse_args()
    try:used=stage(ROOT,args.revision,args.digest,args.transport)
    except (OSError,ValueError,TimeoutError) as exc:
        print(f'Preseed stopped: {type(exc).__name__}; no live source changed.',file=sys.stderr);return 1
    if not used:return 3  # normal stock download
    print('Owner-staged artifact ZIP verified.');return 0


if __name__=='__main__':raise SystemExit(main())
