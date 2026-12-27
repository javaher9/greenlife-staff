"""No calls: fake AMI only; test real Staff request and lead authorization."""
import json
from contextlib import contextmanager
from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import TestCase, Client
from django.urls import reverse
from core.models import AuditLog, Branch, EmployeeProfile, LeadCallProfile, ReferralLead, ReferralProfile
from core.phone_oneclick import AUDIT, CONTEXT, DID
from core.phone_supervision import _PBXUnavailable


class BanafshePilotTests(TestCase):
    def setUp(self):
        b=Branch.objects.create(name="پایلوت آزمایشی")
        self.user=User.objects.create_user("pilot-tavana",last_name="توانا")
        self.other=User.objects.create_user("pilot-other")
        for u in (self.user,self.other):
            EmployeeProfile.objects.filter(user=u).update(role="call_center",branch=b,is_active=True)
        self.user.refresh_from_db();self.other.refresh_from_db()
        ref=ReferralProfile.objects.create(user=self.other,referral_code="ONECLICK-TEST",created_by=self.other)
        self.lead=ReferralLead.objects.create(referrer=ref,full_name="آزمون ساختگی",phone="09000000001",assigned_to=self.user.profile)
        self.unassigned=ReferralLead.objects.create(referrer=ref,full_name="دیگر",phone="09000000002",assigned_to=self.other.profile)
        self.url=reverse("call_center_oneclick_pilot",args=[self.lead.pk])
        self.client.force_login(self.user)
        self.raw={"enabled":True,"mode":"test","line":DID,"operator_id":self.user.pk,
                  "operator_username":self.user.username,"extension":"321","host":"pbx.test",
                  "port":5039,"username":"synthetic","secret":"synthetic","test_phone_numbers":["09000000001","09000000002"]}
        self.env=patch.dict("os.environ",{"GREENLIFE_ONECLICK_BANAFSHE_AMI":json.dumps(self.raw)})
        self.env.start();self.addCleanup(self.env.stop)
        self.ami=Mock()
        @contextmanager
        def fake(config):
            self.assertEqual(config.extension,"321")
            yield self.ami
        self.transport=patch("core.phone_oneclick._open_ami",side_effect=fake)
        self.fake=self.transport.start();self.addCleanup(self.transport.stop)

    def send(self,url=None,phone="09000000001",key=None,client=None):
        return (client or self.client).post(url or self.url,
                data=json.dumps({"phone":phone,"request_id":str(key or uuid4())}),content_type="application/json")

    def test_plaque_same_button_payload_and_one_click_only_enters_fixed_context(self):
        p=self.client.get(reverse("call_center_call_plaque",args=[self.lead.pk])).json()
        self.assertEqual(p["oneclick"],{"phone":"09000000001","line":DID,"url":self.url})
        self.ami.command.assert_not_called()
        result=self.send()
        self.assertEqual(result.status_code,202)
        self.assertEqual(result.json()["status"],"queued")
        self.ami.command.assert_called_once_with("Originate",Channel="PJSIP/321",
            Context=CONTEXT,Exten="09000000001",Priority="1",CallerID="GreenLife <02140332149>",
            Timeout="18000",Async="true",Account=CONTEXT)
        self.lead.refresh_from_db();self.assertEqual(self.lead.status,"new")
        audit=AuditLog.objects.get(actor=self.user,action=AUDIT)
        self.assertEqual(audit.metadata["phase"],"accepted")
        self.assertNotIn("09000000001",json.dumps(audit.metadata))

    def test_duplicate_and_recent_requests_never_originate_twice(self):
        k=uuid4();self.assertEqual(self.send(key=k).status_code,202)
        self.assertEqual(self.send(key=k).status_code,409)
        self.assertEqual(self.send().status_code,409)
        self.assertEqual(self.ami.command.call_count,1)

    def test_other_user_unassigned_lead_and_alternate_fail_closed(self):
        self.client.force_login(self.other)
        self.assertEqual(self.send().status_code,403)
        self.client.force_login(self.user)
        self.assertEqual(self.send(reverse("call_center_oneclick_pilot",args=[self.unassigned.pk]),phone="09000000002").status_code,403)
        self.assertEqual(self.send(phone="09000000002").status_code,403)
        self.ami.command.assert_not_called()

    def test_do_not_contact_and_unlisted_number_block(self):
        LeadCallProfile.objects.create(lead=self.lead,do_not_contact=True)
        self.assertIsNone(self.client.get(reverse("call_center_call_plaque",args=[self.lead.pk])).json()["oneclick"])
        self.assertEqual(self.send().status_code,403)
        LeadCallProfile.objects.filter(lead=self.lead).update(do_not_contact=False)
        self.lead.phone="09000000003";self.lead.save(update_fields=["phone"])
        self.assertEqual(self.send(phone="09000000003").status_code,403)
        self.ami.command.assert_not_called()

    def test_no_enable_by_default_and_wrong_line(self):
        for raw in ("",json.dumps({**self.raw,"line":"40332175"}),json.dumps({**self.raw,"mode":"live"})):
            with patch.dict("os.environ",{"GREENLIFE_ONECLICK_BANAFSHE_AMI":raw}):
                self.assertIsNone(self.client.get(reverse("call_center_call_plaque",args=[self.lead.pk])).json()["oneclick"])
                self.assertEqual(self.send().status_code,403)
        self.ami.command.assert_not_called()

    def test_uncertain_never_automatically_retries_or_marks_contact(self):
        self.ami.command.side_effect=_PBXUnavailable
        k=uuid4();self.assertEqual(self.send(key=k).status_code,503)
        self.assertEqual(self.send(key=k).status_code,409)
        self.ami.command.assert_called_once()
        self.assertEqual(AuditLog.objects.get(actor=self.user,action=AUDIT).metadata["phase"],"uncertain")

    def test_impersonation_and_csrf_denied(self):
        s=self.client.session;s["impersonator_user_id"]=self.other.pk;s.save()
        self.assertEqual(self.send().status_code,403)
        c=Client(enforce_csrf_checks=True);c.force_login(self.user)
        self.assertRedirects(self.send(client=c),self.url,fetch_redirect_response=False)
        self.ami.command.assert_not_called()

class DeskSocketIntegrationTests(TestCase):
    send=BanafshePilotTests.send
    def setUp(self):
        BanafshePilotTests.setUp(self)
        self.desk={"enabled":True,"mode":"test","line":DID,"operator_id":self.user.pk,
                  "operator_username":self.user.username,"token":"a"*64,"test_phone_numbers":["09000000001","09000000002"]}
    def test_desk_prefers_fixed_socket_and_no_ami_fallback(self):
        with patch.dict("os.environ",{"GREENLIFE_ONECLICK_BANAFSHE_SOCKET":json.dumps(self.desk)}), patch("core.phone_oneclick._desk_start") as bridge:
            self.assertEqual(self.send().status_code,202)
            bridge.assert_called_once()
            self.ami.command.assert_not_called()
    def test_invalid_desk_does_not_fallback(self):
        with patch.dict("os.environ",{"GREENLIFE_ONECLICK_BANAFSHE_SOCKET":json.dumps({**self.desk,"token":"bad"})}):
            self.assertEqual(self.send().status_code,403)
            self.ami.command.assert_not_called()
    def test_live_only_assigned_not_optout(self):
        from core.models import LeadCallProfile
        live={**self.desk,"mode":"live","test_phone_numbers":[]}
        with patch.dict("os.environ",{"GREENLIFE_ONECLICK_BANAFSHE_SOCKET":json.dumps(live)}),patch("core.phone_oneclick._desk_start") as bridge:
            self.lead.phone="09000000003";self.lead.save(update_fields=["phone"])
            LeadCallProfile.objects.create(lead=self.lead,do_not_contact=True)
            self.assertEqual(self.send(phone=self.lead.phone).status_code,403)
            LeadCallProfile.objects.filter(lead=self.lead).update(do_not_contact=False)
            self.assertEqual(self.send(phone=self.lead.phone).status_code,202)
            bridge.assert_called_once()
            self.assertEqual(self.send(reverse("call_center_oneclick_pilot",args=[self.unassigned.pk]),phone=self.unassigned.phone).status_code,403)
