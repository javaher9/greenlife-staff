"""Branch-scoped, read-only Patient 360 directory."""
import re
from unicodedata import normalize

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Replace
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import PatientProfile, VisitAppointment, lead_phone_variants

CENTRAL_ROLES = {'admin', 'internal_manager'}
BRANCH_ROLES = {'consultant', 'receptionist', 'manager'}
DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
NAME_TRANSLATION = str.maketrans({'ي': 'ی', 'ى': 'ی', 'ك': 'ک', '\u200c': '', '\u200e': '', '\u200f': ''})
PHONE_PATTERN = re.compile(r'\+?[0-9][0-9 ()-]*\Z')
MAX_RESULTS = 25


def can_search_patient_360(user, profile):
    if not profile or not user.is_active or not profile.is_active:
        return False
    return (user.is_superuser or profile.role in CENTRAL_ROLES
            or (profile.role in BRANCH_ROLES and bool(profile.branch_id)))


def _visible_patients(user, profile):
    qs = PatientProfile.objects.select_related('home_branch')
    if user.is_superuser or profile.role in CENTRAL_ROLES:
        return qs
    # Same-branch visits qualify cross-branch patients. Keep unassigned archives
    # hidden and never infer branch from a person's name or an entered phone.
    has_branch_visit = VisitAppointment.objects.filter(
        branch_id=profile.branch_id, phone=OuterRef('phone'),
    )
    return qs.filter(
        Q(home_branch_id=profile.branch_id) | Exists(has_branch_visit)
    ).exclude(home_branch_id__isnull=True, farsicom_status='won')


def _normalize_query(raw):
    return ' '.join(normalize('NFKC', raw[:140]).translate(DIGITS).translate(NAME_TRANSLATION).split())


def _match_patients(qs, query):
    case_match = Q(case_number__iexact=query)
    if query.startswith('#') and re.fullmatch(r'[0-9]{1,10}', query[1:]):
        return qs.filter(Q(pk=int(query[1:])) | case_match)
    if PHONE_PATTERN.fullmatch(query):
        phone_digits = re.sub(r'[^0-9]', '', query)
        # Exact only: no prefix or partial matching on private mobile numbers.
        if 8 <= len(phone_digits) <= 15:
            case_match |= Q(phone__in=lead_phone_variants(query))
        return qs.filter(case_match)
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 /_-]*', query) and any(c.isdigit() for c in query):
        return qs.filter(case_match)
    if sum(c.isalpha() for c in query) < 3:
        return qs.filter(case_match)
    name = 'full_name'
    for source, target in [('ي', 'ی'), ('ى', 'ی'), ('ك', 'ک'), ('\u200c', ''), ('\u200e', ''), ('\u200f', '')]:
        name = Replace(name, Value(source), Value(target))
    qs = qs.alias(search_name=name)
    name_match = Q()
    for word in query.split()[:8]:
        name_match &= Q(search_name__icontains=word)
    return qs.filter(case_match | name_match)


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def patient_360_search(request):
    user = request.user
    profile = getattr(user, 'profile', None)
    if not can_search_patient_360(user, profile):
        raise PermissionDenied
    submitted = request.method == 'POST'
    raw = request.POST.get('q', '')[:140] if submitted else ''
    query = _normalize_query(raw)
    valid = len(query) >= 3 or bool(re.fullmatch(r'#[0-9]{1,10}', query))
    matches = []
    if submitted and valid:
        # Keep names, last four digits, branch, and record number only.
        patients = _match_patients(_visible_patients(user, profile), query)
        for patient in patients.order_by('full_name', 'pk')[:MAX_RESULTS + 1]:
            phone = re.sub(r'[^0-9]', '', patient.phone.translate(DIGITS))
            matches.append({
                'pk': patient.pk,
                'name': patient.full_name,
                'branch': patient.home_branch.name if patient.home_branch_id else '',
                'number': (patient.case_number or f'#{patient.pk}').translate(DIGITS),
                'last_four': phone[-4:] if len(phone) >= 8 else '',
            })
    response = render(request, 'core/patient_360_search.html', {
        'matches': matches[:MAX_RESULTS],
        'more': len(matches) > MAX_RESULTS,
        'submitted': submitted,
        'valid': valid,
    })
    response['Referrer-Policy'] = 'same-origin'
    return response
