from datetime import date, datetime, timezone
from types import SimpleNamespace
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.template import Context, Template
from core.payroll_calendar import PayrollJalaliField, calendar_code, display_date
from core.payroll_review_forms import GlobalForm, EmployeeForm, PayrollEvidenceForm
from core.payroll_mission_views import MissionFilterForm

class PayrollCalendarTests(SimpleTestCase):
    def test_dates_and_timezone(self):
        self.assertEqual(display_date(date(2026,12,22)), '1405/10/01')
        self.assertEqual(display_date(date(2026,12,22),'TR'),'2026-12-22')
        self.assertEqual(display_date(date(2026,12,22),''),'تقویم نامشخص')
        self.assertEqual(display_date(datetime(2026,12,21,21,0,tzinfo=timezone.utc)), '1405/10/01')
        self.assertEqual(display_date(date(2025,3,20)), '1403/12/30')
        self.assertEqual(display_date(date(2025,3,21)), '1404/01/01')
        self.assertEqual(Template('{% load payroll_calendar_tags %}{{ day|payroll_date:code }}').render(Context({'day':date(2026,12,22),'code':'IR'})), '1405/10/01')
    def test_validation_and_roundtrip(self):
        field=PayrollJalaliField()
        for raw in ('1405/10/01','۱۴۰۵/۱۰/۰۱','1405-10-01','2026-12-22'):
            self.assertEqual(field.clean(raw),date(2026,12,22))
        self.assertEqual(field.clean('1403/12/30'),date(2025,3,20))
        for invalid in ('1404/12/30','1405/13/01','1405/07/31','1405/00/01','1405/10/00','2026/12/22'):
            with self.subTest(invalid=invalid),self.assertRaises(ValidationError): field.clean(invalid)
    def test_visible_inputs_and_canonical_storage(self):
        for cls, key in ((GlobalForm,'effective_month'),(EmployeeForm,'effective_month'),(PayrollEvidenceForm,'event_date')):
            form=cls(initial={key:date(2026,12,22)})
            self.assertIn('value="1405/10/01"',str(form[key]))
            self.assertNotIn('2026-12-22',str(form[key]))
            self.assertEqual(form.fields[key].clean('1405/10/01'),date(2026,12,22))
            tr=cls(initial={key:date(2026,12,22)},calendar_code='TR')
            self.assertIn('value="2026-12-22"',str(tr[key]))
    def test_filter_and_scope(self):
        form=MissionFilterForm({'from_day':'1405/10/01','to_day':'1405/10/08'})
        self.assertTrue(form.is_valid(),form.errors)
        self.assertEqual(form.cleaned_data['from_day'],date(2026,12,22))
        canonical=MissionFilterForm({'from_day':'2026-12-22'})
        self.assertTrue(canonical.is_valid())
        self.assertIn('value="1405/10/01"',str(canonical['from_day']))
        self.assertEqual(calendar_code(SimpleNamespace()),'IR')
        self.assertEqual(calendar_code(SimpleNamespace(country_scope_code='TR')),'TR')
        self.assertEqual(calendar_code(SimpleNamespace(country_scope_code='ALL'),SimpleNamespace(country=SimpleNamespace(code='TR'))),'TR')
