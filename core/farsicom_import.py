"""Review historical Farsicom purchases without creating leads or payment events."""
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from io import BytesIO, StringIO
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from .lead_contacts import lock_numbers, valid_phone
from .models import (
    AuditLog, FinancialTransaction, LeadContactPhone, PatientProfile, ReferralLead,
    VisitAppointment, normalize_lead_phone,
)
from .treatment_excel_weekly_import import NS, _col_index, _text


COLUMNS = ('کد مشتری', 'نام', 'شماره پرونده', 'موبایل', 'تلفن')
MAX_ROWS = 10
TRANSLATE = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك', '01234567890123456789یک')
LABELS = {
    'create': 'قابل ایجاد', 'fill': 'قابل تکمیل', 'created': 'ایجاد شد',
    'updated': 'تکمیل شد', 'unchanged': 'قبلاً ثبت شده', 'review': 'نیازمند بررسی',
}


def normalized(value):
    return unicodedata.normalize('NFKC', str(value or '')).translate(TRANSLATE).strip()


def name_key(value):
    name = re.sub(r'^(خانم|آقای|آقا)\s+', '', normalized(value))
    return re.sub(r'[\s\u200c\u200d]+', '', name)


def archive_key(value):
    return normalized(value).casefold()


@dataclass(frozen=True)
class SourceRow:
    number: int
    code: str
    name: str
    case: str
    phone: str
    landline: str


def workbook_cells(raw):
    try:
        with ZipFile(BytesIO(raw)) as book:
            members = book.infolist()
            if len(members) > 100 or sum(f.file_size for f in members) > 4_000_000:
                raise ValueError('حجم محتوای فایل بیش از محدوده پایلوت است.')
            sheets = [f.filename for f in members if re.fullmatch(r'xl/worksheets/[^/]+\.xml', f.filename)]
            if len(sheets) != 1:
                raise ValueError('فایل پایلوت باید یک شیت داشته باشد.')
            strings = []
            if 'xl/sharedStrings.xml' in book.namelist():
                strings = [''.join(t.text or '' for t in cell.findall('.//s:t', NS))
                           for cell in ElementTree.fromstring(book.read('xl/sharedStrings.xml')).findall('s:si', NS)]
            sheet = ElementTree.fromstring(book.read(sheets[0]))
            rows = []
            for row in sheet.findall('./s:sheetData/s:row', NS):
                values = {}
                for cell in row.findall('s:c', NS):
                    if cell.find('s:f', NS) is not None or cell.get('t') == 'e':
                        raise ValueError('فایل باید فقط مقدار ثابت داشته باشد.')
                    value = _text(cell, strings)
                    if value:
                        index = _col_index(cell.get('r', ''))
                        if not 0 <= index < 6 or index in values:
                            raise ValueError('ساختار ستون‌های فایل نامعتبر است.')
                        values[index] = value
                if values:
                    rows.append([values.get(i, '') for i in range(max(values) + 1)])
            return rows
    except (BadZipFile, ElementTree.ParseError, KeyError, RuntimeError) as exc:
        raise ValueError('فایل اکسل خوانا نیست.') from exc


def parse_source(raw, *, pasted=False):
    if not raw or len(raw) > 300_000:
        raise ValueError('یک فایل یا جدول حداکثر ۳۰۰ کیلوبایتی انتخاب کنید.')
    grid = (list(csv.reader(StringIO(raw.decode('utf-8-sig')), delimiter='\t'))
            if pasted else workbook_cells(raw))
    grid = [r for r in grid if any(str(v).strip() for v in r)]
    if not 2 <= len(grid) <= MAX_ROWS + 1:
        raise ValueError('هر نوبت پایلوت باید یک تا ده مشتری داشته باشد.')
    headers = [normalized(v) for v in grid[0]]
    if len(set(headers)) != len(headers) or set(headers) - {'ID'} != set(COLUMNS):
        raise ValueError('ستون‌های کد مشتری، نام، شماره پرونده، موبایل و تلفن لازم است.')
    result = []
    for i, values in enumerate(grid[1:], 1):
        if len(values) > len(headers):
            raise ValueError(f'تعداد ستون‌های ردیف {i} اشتباه است.')
        fields = dict(zip(headers, values))
        code, name, case, phone, land = (str(fields.get(c, '')).strip() for c in COLUMNS)
        code = normalized(code)
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,120}', code) or not name or len(name) > 140 or not case or len(case) > 64:
            raise ValueError(f'کد، نام یا شماره پرونده ردیف {i} نامعتبر است.')
        try:
            phone = valid_phone(phone)
        except ValidationError:
            phone = ''
        if not re.fullmatch(r'09[0-9]{9}', phone):
            raise ValueError(f'موبایل ردیف {i} معتبر نیست.')
        result.append(SourceRow(i, code, name, case, phone, land))
    for keys in ([r.code for r in result], [r.phone for r in result], [archive_key(r.case) for r in result]):
        if any(n > 1 for n in Counter(keys).values()):
            raise ValueError('در خود فایل کد مشتری، موبایل یا شماره پرونده تکراری است.')
    return result


class Evidence:
    """Collect all matches, including historical formats. Never select the first match."""
    def __init__(self, rows):
        by_code = {r.code: r.number for r in rows}
        by_phone = {r.phone: r.number for r in rows}
        by_case = {archive_key(r.case): r.number for r in rows}
        by_name = defaultdict(set)
        for row in rows:
            by_name[name_key(row.name)].add(row.number)
        self.other_name_matches = set()
        self.patients = defaultdict(list)
        self.leads = defaultdict(list)
        self.visits = defaultdict(list)
        self.money = defaultdict(list)
        self.extra_contacts = defaultdict(set)
        for lead_id, number in LeadContactPhone.objects.values_list('lead_id', 'phone').iterator():
            owner = by_phone.get(normalize_lead_phone(number))
            if owner:
                self.extra_contacts[lead_id].add(owner)
        for patient in PatientProfile.objects.only(
            'id', 'full_name', 'phone', 'crm_id', 'case_number', 'landline',
            'home_branch_id', 'farsicom_status', 'updated_at',
        ).order_by().iterator():
            owners = {by_phone.get(normalize_lead_phone(patient.phone)), by_code.get(normalized(patient.crm_id)),
                      by_case.get(archive_key(patient.case_number))}
            self.other_name_matches.update(by_name.get(name_key(patient.full_name), set()) - owners)
            for owner in owners - {None}:
                self.patients[owner].append(patient)
        for lead in ReferralLead.objects.only(
            'id', 'full_name', 'phone', 'alternate_phone', 'crm_id', 'school_enrollment_id',
        ).order_by().iterator():
            owners = {by_phone.get(normalize_lead_phone(lead.phone)),
                      by_phone.get(normalize_lead_phone(lead.alternate_phone)),
                      by_code.get(normalized(lead.crm_id))}
            owners.update(self.extra_contacts.get(lead.pk, ()))
            self.other_name_matches.update(by_name.get(name_key(lead.full_name), set()) - owners)
            for owner in owners - {None}:
                self.leads[owner].append(lead)
        for phone, name, status, branch_id in VisitAppointment.objects.order_by().values_list(
            'phone', 'full_name', 'status', 'branch_id',
        ).iterator():
            owner = by_phone.get(normalize_lead_phone(phone))
            if owner:
                self.visits[owner].append((name, status, branch_id))
        entries = FinancialTransaction.objects.filter(entry_type='inc').exclude(review_status='cancelled')
        for ref, name, source, status, branch_id in entries.order_by().values_list(
            'patient_ref', 'person_name', 'source', 'review_status', 'branch_id',
        ).iterator():
            for owner in {by_code.get(normalized(ref)), by_phone.get(normalize_lead_phone(ref))} - {None}:
                self.money[owner].append((ref, name, source, status, branch_id))


@dataclass
class Decision:
    row: SourceRow
    action: str
    reason: str
    patient: object
    changes: dict
    leads: int
    profiles: int
    receipts: int
    landline_note: str = ''

    @property
    def label(self):
        return LABELS[self.action]

    def signature(self):
        return [self.action, self.patient.pk if self.patient else None, self.changes,
                self.reason, self.leads, self.profiles, self.receipts,
                self.patient.updated_at.isoformat() if self.patient else None]


def match(row, evidence):
    patients = evidence.patients[row.number]
    leads = evidence.leads[row.number]
    visits = evidence.visits[row.number]
    money = evidence.money[row.number]
    patient = patients[0] if len(patients) == 1 else None
    receipts = [entry for entry in money if normalized(entry[0]) == row.code and entry[2] == 'crm'
                and entry[3] == 'approved']
    land = ''
    land_note = ''
    if row.landline:
        try:
            land = valid_phone(row.landline)
        except ValidationError:
            pass
        if not re.fullmatch(r'0[1-8][0-9]{9}', land):
            land = ''
            land_note = 'تلفن ثابت تا تأیید کد شهر ثبت نشد.'

    def outcome(action, reason, changes=None):
        return Decision(row, action, reason, patient, changes or {}, len(leads), len(patients),
                        len(receipts), land_note)

    if len(patients) > 1:
        return outcome('review', 'کد، موبایل یا شماره بایگانی به چند پرونده بیمار می‌رسد.')
    if len(leads) > 1:
        return outcome('review', 'روی این هویت چند سابقه لید هست. انتخاب پرونده به بررسی دستی نیاز دارد.')
    if row.number in evidence.other_name_matches:
        return outcome('review', 'نام کامل در سابقه دیگری با موبایل یا شناسه متفاوت نیز دیده شد.')
    if patient and (normalize_lead_phone(patient.phone) != row.phone
                    or (patient.crm_id and normalized(patient.crm_id) != row.code)
                    or (patient.case_number and archive_key(patient.case_number) != archive_key(row.case))):
        return outcome('review', 'شناسه، موبایل یا شماره بایگانی پرونده بیمار با فایل تعارض دارد.')
    if leads:
        lead = leads[0]
        if lead.school_enrollment_id or normalize_lead_phone(lead.phone) != row.phone:
            return outcome('review', 'تطبیق مربوط به شماره فرعی، پرونده مدرسه یا موبایل دیگری است.')
        if lead.crm_id and normalized(lead.crm_id) != row.code:
            return outcome('review', 'کد CRM لید با فایل فرق دارد.')
    names = [p.full_name for p in patients if p.full_name] + [l.full_name for l in leads]
    names += [v[0] for v in visits] + [m[1] for m in money]
    if any(name_key(name) != name_key(row.name) for name in names):
        return outcome('review', 'نام کامل در سوابق استاف یا مرجع مالی با نام فایل یکسان نیست.')
    if any(normalized(m[0]) == row.code and str(m[0]) != row.code for m in money):
        return outcome('review', 'قالب مرجع مالی موجود باید پیش از اتصال تأیید شود.')
    if any(normalized(m[0]) == row.code and m[2] != 'crm' for m in money):
        return outcome('review', 'کد مشتری با یک مرجع مالی خارج از CRM هم‌پوشانی دارد.')
    exact_code = (patient and normalized(patient.crm_id) == row.code) or (
        leads and normalized(leads[0].crm_id) == row.code)
    exact_case = patient and archive_key(patient.case_number) == archive_key(row.case)
    attended = [v for v in visits if v[1] in ('arrived', 'completed')]
    if receipts:
        proof = 'کد و نام کامل با سابقه مالی تأییدشده فارسیکام یکسان است.'
    elif exact_code or exact_case:
        proof = 'شناسه موجود و موبایل در یک پرونده تأیید شد.'
    elif attended and (patient or leads):
        proof = 'نام کامل و موبایل در سابقه بالینیِ مراجعه‌شده و رکورد استاف همسان است.'
    else:
        return outcome('review', 'برای تأیید مستقل هویت، مدرک بالینی، بایگانی یا مرجع مالی کافی پیدا نشد.')
    if patient and patient.landline and land and normalize_lead_phone(patient.landline) != land:
        return outcome('review', 'تلفن ثابت موجود با تلفن فایل فرق دارد.')
    if patient and patient.crm_id and patient.crm_id != row.code:
        return outcome('review', 'قالب ذخیره‌شده کد CRM نیازمند بررسی است.')
    proposed = {'crm_id': row.code, 'case_number': row.case, 'farsicom_status': 'won'}
    branches = {m[4] for m in receipts if m[4]} | {v[2] for v in attended if v[2]}
    if len(branches) == 1:
        proposed['home_branch_id'] = branches.pop()
    if land:
        proposed['landline'] = land
    if patient:
        if not patient.full_name:
            proposed['full_name'] = row.name
        changes = {key: value for key, value in proposed.items() if not getattr(patient, key)}
        return outcome('fill' if changes else 'unchanged', proof, changes)
    return outcome('create', proof, {**proposed, 'full_name': row.name, 'phone': row.phone})


def preview(rows):
    evidence = Evidence(rows)
    return [match(r, evidence) for r in rows]


def seal(decision):
    encoded = json.dumps(decision.signature(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def apply_review(rows, expected, *, actor, batch):
    # A concurrent Staff write invalidates the reviewed decision. Retrying is safe.
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                if not connection.savepoint_ids:
                    cursor.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext('greenlife-farsicom-purchases')::bigint)")
        lock_numbers([r.phone for r in rows])
        decisions = preview(rows)
        for decision, (old_action, digest) in zip(decisions, expected, strict=True):
            if decision.action in ('review', 'unchanged'):
                continue
            if old_action not in ('create', 'fill') or seal(decision) != digest:
                decision.action, decision.reason = 'review', 'نتیجه از زمان پیش‌نمایش تغییر کرده است.'
                continue
            try:
                with transaction.atomic():
                    created = decision.action == 'create'
                    changes = decision.changes
                    before = {} if created else {k: getattr(decision.patient, k) for k in changes}
                    if created:
                        patient = PatientProfile.objects.create(created_by=actor, **changes)
                    else:
                        patient = decision.patient
                        updated = PatientProfile.objects.filter(pk=patient.pk, updated_at=patient.updated_at,
                                                                **before).update(**changes, updated_at=timezone.now())
                        if updated != 1:
                            decision.action, decision.reason = 'review', 'پرونده هم‌زمان ویرایش شد.'
                            continue
                    # New records need only their PK and digest to reconcile. Never copy
                    # telephone numbers, names or the submitted workbook to general audit logs.
                    fields = sorted(changes)
                    after_hash = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()
                    AuditLog.objects.create(actor=actor, action='farsicom_purchase', object_type='PatientProfile',
                                            object_id=str(patient.pk), path='/admin/core/patientprofile/farsicom/',
                                            method='POST', metadata={'batch': batch, 'row': decision.row.number,
                                            'created': created, 'before': before, 'fields': fields,
                                            'after_sha256': after_hash})
                    decision.patient = patient
                    decision.action = 'created' if created else 'updated'
            except IntegrityError:
                decision.action, decision.reason = 'review', 'قید یکتایی یا تغییر هم‌زمان مانع ثبت شد.'
        return decisions
