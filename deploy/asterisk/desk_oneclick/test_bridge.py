import json,hashlib,hmac,uuid,tempfile,pathlib,unittest
from bridge import validate,reserve,command
KEY=b'x'*32
PHONE='09000000001'
class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.p=dict(phone=PHONE,request_id=str(uuid.uuid4()),expires=1015,mode='test')
    def req(self,p=None):
        p=p or self.p
        return {'payload':p,'auth':hmac.new(KEY,json.dumps(p,sort_keys=True,separators=(',',':')).encode('ascii'),hashlib.sha256).hexdigest()}
    def test_valid(self):self.assertEqual(validate(self.req(),KEY,'test',{PHONE},1000),self.p)
    def test_scope(self):
        for p in ({**self.p,'phone':'09000000002'},{**self.p,'phone':'00901234567'},{**self.p,'mode':'live'},{**self.p,'expires':1016},{**self.p,'expires':1000},{**self.p,'phone':'09;System(x)'}):
            with self.assertRaises(ValueError):validate(self.req(p),KEY,'test',{PHONE},1000)
    def test_auth(self):
        with self.assertRaises(ValueError):validate({**self.req(),'auth':'0'*64},KEY,'test',{PHONE},1000)
    def test_single_exact_path(self):
        self.assertEqual(command(PHONE),'channel originate PJSIP/62149 extension 09000000001@banafshe-test-only')
        for bad in ('911','009021234567','09;System(x)','62149'):
            with self.assertRaises(ValueError):command(bad)
    def test_no_replay_even_later(self):
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/'db';reserve(path,self.p,1000)
            for t in (1001,1100):
                with self.assertRaises(ValueError):reserve(path,self.p,t)
if __name__=='__main__':unittest.main()
