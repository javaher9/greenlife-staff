from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.farsicom_reconcile import apply, hold, plan
from core.models import Branch, FinancialTransaction, PatientProfile, ReferralLead


class ArchiveReconciliationTests(TestCase):
    def setUp(self):
        self.actor = User.objects.create_superuser('archive-manager', password='tests')
        self.branch = Branch.objects.create(name='archive-test')
        self.data = {'code':'ARCH01','name':'نام آزمایشی','phone':'09120000113','case':'P-55',
                     'branch':self.branch.name,'origin':'همراه مراجعین','flower':'',
                     'patient_id':None,'lead_id':None,'receipts':[]}
        self.tx=FinancialTransaction.objects.create(branch=self.branch,source='manual',entry_type='inc',
                patient_ref=self.data['name'],person_name=self.data['name'],occurred_at=timezone.now(),
                amount=190,review_status='approved',payment_method='unit')
        self.data['receipts']=[[self.tx.pk,timezone.localdate().isoformat(),'19','unit',self.data['name']]]

    def apply(self):
        return apply(self.data,plan(self.data)[-1],self.actor)

    @patch('core.sms_event_hooks.schedule_sms_event')
    def test_replay_keeps_one_receipt_customer_lead_without_notifications(self, sms):
        p,l,changed=self.apply()
        self.assertEqual(changed,[self.tx.pk])
        p2,l2,changed=self.apply()
        self.assertEqual((p.pk,l.pk,[]),(p2.pk,l2.pk,changed))
        self.assertEqual(p.farsicom_source,self.data['origin'])
        self.assertEqual(l.status,'won')
        self.assertEqual(l.farsicom_patient,p)
        self.tx.refresh_from_db()
        self.assertEqual(self.tx.patient_ref,self.data['code'])
        self.assertEqual(self.tx.amount,190)
        sms.assert_not_called()

    def test_receipt_conflict_and_stale_preview_are_atomic(self):
        version=plan(self.data)[-1]
        self.tx.patient_ref='other-code'
        self.tx.save(update_fields=['patient_ref'])
        with self.assertRaises(ValueError):
            apply(self.data,version,self.actor)
        self.assertFalse(PatientProfile.objects.exists())
        self.assertFalse(ReferralLead.objects.exists())

    def test_ambiguous_duplicate_phone_does_not_create_profile(self):
        for phone in (self.data['phone'], '+98'+self.data['phone'][1:]):
            PatientProfile.objects.create(full_name='archive alias',phone=phone)
        with self.assertRaises(ValueError):
            self.apply()

    def test_normal_admin_preview_and_apply(self):
        self.client.force_login(self.actor)
        url=reverse('admin:core_farsicom_reconcile')
        payload={k:v for k,v in self.data.items() if v is not None}
        payload['receipts']=' | '.join(map(str,self.data['receipts'][0]))
        response=self.client.post(url,payload)
        self.assertContains(response,'ثبت تطبیق بررسی‌شده')
        self.assertFalse(PatientProfile.objects.exists())
        result=self.client.post(url,{'token':response.context['token']})
        self.assertContains(result,'ثبت و تطبیق انجام شد')
        self.assertEqual(PatientProfile.objects.count(),1)

    def test_disputed_source_replay_has_no_operational_effect(self):
        self.data['hold_reason'] = 'shared business number'
        item = hold(self.data,self.actor)
        self.assertEqual(item.pk,hold(self.data,self.actor).pk)
        self.assertFalse(PatientProfile.objects.exists())
        self.assertFalse(ReferralLead.objects.exists())
        self.tx.refresh_from_db()
        self.assertEqual(self.tx.patient_ref,self.data['name'])
