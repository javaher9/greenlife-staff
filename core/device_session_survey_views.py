from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponse
from django.shortcuts import get_object_or_404,redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from django.urls import reverse
from .customer_portal_views import _member
from .device_session_survey import enabled, validate_snapshot, owned_surveys
from .models import DeviceSessionBooking, DeviceSessionSurvey

@never_cache
@require_POST
@csrf_protect
def submit_device_session_survey(request,pk):
    member=_member(request)
    if not member:return HttpResponse(status=401)
    if not enabled():raise Http404()
    raw=request.POST.get('score','')
    if raw not in {'1','2','3','4','5'}:return HttpResponseBadRequest('امتیاز معتبر نیست.')
    score=int(raw)
    # Lock booking first, exactly as the staff completion/reopen path does.
    with transaction.atomic():
        booking_id=get_object_or_404(owned_surveys(member),pk=pk).booking_id
        booking=get_object_or_404(DeviceSessionBooking.objects.select_for_update(of=('self',)).select_related('patient','appointment'),pk=booking_id)
        survey=get_object_or_404(owned_surveys(member).select_for_update(),pk=pk,booking=booking)
        if not validate_snapshot(survey,booking):raise Http404()
        if survey.score is not None and survey.score!=score:
            return HttpResponse('امتیاز این جلسه قبلاً ثبت شده است.',status=409)
        if survey.score is None:
            survey.score=score;survey.submitted_at=timezone.now();survey.member=member
            survey.save(update_fields=['score','submitted_at','member'])
    return redirect(reverse('customer_appointments')+'#device-surveys')
