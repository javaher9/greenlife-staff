from datetime import date
from decimal import Decimal as D
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from core.models import Branch,EmployeeProfile,TreatmentCatalogItem,PayrollSnapshot
from core.payroll_catalog_rates import lipolytic_catalog_rows
from core.payroll_review_forms import GlobalForm,PayrollEvidenceForm
from core.payroll_review_models import PayrollReviewVersion,PayrollEvidenceReview
from core.payroll_month_preview import preview

class PayrollCatalogRatesTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='Synthetic catalog branch')
        self.other_branch=Branch.objects.create(name='Synthetic catalog other branch')
        self.actor=get_user_model().objects.create(username='synthetic-catalog-reviewer')
        self.user=get_user_model().objects.create(username='synthetic-catalog-doctor')
        self.profile,_=EmployeeProfile.objects.get_or_create(user=self.user)
        self.profile.branch=self.branch;self.profile.role='doctor';self.profile.save()
        self.start=date(2026,12,22);self.end=date(2027,1,21)
        self.a=TreatmentCatalogItem.objects.create(category='lipolytic',name='Synthetic A')
        self.b=TreatmentCatalogItem.objects.create(category='lipolytic',name='Synthetic B',branch=self.branch)
        self.other=TreatmentCatalogItem.objects.create(category='lipolytic',name='Synthetic C',branch=self.other_branch)
        TreatmentCatalogItem.objects.create(category='device',name='Synthetic irrelevant')
    def form(self,values=None,**data):
        return GlobalForm({'effective_month':str(self.start),**data},catalog_items=lipolytic_catalog_rows(),initial=values or {})
    def test_active_catalog_add_rename_deactivate_and_history(self):
        key=str(self.a.pk);f=self.form(**{f'catalog_{key}_rx':'123',f'catalog_{key}_other':'45'})
        self.assertTrue(f.is_valid(),f.errors);old=f.serial()
        self.assertEqual(old['catalog_rates'][key],{'name':'Synthetic A','branch_id':None,'rx':'123','other':'45'})
        hist=PayrollReviewVersion.objects.create(effective_month=self.start,values=old,created_by=self.actor)
        self.a.name='Synthetic renamed';self.a.save();self.b.is_active=False;self.b.save()
        new=TreatmentCatalogItem.objects.create(category='lipolytic',name='Synthetic new')
        f=GlobalForm(catalog_items=lipolytic_catalog_rows(),initial=old)
        self.assertEqual(f.fields[f'catalog_{key}_rx'].initial,'123')
        self.assertEqual(f.fields[f'catalog_{new.pk}_rx'].initial,'')
        self.assertNotIn(f'catalog_{self.b.pk}_rx',f.fields)
        self.assertTrue(f.fields[f'archived_{self.b.pk}_rx'].disabled)
        self.assertFalse(any(x.startswith('material_') for x in f.fields))
        f=self.form(old,**{f'catalog_{key}_rx':'123',f'catalog_{key}_other':'45'})
        self.assertTrue(f.is_valid());saved=f.serial()
        self.assertEqual(saved['catalog_rates'][key]['name'],'Synthetic renamed')
        self.assertEqual(saved['catalog_rates'][str(self.b.pk)],old['catalog_rates'][str(self.b.pk)])
        self.assertEqual(saved['catalog_rates'][str(new.pk)]['rx'],'')
        hist.refresh_from_db();self.assertEqual(hist.values['catalog_rates'][key]['name'],'Synthetic A')
    def test_legacy_exact_unique_only(self):
        legacy={'material_1_name':'Synthetic A','material_1_rx':'17','material_1_other':'11','material_2_name':'Synthetic B altered','material_2_rx':'99'}
        f=GlobalForm(catalog_items=lipolytic_catalog_rows(),initial=legacy)
        self.assertEqual(f.fields[f'catalog_{self.a.pk}_rx'].initial,'')
        self.assertIn('17',f.fields[f'catalog_{self.a.pk}_rx'].label)
        self.assertEqual(f.fields[f'catalog_{self.b.pk}_rx'].initial,'')
        TreatmentCatalogItem.objects.create(category='lipolytic',name='Synthetic A',branch=self.branch)
        f=GlobalForm(catalog_items=lipolytic_catalog_rows(),initial=legacy)
        self.assertEqual(f.fields[f'catalog_{self.a.pk}_rx'].initial,'')
        bound=self.form(legacy);self.assertTrue(bound.is_valid());self.assertEqual(bound.serial()['material_1_rx'],'17')
        self.assertEqual(bound.serial()['catalog_rates'][str(self.a.pk)]['rx'],'')
    def test_evidence_choice_scope_and_active(self):
        data={'event_date':str(self.start),'kind':'meso_rx','source_ref':'synthetic','decision':'approved','value':'','note':'synthetic','attested':'on'}
        items=lipolytic_catalog_rows(branch_id=self.branch.pk)
        f=PayrollEvidenceForm({**data,'material':f'catalog:{self.a.pk}'},catalog_items=items)
        self.assertTrue(f.is_valid(),f.errors);self.assertEqual(f.cleaned_data['value'],f'catalog:{self.a.pk}')
        self.assertFalse(PayrollEvidenceForm({**data,'material':f'catalog:{self.other.pk}'},catalog_items=items).is_valid())
        self.assertFalse(PayrollEvidenceForm({**data,'value':'material_1'},catalog_items=items).is_valid())
        self.a.is_active=False;self.a.save()
        self.assertFalse(PayrollEvidenceForm({**data,'material':f'catalog:{self.a.pk}'},catalog_items=lipolytic_catalog_rows(branch_id=self.branch.pk)).is_valid())
    def test_stable_evidence_rate_snapshot_and_missing(self):
        key=str(self.a.pk);old={'catalog_rates':{key:{'name':'Synthetic snapshot','branch_id':None,'rx':'123','other':'45'}}}
        cfg=PayrollReviewVersion.objects.create(effective_month=self.start,values=old,created_by=self.actor)
        person=PayrollReviewVersion.objects.create(profile=self.profile,effective_month=self.start,values={'base_mode':'fixed','fixed':'12','sales_mode':'none','insured':'no'},created_by=self.actor)
        PayrollEvidenceReview.objects.create(profile=self.profile,event_date=self.start,kind='meso_rx',source_ref='synthetic-catalog-evidence',decision='approved',value=f'catalog:{key}',note='synthetic',reviewed_by=self.actor)
        snapshot=PayrollSnapshot.objects.create(profile=self.profile,month_start=date(2026,11,22),net_salary_toman=12,closed_by=self.actor)
        self.a.name='Synthetic renamed';self.a.is_active=False;self.a.save()
        c=preview(self.profile,self.start,self.end,cfg,person)
        self.assertEqual(c.amounts['meso_rx'],D(1230));self.assertEqual(c.meso_summary[0]['material'],'Synthetic snapshot');self.assertEqual(c.meso_summary[0]['material_id'],key)
        missing=PayrollReviewVersion.objects.create(effective_month=self.start,values={'catalog_rates':{key:{'name':'Synthetic snapshot','rx':'','other':''}}},created_by=self.actor)
        c=preview(self.profile,self.start,self.end,missing,person);self.assertIsNone(c.amounts['meso_rx']);self.assertTrue(c.blockers)
        snapshot.refresh_from_db();self.assertEqual(snapshot.net_salary_toman,12)
    def test_real_route_renders_names(self):
        from django.test import override_settings
        self.actor.is_staff=True;self.actor.save()
        with override_settings(PAYROLL_OWNER_USERNAMES={self.actor.username}):
            self.client.force_login(self.actor)
            response=self.client.get(reverse('payroll_review')+'?jy=1405&jm=10')
            self.assertContains(response,'Synthetic A');self.assertNotContains(response,'ماده 1 · نام/کد کاتالوگ خصوصی')
