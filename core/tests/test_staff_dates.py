from datetime import date,datetime,timezone
from types import SimpleNamespace
from django.template import Context,Template
from django.test import SimpleTestCase
from core.jalali import format_jalali,parse_jalali
from core.forms import JalaliDateField
from core.staff_dates import calendar_country,format_staff_date,parse_staff_date,StaffDateField

class StaffDateTests(SimpleTestCase):
    def test_calendar_explicit_and_scope(self):
        ir=SimpleNamespace(code='IR');tr=SimpleNamespace(code='TR')
        req=SimpleNamespace(country_scope=ir,country_scope_code='IR')
        self.assertEqual(calendar_country(req),'IR');self.assertEqual(calendar_country(req,tr),'TR')
        req.country_scope_code='ALL';self.assertIsNone(calendar_country(req));self.assertEqual(calendar_country(req,ir),'IR')
        self.assertIsNone(calendar_country(req,None));self.assertIsNone(calendar_country(None))
        self.assertEqual(format_staff_date(date(2026,12,22),'Iran'),'1405/10/01')
        self.assertEqual(format_staff_date(date(2026,12,22),'Türkiye'),'2026/12/22')
        self.assertEqual(format_staff_date(date(2026,12,22),None),'تقویم نامشخص')
    def test_timezone_boundary_and_date_only(self):
        value=datetime(2026,12,21,20,45,tzinfo=timezone.utc)
        self.assertEqual(format_staff_date(value,'IR',True),'1405/10/01 00:15')
        self.assertEqual(format_staff_date(value,'TR',True),'2026/12/21 23:45')
        self.assertEqual(format_staff_date(value,'IR'),'1405/10/01')
        self.assertEqual(format_staff_date(value,'TR'),'2026/12/21')
        self.assertEqual(format_staff_date(date(2026,12,22),'TR'),'2026/12/22')
        self.assertEqual(value.isoformat(),'2026-12-21T20:45:00+00:00')
    def test_strict_roundtrip_and_leap(self):
        for raw in ('1405/10/01','۱۴۰۵/۱۰/۰۱','١٤٠٥/١٠/٠١','1405-10-01'):
            self.assertEqual(parse_staff_date(raw,'IR'),date(2026,12,22))
        for raw in ('1405/13/01','1405/00/01','1405/07/31','1405/12/30','1405/10/00','1405/01/32','2026-12-22'):
            with self.assertRaises(ValueError):parse_staff_date(raw,'IR')
        leap=parse_staff_date('1403/12/30','IR');self.assertEqual(leap,date(2025,3,20));self.assertEqual(format_staff_date(leap,'IR'),'1403/12/30')
        self.assertEqual(parse_staff_date('2028/02/29','TR'),date(2028,2,29))
        with self.assertRaises(ValueError):parse_staff_date('2027/02/29','TR')
        self.assertEqual(parse_staff_date('2026-12-22','IR',allow_iso=True),date(2026,12,22))
        self.assertEqual(parse_jalali('1405/10/01'),date(2026,12,22))
        self.assertEqual(JalaliDateField().clean('1405/10/01'),date(2026,12,22))
    def test_form_roundtrip_and_template_scope(self):
        ir=StaffDateField(country='IR');tr=StaffDateField(country='TR')
        d=date(2026,12,22)
        self.assertEqual(ir.widget.format_value(d),'1405/10/01');self.assertEqual(ir.clean(ir.widget.format_value(d)),d)
        self.assertEqual(tr.widget.format_value(d),'2026/12/22');self.assertEqual(tr.clean(tr.widget.format_value(d)),d)
        self.assertEqual(ir.widget.format_value('invalid-value'),'invalid-value')
        t=Template('{% load staff_date_tags %}{% gl_date value %}|{% gl_date value country=record.country with_time=True %}|{{ value|date:"Y-m-d" }}')
        req=SimpleNamespace(country_scope_code='ALL')
        output=t.render(Context({'request':req,'value':d,'record':SimpleNamespace(country='TR')}))
        self.assertEqual(output,'تقویم نامشخص|2026/12/22|2026-12-22')
        req.country_scope_code='IR';self.assertEqual(t.render(Context({'request':req,'value':d,'record':SimpleNamespace(country='TR')})),'1405/10/01|2026/12/22|2026-12-22')
    def test_inventory_preserves_canonical_attributes_and_detects_human_risk(self):
        from scripts.audit_staff_visible_dates import inspect
        source='''<p>{{ row.created_at|date:"Y-m-d" }}</p>
<input type="date" value="{{ row.appointment_date|date:'Y-m-d' }}">
<span>{{ row.created_at|jdate_en }}</span>
<time>{{ row.closed_at }}</time>
<script>new Date().toISOString();new Date().toLocaleDateString();</script>'''
        self.assertEqual([x['kind'] for x in inspect(source)],['date-filter-visible-review','date-filter-attribute-review','native-date-input-review','legacy-jalali-country-review','raw-date-visible-review','js-date-display-review','js-date-machine-review'])
    def test_nullable_country_fallback_does_not_raise_or_guess(self):
        d=date(2026,12,22)
        template=Template('{% load staff_date_tags %}{% gl_date value country=receipt.branch.country fallback_country=patient.home_branch.country %}|{% gl_date value country=patient.home_branch.country fallback_country=country_scope %}')
        req=SimpleNamespace(country_scope_code='ALL')
        ctx={'request':req,'value':d,'receipt':SimpleNamespace(branch=None),'patient':SimpleNamespace(home_branch=None)}
        self.assertEqual(template.render(Context(ctx)),'تقویم نامشخص|تقویم نامشخص')
        ctx['patient'].home_branch=SimpleNamespace(country='IR');ctx['country_scope']='TR'
        self.assertEqual(template.render(Context(ctx)),'1405/10/01|1405/10/01')
        ctx['receipt'].branch=SimpleNamespace(country='TR')
        self.assertEqual(template.render(Context(ctx)),'2026/12/22|1405/10/01')
        ctx['patient'].home_branch=None
        self.assertEqual(template.render(Context(ctx)),'2026/12/22|2026/12/22')
