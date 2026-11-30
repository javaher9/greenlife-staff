"""Unlisted demonstration of the invitation journey with fictional answers."""
from django.conf import settings
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_safe

from .forms import GeneralIntakeForm, WeightIntakeForm


def _screen(request, template, **context):
    response = render(request, template, {'demo_mode': True, **context})
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


def _phone_url(request):
    general = request.GET.get('form') == 'general'
    return reverse('intake_preview_phone') + ('?form=general' if general else '')


@never_cache
@require_safe
def welcome(request):
    return _screen(request, 'intake/welcome.html', start_url=_phone_url(request))


@never_cache
@ensure_csrf_cookie
@csrf_protect
@require_http_methods(['GET', 'POST'])
def phone(request):
    if request.method == 'POST':
        return redirect('intake_general_preview' if request.GET.get('form') == 'general' else 'intake_weight_preview')
    return _screen(request, 'intake/phone.html', start_url=_phone_url(request), entered='۰۹۰۰۰۰۰۰۰۰۰')


@never_cache
@ensure_csrf_cookie
@csrf_protect
@require_http_methods(['GET', 'POST'])
def questions(request, general=False):
    form_class = GeneralIntakeForm if general else WeightIntakeForm
    form = form_class(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        return redirect('intake_preview_complete')
    return _screen(request, 'intake/form.html' if general else 'intake/weight_form.html', form=form)


@never_cache
@require_safe
def complete(request):
    return _screen(request, 'intake/finished.html', me_url=settings.GREENLIFE_ME_URL)
