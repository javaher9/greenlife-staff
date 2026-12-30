"""Synthetic route regressions for narrow localized phone and staff follow-up UI."""
from datetime import datetime,time,timedelta,timezone as utc
from uuid import uuid4
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import Branch,Country,EmployeeProfile,CustomerPortalMember,CustomerServiceRequest,CustomerRequestEvent,VisitAppointment
from core.phone_rating_models import PhoneCallRating
from core.phone_call_metric_models import PhoneCallMetric
from core.staff_dates import format_staff_date

STAMP=datetime(2026,12,21,20,45,tzinfo=utc.utc)

class Phase3CalendarRouteTests(TestCase):
    def setUp(self):
        ir=Country.objects.get(code='IR');tr=Country.objects.get(code='TR')
        self.iran=Branch.objects.create(name='Synthetic phase3 Iran',country=ir)
        self.turkey=Branch.objects.create(name='Synthetic phase3 Turkey',country=tr)
        self.unknown=Branch.objects.create(name='Synthetic phase3 unknown country',country=None)
        self.admin=self.user('phase3-admin','admin',self.iran)
        self.operator=self.user('phase3-operator','call_center',self.iran)
    def user(self,name,role,branch):
        u=User.objects.create_user(name,password='synthetic')
        EmployeeProfile.objects.update_or_create(user=u,defaults={'role':role,'branch':branch,'country':branch.country,'is_active':True})
        return u
    def test_phone_tehran_local_filter_matches_legacy_iso_and_keeps_scope(self):
        tz=timezone.get_default_timezone();day=timezone.localdate(timezone=tz)-timedelta(days=1)
        for offset in (-1,0,1):
            at=datetime.combine(day+timedelta(days=offset),time(12),tzinfo=tz)
            rating=PhoneCallRating.objects.create(call_id=uuid4(),operator=self.operator.profile,score=4)
            PhoneCallRating.objects.filter(pk=rating.pk).update(rated_at=at)
            PhoneCallMetric.objects.create(call_id=uuid4(),direction='inbound',outcome='answered',occurred_at=at,duration_seconds=55)
        # A Turkish viewer still sees the Tehran report calendar, not a changed
        # aggregation timezone inferred from the viewer's country.
        manager=self.user('phase3-phone-manager-tr','internal_manager',self.turkey)
        self.client.force_login(manager);url=reverse('phone_center_control')
        iso=self.client.get(url,{'start':day.isoformat(),'end':day.isoformat(),'operator':str(self.operator.profile.pk)})
        loc=self.client.get(url,{'start_local':format_staff_date(day,'IR'),'end_local':format_staff_date(day,'IR'),'operator':str(self.operator.profile.pk),'start':(day-timedelta(days=1)).isoformat()})
        self.assertEqual(iso.status_code,200);self.assertEqual(loc.status_code,200)
        self.assertEqual(iso.context['ratings'],loc.context['ratings']);self.assertEqual(iso.context['metrics'],loc.context['metrics'])
        self.assertEqual(loc.context['ratings']['count'],1);self.assertEqual(loc.context['metrics']['count'],1)
        self.assertContains(loc,'name="start_local"');self.assertContains(loc,format_staff_date(day,'IR'));self.assertContains(loc,day.isoformat())
        self.assertNotContains(loc,'id="rating-start" type="date"');self.assertNotContains(loc,'id="rating-end" type="date"')
        self.assertIn('no-store',loc['Cache-Control'])
        self.client.force_login(self.operator);self.assertEqual(self.client.get(url,{'start_local':format_staff_date(day,'IR'),'end_local':format_staff_date(day,'IR')}).status_code,403)
        self.assertEqual(PhoneCallRating.objects.count(),3);self.assertEqual(PhoneCallMetric.objects.count(),3)
    def test_invalid_phone_local_filter_never_shows_default_report(self):
        day=timezone.localdate()-timedelta(days=1);self.client.force_login(self.admin)
        rating=PhoneCallRating.objects.create(call_id=uuid4(),operator=self.operator.profile,score=5)
        PhoneCallRating.objects.filter(pk=rating.pk).update(rated_at=timezone.make_aware(datetime.combine(day,time(10))))
        url=reverse('phone_center_control')
        for values in ({'start_local':'1405/12/31','end_local':format_staff_date(day,'IR')},
                       {'start_local':format_staff_date(day,'IR'),'end_local':''},
                       {'start_local':format_staff_date(day,'IR'),'end_local':format_staff_date(day-timedelta(days=1),'IR')},
                       {'start_local':format_staff_date(day,'IR'),'end_local':format_staff_date(day+timedelta(days=5),'IR')}):
            with self.subTest(values=values):
                res=self.client.get(url,{**values,'start':day.isoformat(),'end':day.isoformat()})
                self.assertEqual(res.status_code,200);self.assertTrue(res.context['rating_local_error']);self.assertEqual(res.context['ratings']['count'],0);self.assertEqual(res.context['metrics'],{})
                self.assertNotContains(res,'id="volume-heading"');self.assertNotContains(res,'تعداد امتیازها')
        legacy=self.client.get(url,{'start':'bad'})
        self.assertTrue(legacy.context['ratings']['error']);self.assertFalse(legacy.context['rating_local_error']);self.assertEqual(legacy.context['ratings']['count'],1)
    def request_row(self,branch,index):
        member=CustomerPortalMember.objects.create(phone=f'0912999830{index}',full_name='Synthetic phase3 '+branch.name,referral_code='SYNTHPHASE3'+str(index))
        row=CustomerServiceRequest.objects.create(member=member,kind='visit',branch=branch,preferred_date=STAMP.date())
        CustomerServiceRequest.objects.filter(pk=row.pk).update(created_at=STAMP,next_followup_at=STAMP)
        row.refresh_from_db();return row
    def test_staff_me_desk_row_country_and_iran_only_local_datetime(self):
        ir=self.request_row(self.iran,1);tr=self.request_row(self.turkey,2);unknown=self.request_row(self.unknown,3)
        self.client.force_login(self.operator)
        for row,code in [(ir,'IR'),(tr,'TR'),(unknown,None)]:
            with self.subTest(country=code):
                url=reverse('me_desk_detail',args=[row.pk]);page=self.client.get(url)
                self.assertEqual(page.status_code,200);self.assertContains(page,format_staff_date(STAMP,code,with_time=True));self.assertContains(page,format_staff_date(STAMP.date(),code))
                if code=='IR':self.assertContains(page,'name="next_contact_local_date"');self.assertNotContains(page,'type="datetime-local"')
                else:self.assertContains(page,'name="next_contact" type="datetime-local"');self.assertNotContains(page,'name="next_contact_local_date"')
                self.assertIn('no-store',page['Cache-Control'])
        listing=self.client.get(reverse('me_desk'),{'view':'all'});self.assertContains(listing,format_staff_date(STAMP,'IR',with_time=True));self.assertContains(listing,format_staff_date(STAMP,'TR',with_time=True));self.assertContains(listing,'تقویم نامشخص')
        manager=self.user('phase3-desk-manager','manager',self.iran);self.client.force_login(manager);self.assertEqual(self.client.get(reverse('me_desk_detail',args=[tr.pk])).status_code,404)
        ir.refresh_from_db();self.assertEqual(ir.created_at,STAMP);self.assertEqual(ir.next_followup_at,STAMP)
    def test_iran_local_followup_roundtrips_exact_legacy_tehran_wall_time(self):
        ir=self.request_row(self.iran,4);tr=self.request_row(self.turkey,5);unknown=self.request_row(self.unknown,6)
        self.client.force_login(self.operator);future=timezone.localdate()+timedelta(days=2);wall=datetime.combine(future,time(10,25));expected=timezone.make_aware(wall)
        values={'outcome':'callback','note':'Synthetic date test','next_contact_local_date':format_staff_date(future,'IR'),'next_contact_local_time':'10:25'}
        url=reverse('me_desk_followup',args=[ir.pk])
        for invalid in ({**values,'next_contact_local_date':'1405/12/31'},{**values,'next_contact_local_time':''},{**values,'next_contact':wall.isoformat()},{**values,'next_contact_local_date':format_staff_date(timezone.localdate()-timedelta(days=1),'IR')}):
            self.client.post(url,invalid);ir.refresh_from_db();self.assertEqual(ir.status,'pending');self.assertFalse(CustomerRequestEvent.objects.filter(request=ir).exists())
        for row in (tr,unknown):
            self.client.post(reverse('me_desk_followup',args=[row.pk]),values);row.refresh_from_db();self.assertEqual(row.status,'pending');self.assertFalse(CustomerRequestEvent.objects.filter(request=row).exists())
        # Valid local input preserves exact datetime semantics and stays in the same request.
        response=self.client.post(url,values);self.assertEqual(response.status_code,302);ir.refresh_from_db();self.assertEqual(ir.next_followup_at,expected);self.assertEqual(ir.assigned_to,self.operator.profile)
        self.assertEqual(CustomerRequestEvent.objects.get(request=ir).next_followup_at,expected)
        legacy=self.client.post(url,{'outcome':'callback','note':'Synthetic legacy protocol','next_contact':wall.isoformat()});self.assertEqual(legacy.status_code,302);ir.refresh_from_db();self.assertEqual(ir.next_followup_at,expected);self.assertEqual(CustomerRequestEvent.objects.filter(request=ir).count(),2)
        # Legacy TR/unknown ISO remains accepted exactly as before; no country guess on local input.
        legacy_tr=self.client.post(reverse('me_desk_followup',args=[tr.pk]),{'outcome':'callback','note':'Synthetic legacy TR','next_contact':wall.isoformat()});self.assertEqual(legacy_tr.status_code,302);tr.refresh_from_db();self.assertEqual(tr.next_followup_at,expected)
        self.assertEqual(VisitAppointment.objects.count(),0)
        unknown.refresh_from_db();self.assertEqual(unknown.status,'pending');self.assertEqual(unknown.next_followup_at,STAMP)
