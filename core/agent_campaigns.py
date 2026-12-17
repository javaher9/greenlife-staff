"""Staff creates a tagged link to the existing public consultation form."""
import re
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .all_leads_views import management_required

TAG = 'https://greenlifeclinics.com/?utm_source=gl_office&utm_campaign='
CODE = re.compile(r'[a-z][a-z0-9-]{2,35}')


def campaign_url(code):
    return settings.PUBLIC_BASE_URL + reverse('website_public_lead') + '?' + urlencode({'page': TAG + code})


@never_cache
@require_GET
@management_required
def campaign(request):
    code = request.GET.get('code', '')
    if not CODE.fullmatch(code):
        return JsonResponse({'error': 'invalid campaign code'}, status=400)
    link = campaign_url(code)
    if request.GET.get('format') == 'png':
        import qrcode
        response = HttpResponse(content_type='image/png')
        response['Content-Disposition'] = f'inline; filename="GreenLife-{code}.png"'
        qrcode.make(link, box_size=16, border=4).save(response, format='PNG')
        return response
    return JsonResponse({'link': link, 'code': code})
