"""Local-only AudioSocket wire rehearsal, with optional after-send consent capture.
Uses Unix socketpair solely, never opens a TCP listener or connects to a call.
"""
import struct, socket, uuid
from rose_media_bridge import FRAME

def exact(sock,n):
    data=bytearray()
    while len(data)<n:
        part=sock.recv(n-len(data))
        if not part:raise EOFError
        data.extend(part)
    return bytes(data)
def packet(kind,data=b""):
    return struct.pack("!BH",kind,len(data))+data
def read_packet(sock):
    kind,size=struct.unpack("!BH",exact(sock,3))
    if not ((kind==0 and size==0) or (kind==1 and size==16) or
            (kind==0x10 and 0<size<=FRAME*12 and size%FRAME==0)):
        raise ValueError("unexpected packet")
    return kind,exact(sock,size)
def run_socketpair(sock,session_uuid,bot,recorder=None):
    """Synthetic lab only; supplied sock must be AF_UNIX; any errors close and discard."""
    if sock.family!=socket.AF_UNIX or not isinstance(session_uuid,uuid.UUID):
        raise ValueError("only local synthetic socketpair")
    sock.settimeout(.5)
    normal=False
    try:
        if read_packet(sock)!=(1,session_uuid.bytes): raise ValueError("session mismatch")
        for _ in range(9000): # <=180s of 20ms audio by count
            kind,data=read_packet(sock)
            if kind==0:
                normal=True;return
            if kind!=0x10: raise ValueError("unexpected packet")
            for offset in range(0,len(data),FRAME):
                if bot.closing_ready:
                    sock.sendall(packet(0))
                    normal=True;return
                caller=data[offset:offset+FRAME]
                outgoing=bot(caller)
                if type(outgoing) is not bytes or len(outgoing)!=FRAME: raise ValueError("invalid reply frame")
                sock.sendall(packet(0x10,outgoing))
                if recorder:recorder.append(caller,outgoing)
    except (ValueError,OSError,EOFError):
        pass
    finally:
        if recorder and not normal:recorder.revoke()
        bot.close()
        sock.close()
