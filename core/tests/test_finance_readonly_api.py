import hashlib,os
from datetime import timedelta, datetime
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import Branch,FinancialTransaction
from core.finance_readonly_api import totals_snapshot

TOKEN='1'*64
class FinanceReadonlyTests(TestCase):
    def setUp(self):
        self.url=reverse('finance_totals_readonly')
        self.branch=Branch.objects.create(name='Synthetic branch')
        from core.crm_income_archive import CRM_INCOME_CUTOVER
        self.now=CRM_INCOME_CUTOVER-timedelta(days=10,hours=12)
    def add(self,amount,status='pending',source='manual',branch=True,delta=timedelta(),**kw):
        return FinancialTransaction.objects.create(branch=self.branch if branch else None,occurred_at=self.now+delta,amount=Decimal(amount),review_status=status,source=source,**kw)
    @patch.dict(os.environ,{'FINANCE_TOTALS_READ_TOKEN_SHA256':hashlib.sha256(TOKEN.encode()).hexdigest()},clear=False)
    def test_scoped_auth_and_aggregate(self):
        self.add('3000000');self.add('1000000',branch=False,raw_data={'payment_kind':'call_center_deposit'});self.add('2000000',status='approved');self.add('9000000',status='approved',source='crm');self.add('300',status='rejected');self.add('4000',entry_type='exp');self.add('6000',delta=timedelta(days=1));self.add('7000',delta=timedelta(days=-2));self.add('8000',branch=False)
        self.assertEqual(self.client.get(self.url).status_code,401)
        self.assertEqual(self.client.get(self.url,HTTP_AUTHORIZATION='Bearer '+'2'*64).status_code,401)
        self.assertEqual(self.client.post(self.url,HTTP_AUTHORIZATION='Bearer '+TOKEN).status_code,405)
        self.assertEqual(self.client.get(self.url,{'q':'patient'},HTTP_AUTHORIZATION='Bearer '+TOKEN).status_code,400)
        with patch('core.finance_readonly_api.timezone.now',return_value=self.now):
            r=self.client.get(self.url,HTTP_AUTHORIZATION='Bearer '+TOKEN)
        self.assertEqual(r.status_code,200);self.assertIn('no-store',r['Cache-Control']);data=r.json()
        total=data['total'];self.assertEqual(Decimal(total['pending_all_rial']),4015000);self.assertEqual(Decimal(total['pending_today_rial']),4008000);self.assertEqual(Decimal(total['approved_today_manual_rial']),2000000);self.assertEqual(Decimal(total['approved_today_other_sources_rial']),9000000)
        self.assertEqual({row['center'] for row in data['centers']},{'Synthetic branch','کال‌سنتر','بدون انتساب'})
        self.assertNotContains(r,'patient_ref'); self.assertNotContains(r,'phone'); self.assertNotContains(r,'person_name')
    @patch.dict(os.environ,{'FINANCE_TOTALS_READ_TOKEN_SHA256':''},clear=False)
    def test_default_off_and_no_reuse_of_general_staff_token(self):
        self.assertEqual(self.client.get(self.url,HTTP_AUTHORIZATION='Bearer '+TOKEN).status_code,401)
        self.assertEqual(Decimal(totals_snapshot()['total']['pending_all_rial']),0)
