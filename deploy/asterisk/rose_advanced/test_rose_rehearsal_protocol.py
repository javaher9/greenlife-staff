import unittest,socket,uuid,threading
from rose_rehearsal_protocol import run_socketpair,packet,read_packet
from rose_media_bridge import ConsentRecorder,RecordingWitness,FRAME,ZERO
class Bot:
    closing_ready=False
    def __init__(self):self.closed=False
    def __call__(self,frame):return b"\x01\x00"*160
    def close(self):self.closed=True
class WireTests(unittest.TestCase):
    def test_wire_real_frame_round_trip_and_consent(self):
        a,b=socket.socketpair();call=uuid.uuid4();bot=Bot()
        rec=ConsentRecorder(call,"leg", "b"*64,lambda:True,consent_mode="dtmf_fixture")
        evt=lambda event,direction="",digit="",sha="": RecordingWitness(call,"leg",event,direction,digit,sha)
        t=threading.Thread(target=run_socketpair,args=(a,call,bot,rec));t.start()
        try:
            b.sendall(packet(1,call.bytes));b.sendall(packet(0x10,ZERO))
            self.assertEqual(read_packet(b),(0x10,b"\x01\x00"*160)); self.assertEqual(rec.data,b"")
            rec.event(evt("prompt-completed",sha="b"*64));rec.event(evt("DTMFEnd","Received","1"))
            b.sendall(packet(0x10,ZERO));self.assertEqual(read_packet(b)[0],0x10)
            b.sendall(packet(0));t.join(2);self.assertTrue(bot.closed)
            rec.event(evt("Hangup"));self.assertTrue(rec.export_wav().startswith(b"RIFF"))
        finally:b.close();t.join(2)
    def test_wrong_uuid_does_not_record(self):
        a,b=socket.socketpair();call=uuid.uuid4();bot=Bot()
        rec=ConsentRecorder(call,"leg","b"*64,lambda:True,consent_mode="dtmf_fixture")
        t=threading.Thread(target=run_socketpair,args=(a,call,bot,rec));t.start()
        b.sendall(packet(1,uuid.uuid4().bytes));t.join(2);b.close()
        self.assertTrue(rec.revoked);self.assertTrue(bot.closed)
if __name__=="__main__":unittest.main()
