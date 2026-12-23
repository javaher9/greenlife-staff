"""Bound opt-out guard for a trusted, separately authenticated AMI event stream.

It neither opens AMI nor watches arbitrary channels. A one-shot controller
must supply the exact Uniqueid of the authorized isolated call and call
heartbeat() only when a fresh response from the authenticated control channel
confirms that channel is alive. Consent itself is collected separately.
"""
import re
import threading
import time


class AmiPermissionGuard:
    def __init__(self, uniqueid, now=time.monotonic, max_age=1.0):
        if (not isinstance(uniqueid,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}",uniqueid)
                or not 0<max_age<=1.0):
            raise ValueError("invalid call control identity")
        self.uniqueid=uniqueid
        self.now=now
        self.max_age=max_age
        self._revoked=False
        self._heartbeat=None
        self._lock=threading.Lock()

    def heartbeat(self, *, authenticated, same_channel):
        """A transport loop must validate both facts independently, not guess."""
        with self._lock:
            if authenticated is not True or same_channel is not True:
                self._revoked=True
            elif not self._revoked:
                now=self.now()
                if self._heartbeat is not None and not 0<=now-self._heartbeat<self.max_age:
                    self._revoked=True
                else:
                    self._heartbeat=now

    def event(self,event):
        if not isinstance(event,dict) or event.get("Uniqueid")!=self.uniqueid:
            return
        with self._lock:
            kind=event.get("Event")
            if kind in {"Hangup","SoftHangupRequest"}:
                self._revoked=True
            elif kind in {"DTMFBegin","DTMFEnd"} and event.get("Direction")=="Received" and event.get("Digit")=="2":
                self._revoked=True

    def disconnect(self):
        with self._lock:
            self._revoked=True

    def current(self):
        with self._lock:
            if self._heartbeat is None:
                return False
            age=self.now()-self._heartbeat
            if age<0 or age>=self.max_age:
                self._revoked=True
            return not self._revoked
