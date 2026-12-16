"""Executive franchise pipeline. A status change records an action, never sends one."""
import json
from datetime import timedelta

from django import forms
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .all_leads_views import management_required
from .models import Branch, FranchiseProspect
from .views import _is_executive_user


STAGES = ('new', 'qualified', 'approved', 'contacted', 'replied', 'negotiation', 'meeting', 'won', 'closed')
CITIES = ('اهواز', 'شیراز', 'مشهد', 'تبریز', 'رشت', 'یزد', 'کرمان', 'کرمانشاه', 'قم',
          'ساری', 'بندرعباس', 'بوشهر', 'همدان', 'اراک', 'قزوین', 'گرگان', 'زنجان',
          'سنندج', 'اردبیل', 'خرم‌آباد', 'کاشان', 'بابل', 'لاهیجان', 'کیش')


def eligible_cities():
    # Branch names can include a neighborhood or a branch number.
    def compact(text):
        return ''.join(text.replace('ي', 'ی').replace('ك', 'ک').replace('‌', '').split())

    names = [compact(name) for name in Branch.objects.filter(is_active=True).values_list('name', flat=True)]
    return [city for city in CITIES if not any(compact(city) in name for name in names)]


def room_summary(now):
    prospects = FranchiseProspect.objects.filter(city__in=eligible_cities())
    stats = prospects.aggregate(
        total=Count('pk'), waiting=Count('pk', filter=Q(stage='qualified')),
        due=Count('pk', filter=Q(follow_up__lte=now.date())),
        last=Max('created_at'),
    )
    latest = stats.pop('last')
    stats['recent'] = bool(latest and latest >= now - timedelta(hours=36))
    return stats


class ProspectForm(forms.Form):
    name = forms.CharField(max_length=150)
    city = forms.CharField(max_length=60)
    phone = forms.RegexField(r'^0[1-9][0-9]{9}\Z', max_length=11)
    area = forms.CharField(max_length=150, required=False)
    topic = forms.CharField(max_length=200)
    question = forms.CharField(max_length=400)
    plan = forms.ChoiceField(choices=[(p, p) for p in ('Pro', 'Signature', 'Flagship', 'Network')])
    fit = forms.ChoiceField(choices=[(p, p) for p in ('combined', 'body', 'weight', 'diet', 'skin')])
    source = forms.URLField(max_length=1500, assume_scheme='https')
    map = forms.URLField(max_length=1500, required=False, assume_scheme='https')
    fee = forms.IntegerField(min_value=1, max_value=1000000, required=False)
    months = forms.IntegerField(min_value=1, max_value=120, required=False)
    draft = forms.CharField(max_length=1200)
    checked = forms.DateField(input_formats=['%Y-%m-%d'])

    def clean(self):
        values = super().clean()
        for key in ('source', 'map'):
            url = values.get(key)
            if url and not url.startswith('https://'):
                self.add_error(key, 'نشانی منبع باید امن باشد.')
        if values.get('checked') and values['checked'] > timezone.localdate():
            self.add_error('checked', 'تاریخ بررسی در آینده است.')
        return values


def import_batch(rows, cities):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError('هر بار یک تا صد مرکز را وارد کنید.')
    records = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not all(isinstance(v, str) for v in row.values()):
            raise ValueError(f'ساختار ردیف {index} معتبر نیست.')
        form = ProspectForm(row)
        if not form.is_valid():
            raise ValueError(f'ردیف {index} را بررسی کنید • ' + '، '.join(form.errors))
        fields = form.cleaned_data
        city = fields.pop('city')
        if city not in cities:
            raise ValueError(f'ردیف {index} خارج از شهرهای هدف است.')
        fields['checked'] = fields['checked'].isoformat()
        records.append(FranchiseProspect(
            city=city, name=fields.pop('name'), phone=fields.pop('phone'), research=fields,
        ))
    # Both natural keys are unique in the database, including concurrent imports.
    with transaction.atomic():
        added = 0
        for record in sorted(records, key=lambda p: p.phone):
            try:
                with transaction.atomic():
                    record.save(force_insert=True)
            except IntegrityError:
                if not FranchiseProspect.objects.filter(
                    Q(phone=record.phone) | Q(city=record.city, name=record.name)
                ).exists():
                    raise
            else:
                added += 1
    return JsonResponse({'added': added, 'skipped': len(rows) - added})


class ProgressForm(forms.Form):
    id = forms.IntegerField(min_value=1)
    version = forms.IntegerField(min_value=0)
    stage = forms.ChoiceField(choices=[(s, s) for s in STAGES])
    follow_up = forms.DateField(required=False, input_formats=['%Y-%m-%d'])
    note = forms.CharField(max_length=1200, required=False)


@transaction.atomic
def save_progress(payload, cities, user):
    form = ProgressForm(payload)
    if not form.is_valid():
        raise ValueError('مرحله، تاریخ یا یادداشت معتبر نیست.')
    fields = form.cleaned_data
    record = FranchiseProspect.objects.select_for_update().filter(
        pk=fields['id'], city__in=cities,
    ).first()
    if not record or record.version != fields['version']:
        return JsonResponse({'error': 'پرونده تغییر کرده است. صفحه را دوباره باز کنید.'}, status=409)
    stage = fields['stage']
    if stage in ('contacted', 'replied', 'negotiation', 'meeting', 'won'):
        if record.stage not in ('approved', 'contacted', 'replied', 'negotiation', 'meeting', 'won'):
            raise ValueError('ابتدا پیش‌نویس را جداگانه تأیید کنید.')
    if stage == 'approved' and record.stage not in ('qualified', 'approved'):
        raise ValueError('ابتدا تناسب مرکز را تأیید کنید.')
    if stage in ('won', 'closed'):
        fields['follow_up'] = None
    if stage != record.stage and stage in ('meeting', 'won', 'closed') and not fields['note']:
        raise ValueError('نتیجه جلسه، مشخصات قرارداد یا دلیل توقف را ثبت کنید.')
    if record.stage == stage and record.follow_up == fields['follow_up'] and not fields['note']:
        raise ValueError('مرحله یا تاریخ را تغییر دهید یا یادداشت بنویسید.')
    record.stage = stage
    record.follow_up = fields['follow_up']
    record.version += 1
    record.save(update_fields=['version', 'stage', 'follow_up'])
    record.events.create(actor=user, stage=stage, note=fields['note'], follow_up=record.follow_up)
    return JsonResponse({'ok': True})


def serialize(record):
    return {
        **record.research, 'name': record.name, 'phone': record.phone, 'city': record.city,
        'id': record.pk, 'stage': record.stage, 'version': record.version,
        'follow_up': record.follow_up, 'created': timezone.localdate(record.created_at),
        'events': [
            {'stage': event.stage, 'note': event.note, 'day': timezone.localdate(event.created_at),
             'follow_up': event.follow_up}
            for event in record.events.all()
        ],
    }


@never_cache
@require_http_methods(['GET', 'POST'])
@management_required
def board(request):
    if not _is_executive_user(request.user):
        raise PermissionDenied
    cities = eligible_cities()
    if request.method == 'POST':
        if request.content_type != 'application/json' or len(request.body) > 900000:
            return JsonResponse({'error': 'نوع یا اندازه فایل معتبر نیست.'}, status=400)
        try:
            payload = json.loads(request.body)
            if not isinstance(payload, dict):
                raise ValueError('ساختار ورودی معتبر نیست.')
            if payload.get('action') == 'import':
                return import_batch(payload.get('rows'), cities)
            if payload.get('action') == 'update':
                return save_progress(payload, cities, request.user)
            raise ValueError('عملیات معتبر نیست.')
        except (json.JSONDecodeError, UnicodeError, RecursionError):
            return JsonResponse({'error': 'ساختار فایل معتبر نیست.'}, status=400)
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
    prospects = FranchiseProspect.objects.filter(city__in=cities).prefetch_related('events')
    return render(request, 'core/franchise_board.html', {
        'records': [serialize(record) for record in prospects],
    })
