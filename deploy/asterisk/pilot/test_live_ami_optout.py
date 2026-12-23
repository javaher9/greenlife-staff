import unittest
from live_ami_optout import AmiPermissionGuard

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.t=0.0
        self.g=AmiPermissionGuard("42.1",now=lambda:self.t)
    def beat(self):
        self.g.heartbeat(authenticated=True,same_channel=True)
    def event(self,uniqueid="42.1",event="DTMFBegin",direction="Received",digit="2"):
        self.g.event(dict(Uniqueid=uniqueid,Event=event,Direction=direction,Digit=digit))
    def test_unknown_control_not_permission(self):
        self.assertFalse(self.g.current())
    def test_only_same_received_channel_revokes(self):
        self.beat()
        self.event(uniqueid="43.1");self.event(direction="Sent");self.event(digit="1")
        self.assertTrue(self.g.current())
        self.event()
        self.assertFalse(self.g.current())
        self.beat()
        self.assertFalse(self.g.current())
    def test_hangup_irrevocable(self):
        self.beat();self.event(event="Hangup")
        self.assertFalse(self.g.current())
    def test_dtmf_end_also_stops(self):
        self.beat();self.event(event="DTMFEnd")
        self.assertFalse(self.g.current())
    def test_stale_heartbeat_irrevocable(self):
        self.beat();self.t=1
        self.assertFalse(self.g.current())
        self.beat();self.assertFalse(self.g.current())
    def test_late_heartbeat_cannot_hide_gap(self):
        self.beat();self.t=1.1;self.beat()
        self.assertFalse(self.g.current())
    def test_invalid_heartbeat_disconnect(self):
        self.beat();self.g.heartbeat(authenticated=True,same_channel=False)
        self.assertFalse(self.g.current())
    def test_transport_disconnect(self):
        self.beat();self.g.disconnect()
        self.assertFalse(self.g.current())

if __name__=="__main__":unittest.main()
