import base64
import socket
import threading
import time
import unittest
import uuid
import struct

from live_media_relay import Denied, Relay
from live_audiosocket_adapter import ConsentReceipt, serve_connected, packet, read_packet, mix

CALLER=struct.pack("<160h",*([1000]*160))
BOT=struct.pack("<160h",*([1500]*160))
MIC=struct.pack("<160h",*([-250]*160))


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.relay=Relay(enabled=True)
        self.permission=threading.Event()
        self.permission.set()
        self.call_uuid=uuid.uuid4()
        self.threads=[]
        self.socks=[]
    def tearDown(self):
        for s in self.socks:
            try:s.close()
            except OSError:pass
        for t in self.threads:t.join(1)
    def receipt(self,listen="1",join="1",announcement=True):
        return ConsentReceipt(self.call_uuid,time.monotonic()+10,True,listen,True,join,announcement)
    def connect(self,receipt=None,identity=None,after_send=None):
        c,s=socket.socketpair()
        c.settimeout(1)
        self.socks.append(c)
        r=receipt if receipt is not None else self.receipt()
        th=threading.Thread(target=serve_connected,args=(s,self.relay,r,"rose",lambda pcm:BOT,self.permission.is_set),kwargs={"after_send":after_send},daemon=True)
        th.start();self.threads.append(th)
        try:c.sendall(packet(1,identity or self.call_uuid.bytes))
        except BrokenPipeError:pass
        return c
    def assert_closed(self,c):
        try:self.assertEqual(c.recv(1),b"")
        except ConnectionResetError:pass
    def available(self):
        for _ in range(100):
            calls=self.relay.available()
            if calls:return calls[0]
            time.sleep(.001)
        self.fail("No authorized call became available")
    def send_frame(self,c):
        c.sendall(packet(0x10,CALLER))
        return read_packet(c)[1]
    def test_no_permission_never_opens_relay(self):
        c=self.connect(self.receipt(listen="2"))
        self.assert_closed(c)
        self.assertEqual(self.relay.available(),[])
    def test_wrong_uuid_denied(self):
        c=self.connect(identity=uuid.uuid4().bytes)
        self.assert_closed(c)
        self.assertEqual(self.relay.available(),[])
    def test_listen_real_pcm_and_no_microphone(self):
        c=self.connect(self.receipt(join="2"))
        call=self.available()
        self.assertTrue(call["can_listen"]);self.assertFalse(call["can_join"])
        cid=call["call_id"];key=self.relay.connect(cid,"42","listen")["manager_key"]
        self.assertEqual(self.send_frame(c),BOT)
        self.assertEqual(self.send_frame(c),BOT)
        response=self.relay.manager_exchange(cid,"42",key)
        frames=[base64.b64decode(f) for f in response["frames"]]
        self.assertIn(mix(CALLER,BOT),frames)
        with self.assertRaises(Denied):
            self.relay.manager_exchange(cid,"42",key,[base64.b64encode(MIC).decode()])
    def test_join_manager_pcm_reaches_audiosocket(self):
        c=self.connect()
        call=self.available();self.assertTrue(call["can_join"])
        cid=call["call_id"];key=self.relay.connect(cid,"42","join")["manager_key"]
        self.relay.manager_exchange(cid,"42",key,[base64.b64encode(MIC).decode()])
        self.assertEqual(self.send_frame(c),MIC)
        self.relay.manager_exchange(cid,"42",key)
        self.assertEqual(self.send_frame(c),bytes(320))
        response=self.relay.manager_exchange(cid,"42",key)
        self.assertEqual(base64.b64decode(response["frames"][0]),mix(CALLER,MIC))
    def test_after_send_only_for_transmitted_frames(self):
        sent=[]
        c=self.connect(self.receipt(join="2"),after_send=lambda i,o:sent.append((i,o)))
        self.available()
        self.assertEqual(self.send_frame(c),BOT)
        for _ in range(100):
            if sent:break
            time.sleep(.001)
        self.assertEqual(sent,[(CALLER,BOT)])
        self.permission.clear()
        try:c.sendall(packet(0x10,CALLER))
        except OSError:pass
        self.assert_closed(c)
        self.assertEqual(sent,[(CALLER,BOT)])

    def test_join_announcement_missing(self):
        c=self.connect(self.receipt(announcement=False))
        call=self.available();self.assertFalse(call["can_join"])
        with self.assertRaises(Denied):self.relay.connect(call["call_id"],"42","join")
        self.assertEqual(self.send_frame(c),BOT)
    def test_revocation_before_next_media_closes_and_flushes(self):
        c=self.connect()
        call=self.available()
        cid=call["call_id"];key=self.relay.connect(cid,"42","join")["manager_key"]
        frames=[base64.b64encode(MIC).decode()]*3
        self.relay.manager_exchange(cid,"42",key,frames)
        self.assertEqual(self.send_frame(c),MIC)
        self.permission.clear()
        try:c.sendall(packet(0x10,CALLER))
        except OSError:pass
        self.assert_closed(c)
        self.assertEqual(self.relay.available(),[])
        with self.assertRaises(Denied):self.relay.manager_exchange(cid,"42",key)
    def test_hangup_and_receipt_replay(self):
        receipt=self.receipt()
        c=self.connect(receipt)
        self.available()
        c.sendall(packet(0))
        self.assert_closed(c)
        self.assertEqual(self.relay.available(),[])
        replay=self.connect(receipt)
        self.assert_closed(replay)
    def test_bad_media_does_not_create_dtmf_consent(self):
        c=self.connect(self.receipt(join="2"))
        self.available()
        c.sendall(packet(3,b"1")) # not supported by Asterisk 22.2 application
        self.assert_closed(c)
        self.assertEqual(self.relay.available(),[])
    def test_optout_callback_unavailable_no_call(self):
        self.permission.clear()
        c=self.connect()
        self.assert_closed(c)
        self.assertEqual(self.relay.available(),[])

if __name__=="__main__":unittest.main()
