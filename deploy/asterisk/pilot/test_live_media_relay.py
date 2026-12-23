import base64
import unittest
import json
import socket
import threading
from live_media_relay import Denied, Relay
from live_media_relay_server import dispatch, server_factory

FRAME = base64.b64encode(b"\x01\x01"*160).decode()
MIC = base64.b64encode(b"\x02\x02"*160).decode()

class RelayTests(unittest.TestCase):
    def setUp(self):
        self.clock=0.0
        self.r=Relay(enabled=True,now=lambda:self.clock)
        result=self.r.open_call()
        self.id,self.worker=result["call_id"],result["worker_lease"]
    def allow(self):
        return self.r.consent(self.id,self.worker,"listen",True,"listen-v1")
    def join_allow(self):
        self.allow()
        return self.r.consent(self.id,self.worker,"join",True,"join-v1",True)
    def listen(self):
        self.allow()
        return self.r.connect(self.id,"42","listen")["manager_key"]
    def joining(self):
        self.join_allow()
        return self.r.connect(self.id,"42","join")["manager_key"]
    def exchange(self,key,mic=None):
        return self.r.manager_exchange(self.id,"42",key,mic)
    def test_disabled_default(self):
        with self.assertRaises(Denied):Relay().open_call()
    def test_no_consent_no_visible_call_no_connect(self):
        self.assertEqual(self.r.available(),[])
        with self.assertRaises(Denied):self.r.connect(self.id,"42","listen")
    def test_wrong_disclosure_denied(self):
        self.r.consent(self.id,self.worker,"listen",True,"unknown")
        self.assertEqual(self.r.available(),[])
    def test_bad_worker_lease_denied(self):
        with self.assertRaises(Denied):self.r.consent(self.id,"bad","listen",True,"listen-v1")
    def test_listen_only_one_way(self):
        key=self.listen()
        self.assertEqual(self.r.worker_exchange(self.id,self.worker,[FRAME]),{"joined":False,"generation":0,"frames":[]})
        self.assertEqual(self.exchange(key),{"frames":[FRAME],"mode":"listen"})
        with self.assertRaises(Denied):self.exchange(key,[MIC])
    def test_no_preconnection_audio(self):
        self.allow()
        self.r.worker_exchange(self.id,self.worker,[FRAME])
        key=self.r.connect(self.id,"42","listen")["manager_key"]
        self.assertEqual(self.exchange(key)["frames"],[])
    def test_join_is_distinct(self):
        self.allow()
        with self.assertRaises(Denied):self.r.connect(self.id,"42","join")
        self.r.consent(self.id,self.worker,"join",True,"join-v1",False)
        with self.assertRaises(Denied):self.r.connect(self.id,"42","join")
    def test_join_two_way_pcm(self):
        key=self.joining()
        self.exchange(key,[MIC])
        self.assertEqual(self.r.worker_exchange(self.id,self.worker,[FRAME]),{"joined":True,"generation":1,"frames":[MIC]})
        self.assertEqual(self.exchange(key),{"frames":[FRAME],"mode":"join"})
    def test_only_one_manager_per_call(self):
        self.listen()
        with self.assertRaises(Denied):self.r.connect(self.id,"43","listen")
    def test_credential_bound_to_manager_and_call(self):
        key=self.listen()
        with self.assertRaises(Denied):self.r.manager_exchange(self.id,"43",key)
        with self.assertRaises(Denied):self.exchange("bad")
        new=self.r.open_call()
        self.r.consent(new["call_id"],new["worker_lease"],"listen",True,"listen-v1")
        with self.assertRaises(Denied):self.r.manager_exchange(new["call_id"],"42",key)
    def test_revoke_flushes_pending_frames_and_mic(self):
        key=self.joining()
        self.exchange(key,[MIC])
        self.r.worker_exchange(self.id,self.worker,[FRAME])
        self.exchange(key,[MIC])
        self.r.consent(self.id,self.worker,"join",False,"join-v1")
        self.assertEqual(self.r.worker_exchange(self.id,self.worker,[FRAME]),{"joined":False,"generation":0,"frames":[]})
        with self.assertRaises(Denied):self.exchange(key)
    def test_listen_revoke_removes_call(self):
        key=self.listen()
        self.r.consent(self.id,self.worker,"listen",False,"listen-v1")
        self.assertEqual(self.r.available(),[])
        with self.assertRaises(Denied):self.exchange(key)
    def test_disconnect_requires_fresh_announce_for_join(self):
        key=self.joining()
        self.r.disconnect(self.id,"42",key)
        with self.assertRaises(Denied):self.r.connect(self.id,"42","join")
        with self.assertRaises(Denied):self.exchange(key)
    def test_lease_expires_and_flushes(self):
        key=self.joining()
        self.exchange(key,[MIC])
        for second in range(1,5):
            self.clock=second
            self.r.worker_exchange(self.id,self.worker,[FRAME])
        self.clock=5
        self.assertEqual(self.r.worker_exchange(self.id,self.worker,[FRAME]),{"joined":False,"generation":0,"frames":[]})
        with self.assertRaises(Denied):self.exchange(key)
    def test_worker_expiry_closes_even_if_manager_is_present(self):
        key=self.listen()
        self.clock=2
        with self.assertRaises(Denied):self.exchange(key)

    def test_call_expiration(self):
        key=self.listen()
        self.clock=180
        with self.assertRaises(Denied):self.exchange(key)
    def test_end_immediately_invalidates_credentials(self):
        key=self.listen()
        self.r.end(self.id,self.worker)
        with self.assertRaises(Denied):self.exchange(key)
    def test_bounded_and_fresh_frames(self):
        key=self.listen()
        self.r.worker_exchange(self.id,self.worker,[FRAME]*12)
        self.r.worker_exchange(self.id,self.worker,[MIC])
        self.assertEqual(self.exchange(key)["frames"],[FRAME]*11+[MIC])
        self.r.worker_exchange(self.id,self.worker,[FRAME])
        self.clock=.25
        self.assertEqual(self.exchange(key)["frames"],[])
    def test_invalid_frames_not_accepted(self):
        key=self.joining()
        for frames in ([], [FRAME]*13, ["a"*428], ["!"], [None], 123):
            with self.subTest(frames=frames):
                with self.assertRaises(Denied):self.exchange(key,frames)
    def test_role_isolation(self):
        for action in ("open","consent","end"):
            with self.assertRaises(Denied):dispatch(self.r,"manager",action,{})
        for action in ("available","connect","disconnect"):
            with self.assertRaises(Denied):dispatch(self.r,"worker",action,{})
    def test_separate_tokens_mandatory(self):
        with self.assertRaises(Denied):server_factory(self.r,"same"*8,"same"*8)
        with self.assertRaises(Denied):server_factory(self.r,"x","y")
    def test_gateway_style_exchange(self):
        self.allow()
        key=dispatch(self.r,"manager","connect",{"call_id":self.id,"manager":"42","mode":"listen"})["result"]["manager_key"]
        dispatch(self.r,"worker","exchange",{"call_id":self.id,"lease":self.worker,"incoming":[FRAME]})
        result=dispatch(self.r,"manager","exchange",{"call_id":self.id,"manager":"42","key":key})
        self.assertEqual(result["result"]["frames"],[FRAME])

class SocketTests(unittest.TestCase):
    def setUp(self):
        self.r=Relay(enabled=True)
        _,self.handler=server_factory(self.r,"worker-token-"*4,"manager-token-"*4)

    def http(self,token,action,params):
        payload=json.dumps({"action":action,"params":params}).encode()
        c,s=socket.socketpair()
        try:
            thread=threading.Thread(target=lambda:self.handler(s,"",None),daemon=True)
            thread.start()
            c.sendall(b"POST /exchange HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\n"+
                      ("Authorization: Bearer "+token+"\r\nContent-Length: "+str(len(payload))+"\r\n\r\n").encode()+payload)
            c.settimeout(2)
            chunks=[]
            while True:
                chunk=c.recv(8192)
                if not chunk:break
                chunks.append(chunk)
                if b"\r\n\r\n" in b"".join(chunks):
                    headers,body=b"".join(chunks).split(b"\r\n\r\n",1)
                    length=int(next(l.split(b":",1)[1] for l in headers.split(b"\r\n") if l.lower().startswith(b"content-length:")))
                    if len(body)>=length:break
            thread.join(2)
            status=int(headers.split()[1])
            return status,json.loads(body)
        finally:c.close();s.close()

    def test_http_duplex(self):
        worker="worker-token-"*4; manager="manager-token-"*4
        status,result=self.http(worker,"open",{"assistant":"davoodi"})
        self.assertEqual(status,200)
        cid,lease=result["result"]["call_id"],result["result"]["worker_lease"]
        self.assertEqual(self.http(manager,"consent",{})[0],403)
        self.assertEqual(self.http(worker,"consent",{"call_id":cid,"lease":lease,"mode":"listen","granted":True,"disclosure":"listen-v1"})[0],200)
        self.assertEqual(self.http(worker,"consent",{"call_id":cid,"lease":lease,"mode":"join","granted":True,"disclosure":"join-v1","announcement":True})[0],200)
        status,result=self.http(manager,"connect",{"call_id":cid,"manager":"42","mode":"join"})
        self.assertEqual(status,200)
        key=result["result"]["manager_key"]
        self.assertEqual(self.http(manager,"exchange",{"call_id":cid,"manager":"42","key":key,"mic":[MIC]})[0],200)
        status,result=self.http(worker,"exchange",{"call_id":cid,"lease":lease,"incoming":[FRAME]})
        self.assertEqual(result["result"]["frames"],[MIC])
        status,result=self.http(manager,"exchange",{"call_id":cid,"manager":"42","key":key})
        self.assertEqual(result["result"]["frames"],[FRAME])
        self.assertEqual(self.http(worker,"end",{"call_id":cid,"lease":lease})[0],200)
        self.assertEqual(self.http(manager,"exchange",{"call_id":cid,"manager":"42","key":key})[0],403)

if __name__ == "__main__":unittest.main()
