from datetime import time

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Branch, PatientProfile, VisitAppointment


class Patient360SearchTests(TestCase):
    def setUp(self):
        self.home = Branch.objects.create(name='شعبه الف - آزمایشی')
        self.other = Branch.objects.create(name='شعبه ب - آزمایشی')
        self.user = User.objects.create_user('search-fixture')
        self.set_role('consultant', self.home)
        self.client.force_login(self.user)
        self.url = reverse('patient_360_search')
        self.patient = PatientProfile.objects.create(
            full_name='كيان آزمايشي', phone='09120000123', home_branch=self.home,
            case_number='NIV-1234')
        self.foreign = PatientProfile.objects.create(
            full_name='کیان شعبهٔ دیگر', phone='09120000567', home_branch=self.other,
            case_number='OTHER-4321')
        self.unassigned = PatientProfile.objects.create(
            full_name='کیان بایگانی نامشخص', phone='09120000890', farsicom_status='won',
            crm_id='qa-001', case_number='ARCH-3333')

    def set_role(self, role, branch, *, active=True):
        self.user.profile.role = role
        self.user.profile.branch = branch
        self.user.profile.is_active = active
        self.user.profile.save(update_fields=['role','branch','is_active'])

    def search(self, q):
        return self.client.post(self.url, {'q': q})

    def test_initial_page_does_not_list_patients_or_echo_get_query(self):
        response = self.client.get(self.url, {'q': 'کیان'})
        self.assertNotContains(response, self.patient.full_name)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual('same-origin', response['Referrer-Policy'])

    def test_name_normalizes_letter_variants_and_allows_reverse_order(self):
        response = self.search('آزمایشی کیان')
        self.assertContains(response, self.patient.full_name)
        self.assertContains(response, '0123')
        self.assertNotContains(response, self.patient.phone)

    def test_full_phone_with_country_code_and_local_digits(self):
        response=self.search('+۹۸ (۹۱۲) ۰۰۰-۰۱۲۳')
        self.assertContains(response, self.patient.full_name)
        self.assertNotContains(response, self.patient.phone)
        self.assertNotContains(self.search('0912000'), self.patient.full_name)

    def test_archive_number_and_explicit_internal_number(self):
        self.assertContains(self.search('niv-۱۲۳۴'), self.patient.full_name)
        self.assertContains(self.search(f'#{self.patient.pk}'), self.patient.full_name)

    def test_other_branch_and_unknown_archive_never_return_for_consultant(self):
        for query in ('کیان', self.foreign.phone, 'OTHER-4321', 'ARCH-3333'):
            response=self.search(query)
            self.assertNotContains(response, self.foreign.full_name)
            self.assertNotContains(response, self.unassigned.full_name)
        self.assertEqual(self.client.get(reverse('patient_360', args=[self.foreign.pk])).status_code,403)

    def test_existing_visit_grants_only_its_branch_patient_visibility(self):
        VisitAppointment.objects.create(
            branch=self.home, full_name=self.foreign.full_name, phone=self.foreign.phone,
            appointment_date=timezone.localdate(), appointment_time=time(10,0),
        )
        self.assertContains(self.search(self.foreign.phone), self.foreign.full_name)

    def test_receptionist_can_search_but_does_not_get_cross_branch_access(self):
        self.set_role('receptionist', self.home)
        response=self.search('کیان')
        self.assertContains(response, self.patient.full_name)
        self.assertNotContains(response, self.foreign.full_name)
        self.assertNotContains(response, self.patient.phone)

    def test_central_admin_can_find_cross_branch_case(self):
        self.set_role('admin', None)
        self.assertContains(self.search('OTHER-4321'), self.foreign.full_name)

    def test_anonymous_inactive_unassigned_and_call_center_access(self):
        self.assertEqual(Client().get(self.url).status_code,302)
        for role, branch, active in [('consultant',None,True),('consultant',self.home,False),
                                     ('call_center',self.home,True)]:
            self.set_role(role, branch, active=active)
            self.assertEqual(self.search('کیان').status_code,403)

    def test_csrf_required_for_search_form(self):
        browser=Client(enforce_csrf_checks=True)
        browser.force_login(self.user)
        rejected=browser.post(self.url, {'q':'کیان'})
        self.assertRedirects(rejected, self.url, fetch_redirect_response=False)
        self.assertIn('no-store', rejected['Cache-Control'])
        token=browser.get(self.url).cookies['csrftoken'].value
        self.assertEqual(browser.post(self.url, {'q':'کیان','csrfmiddlewaretoken':token}, HTTP_ORIGIN='http://testserver').status_code,200)

    def test_result_cap_and_no_data_changes(self):
        for number in range(30):
            PatientProfile.objects.create(
                full_name=f'نام مشترک تست {number:02}',phone=f'0912110{number:04}',home_branch=self.home)
        before=PatientProfile.objects.count()
        response=self.search('نام مشترک')
        self.assertContains(response,'class="p360-search-result"',count=25)
        self.assertContains(response,'نتایج بیشتری هست')
        self.assertEqual(PatientProfile.objects.count(),before)
