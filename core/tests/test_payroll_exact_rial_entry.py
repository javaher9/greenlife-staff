from decimal import Decimal
from types import SimpleNamespace
from django.test import SimpleTestCase, TestCase, override_settings
from core.payroll_review_forms import GlobalForm, EmployeeForm, RIAL_ENTRY_MODE

class PayrollExactRialEntryTests(SimpleTestCase):
    start='1405/10/01'
    def data(self,**kwargs):
        return {'effective_month':self.start,'currency_entry_mode':RIAL_ENTRY_MODE,**kwargs}
    def items(self):
        return [SimpleNamespace(pk=i,name=f'synthetic-material-{i}',is_active=True,branch_id=None) for i in range(1,9)]
    def test_existing_toman_initial_exact_rial_no_rounding(self):
        f=GlobalForm(exact_rial=True,catalog_items=self.items(),initial={'employee_base':'12345678.9','injection':'123.0','cc_sales':'0.91','insurance':'','catalog_rates':{'1':{'name':'synthetic-material-1','branch_id':None,'rx':'123.4','other':'0'}}})
        self.assertEqual(f['employee_base'].value(),'123456789')
        self.assertEqual(f['injection'].value(),'1230')
        self.assertEqual(f['cc_sales'].value(),'0.91')
        self.assertEqual(f['catalog_1_rx'].value(),'1234')
        self.assertEqual(f['catalog_1_other'].value(),'0')
        self.assertEqual(f['insurance'].value(),'')
        self.assertTrue(all(x.widget.attrs.get('data-money-exempt')=='1' for n,x in f.fields.items() if n!='currency_entry_mode'))
    def test_all_35_input_values_serial_as_exact_toman_and_percent(self):
        names=['doctor_three','doctor_full','cc_base','consultant_base','operator_base','employee_base','large_package','monthly_bonus','target_consultant_zero','target_consultant_red','target_consultant_blue','target_consultant_endblue','target_cc_zero','target_cc_red','target_cc_blue','target_cc_endblue']
        values={name:str(123456789+i) for i,name in enumerate(names)}
        values.update(cc_sales='0.91',consultant_refund='1.123',large_percent='0.42')
        for i in range(1,9):values.update({f'catalog_{i}_rx':str(11111111+i),f'catalog_{i}_other':str(22222222+i)})
        self.assertEqual(len(values),35)
        f=GlobalForm(self.data(**values),exact_rial=True,catalog_items=self.items())
        self.assertTrue(f.is_valid(),f.errors)
        saved=f.serial();self.assertNotIn('currency_entry_mode',saved)
        for name in names:self.assertEqual(Decimal(saved[name])*10,Decimal(values[name]))
        for name in ('cc_sales','consultant_refund','large_percent'):self.assertEqual(Decimal(saved[name]),Decimal(values[name]))
        for i in range(1,9):
            for k in ('rx','other'):self.assertEqual(Decimal(saved['catalog_rates'][str(i)][k])*10,Decimal(values[f'catalog_{i}_{k}']))
        self.assertEqual(saved['insurance'],'');self.assertEqual(saved['overtime'],'');self.assertEqual(saved['attendance_hourly'],'')
        self.assertEqual(saved['family_rates_confirmed'],'False')
    def test_old_or_invalid_marker_and_fractional_rial_rejected(self):
        for data in ({'effective_month':self.start,'employee_base':'100'},self.data(currency_entry_mode='toman-old',employee_base='100'),self.data(employee_base='123.4')):
            self.assertFalse(GlobalForm(data,exact_rial=True).is_valid())
        # A legacy sub-Rial value remains visible, never rounded or silently overwritten.
        f=GlobalForm(exact_rial=True,initial={'employee_base':'123.45'})
        self.assertEqual(f['employee_base'].value(),'1234.50')
    def test_employee_exact_rial_and_percentage(self):
        data=self.data(base_mode='fixed',fixed='123456789',sales_mode='specific',percent='0.91',insured='unknown',payment='company',optional_overtime='off',attendance_deduction='off',daily_target='off',overtime_override='1234567',deduction_override='11')
        f=EmployeeForm(data,exact_rial=True);self.assertTrue(f.is_valid(),f.errors);saved=f.serial()
        self.assertEqual(Decimal(saved['fixed'])*10,Decimal('123456789'));self.assertEqual(Decimal(saved['overtime_override'])*10,Decimal('1234567'));self.assertEqual(Decimal(saved['deduction_override'])*10,Decimal('11'));self.assertEqual(Decimal(saved['percent']),Decimal('0.91'))
        self.assertNotIn('currency_entry_mode',saved)
    def test_internal_legacy_forms_still_toman(self):
        f=GlobalForm({'effective_month':self.start,'employee_base':'123.4'})
        self.assertTrue(f.is_valid(),f.errors);self.assertEqual(Decimal(f.serial()['employee_base']),Decimal('123.4'))
        self.assertNotIn('data-money-exempt',f.fields['employee_base'].widget.attrs)


class PayrollExactRialRouteTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from core.models import Branch, EmployeeProfile
        self.actor=get_user_model().objects.create(username='synthetic-rial-reviewer')
        branch=Branch.objects.create(name='Synthetic currency workspace')
        profile,_=EmployeeProfile.objects.get_or_create(user=self.actor)
        profile.role='manager';profile.branch=branch;profile.save()
        self.client.force_login(self.actor)

    def test_stale_and_duplicate_marker_post_no_version_then_exact_valid(self):
        from django.urls import reverse
        from urllib.parse import urlencode
        from core.payroll_review_models import PayrollReviewVersion
        from core.models import PayrollSnapshot
        url=reverse('payroll_review')+'?jy=1405&jm=10'
        payload={'effective_month':'1405/10/01','employee_base':'123456789','cc_sales':'0.91'}
        with override_settings(PAYROLL_MANAGE_USERNAMES={self.actor.username},PAYROLL_OWNER_USERNAMES=set()):
            before=PayrollReviewVersion.objects.count();snapshots=PayrollSnapshot.objects.count()
            million=self.client.get(url);self.assertContains(million,'مبالغ به میلیون تومان');self.assertContains(million,'نوع نمایش:');self.assertNotContains(million,'name="currency_entry_mode"');self.assertNotContains(million,'ذخیره نسخه تنظیمات پیش‌نمایش')
            exact=url+'&unit=rial'
            rial=self.client.get(exact);self.assertContains(rial,'مبالغ به ریال');self.assertContains(rial,'name="currency_entry_mode"');self.assertContains(rial,'ذخیره نسخه تنظیمات پیش‌نمایش')
            self.assertEqual(self.client.post(url,{**payload,'currency_entry_mode':RIAL_ENTRY_MODE}).status_code,403)
            self.assertEqual(PayrollReviewVersion.objects.count(),before)
            self.assertEqual(self.client.post(exact,payload).status_code,200)
            self.assertEqual(PayrollReviewVersion.objects.count(),before)
            duplicated=urlencode([*payload.items(),('currency_entry_mode',RIAL_ENTRY_MODE),('currency_entry_mode',RIAL_ENTRY_MODE)])
            self.assertEqual(self.client.post(exact,duplicated,content_type='application/x-www-form-urlencoded').status_code,200)
            self.assertEqual(PayrollReviewVersion.objects.count(),before)
            result=self.client.post(exact,{**payload,'currency_entry_mode':RIAL_ENTRY_MODE})
            self.assertEqual(result.status_code,302)
            self.assertEqual(PayrollReviewVersion.objects.count(),before+1)
            version=PayrollReviewVersion.objects.get(profile__isnull=True,effective_month='2026-12-22')
            self.assertEqual(Decimal(version.values['employee_base'])*10,Decimal('123456789'))
            self.assertEqual(Decimal(version.values['cc_sales']),Decimal('0.91'))
            self.assertNotIn('currency_entry_mode',version.values)
            self.assertEqual(PayrollSnapshot.objects.count(),snapshots)
            self.assertContains(self.client.get(url+'&settings=1'),'12.35')
            self.assertNotContains(self.client.get(url),'name="employee_base"')
            self.assertContains(self.client.get(exact),'value="123456789"')
            self.assertEqual(PayrollReviewVersion.objects.count(),before+1)
