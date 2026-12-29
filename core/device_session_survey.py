"""Device-session customer feedback: eligibility and immutable survey facts."""
import json
import unicodedata

from django.conf import settings
from django.db.models import F,Q
from django.utils import timezone
from django.contrib.auth.models import User
from .models import CustomerPortalMember, CustomerServiceRequest, DeviceSessionSurvey, normalize_lead_phone

from .private_payroll_policy import survey_toman
# Employee roles alone do not prove device-operator eligibility. Only exact
# normalized titles explicitly approved in private server configuration qualify.
def _normalize_title(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def configured_operator_titles():
    raw = getattr(settings, "DEVICE_SURVEY_OPERATOR_JOB_TITLES_JSON", "")
    try:
        values = json.loads(raw)
    except (TypeError, ValueError):
        return frozenset()
    if not isinstance(values, list) or not values:
        return frozenset()
    if any(not isinstance(value, str) or not _normalize_title(value) for value in values):
        return frozenset()
    return frozenset(_normalize_title(value) for value in values)


def operator_title_allowed(value):
    return isinstance(value, str) and _normalize_title(value) in configured_operator_titles()


def enabled():
    return getattr(settings,'DEVICE_SESSION_SURVEY_ENABLED',False)


def eligible_operators(branch_id):
    titles = configured_operator_titles()
    if not branch_id or not titles:
        return User.objects.none()
    active = User.objects.filter(is_active=True, profile__is_active=True,
                                 profile__branch_id=branch_id, profile__role='employee')
    # Evaluate only the branch-scoped active employees. Return a re-filtered
    # queryset so the existing POST lookup cannot select unrelated accounts.
    matching_titles = {
        job_title for job_title in active.values_list('profile__job_title', flat=True).distinct()
        if job_title and _normalize_title(job_title) in titles
    }
    return active.filter(profile__job_title__in=matching_titles).order_by('first_name','last_name','pk')


def _valid_phone(phone):
    phone=normalize_lead_phone(phone)
    return phone if len(phone)==11 and phone.startswith('09') and phone.isascii() and phone.isdigit() else None


def owner_phone(booking):
    """Authoritative booking contacts must all agree; explicit links cannot override."""
    # Do not let an explicit request link supersede a differing patient or appointment.
    contacts=[]
    if booking.patient_id:contacts.append(_valid_phone(booking.patient.phone))
    if booking.appointment_id:contacts.append(_valid_phone(booking.appointment.phone))
    if not contacts or None in contacts or len(set(contacts))!=1:return None
    if booking.appointment_id and booking.appointment.branch_id!=booking.branch_id:return None
    phone=contacts[0]
    links=CustomerServiceRequest.objects.filter(device_session_id=booking.pk)
    if links.exclude(kind='device',member__phone=phone,branch_id=booking.branch_id).exists():return None
    return phone


def validate_snapshot(survey, booking):
    return bool(survey.voided_at is None and booking.status=='completed'
        and booking.operator_id==survey.operator_id and booking.branch_id==survey.branch_id
        and owner_phone(booking)==survey.owner_phone
        and (survey.member_id is None or survey.member.phone==survey.owner_phone))


def record_transition(booking, previous_status):
    """Call only from the locked Staff transition, in the same DB transaction."""
    if previous_status=='completed' and booking.status!='completed':
        # Always void an existing fact, even if the feature flag was later disabled.
        DeviceSessionSurvey.objects.filter(booking=booking,voided_at__isnull=True).update(
            voided_at=timezone.now(),void_reason='reopened')
        return
    if not enabled() or previous_status=='completed' or booking.status!='completed' or not booking.operator_id:return
    if not User.objects.filter(pk=booking.operator_id,is_active=True,profile__is_active=True,profile__branch_id=booking.branch_id).exists():return
    phone=owner_phone(booking)
    if not phone:return
    member_id=CustomerPortalMember.objects.filter(phone=phone).values_list('pk',flat=True).first()
    DeviceSessionSurvey.objects.get_or_create(booking=booking,defaults={
        'member_id':member_id,'owner_phone':phone,'operator_id':booking.operator_id,'branch_id':booking.branch_id,'completed_at':timezone.now(),
    })


def _potentially_current(qs):
    return qs.filter(voided_at__isnull=True,booking__status='completed',booking__operator_id=F('operator_id'),
                     booking__branch_id=F('branch_id'))


def owned_surveys(member):
    return DeviceSessionSurvey.objects.filter(owner_phone=member.phone).filter(Q(member=member)|Q(member__isnull=True))


def member_surveys(member):
    if not enabled():return []
    surveys=_potentially_current(owned_surveys(member)).select_related(
        'booking__appointment','booking__patient','booking__device','booking__plan_item','branch','member')
    return [s for s in surveys if validate_snapshot(s,s.booking)]


def candidate_amount_toman(survey):
    """Read-only payroll candidate, not an instruction or authoritative salary."""
    if not enabled():return 0
    current=DeviceSessionSurvey.objects.select_related('member','booking__appointment','booking__patient').filter(pk=survey.pk).first()
    if current is None or not validate_snapshot(current,current.booking):return 0
    if current.score is None:return 0
    return survey_toman(timezone.localtime(current.completed_at).date(),current.score)


def branch_day_summary(bookings, *, include_candidate=False):
    """Manager-only caller supplies authorized branch/day bookings. No client identity."""
    if not enabled():return None
    ids=[b.pk for b in bookings]
    rows={}
    missing=sum(1 for b in bookings if b.status=='completed' and not b.operator_id)
    surveys=_potentially_current(DeviceSessionSurvey.objects.filter(booking_id__in=ids)).select_related(
        'operator','booking__appointment','booking__patient','member')
    for s in surveys:
        if not validate_snapshot(s,s.booking):continue
        row=rows.setdefault(s.operator_id,{'operator':s.operator.get_full_name() or s.operator.username,
            'rated':0,'unanswered':0})
        if include_candidate:row.setdefault('candidate_toman',0)
        if s.score is None:row['unanswered']+=1
        else:
            row['rated']+=1
            if include_candidate:
                value=survey_toman(timezone.localtime(s.completed_at).date(),s.score)
                row['candidate_toman']=None if row['candidate_toman'] is None or value is None else row['candidate_toman']+value
    return {'operators':list(rows.values()),'missing_operator':missing}
