"""Evergreen recruitment intake. Public writes never edit an existing candidate."""
import io
import re
from datetime import date, timedelta
from django import forms
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, Http404
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_GET, require_POST
from PIL import Image, ImageOps
from core.models import Branch, Country
from .forms import normalize_phone
from .models import Candidate, TalentIntake, TalentInterest, TalentReviewEvent, TALENT_ROLES, TALENT_STATUSES
from .permissions import can_manage

CHANNELS = [('website','سایت'), ('instagram','اینستاگرام'), ('divar','دیوار'),
            ('linkedin','لینکدین'), ('jobinja','جابینجا'), ('jobvision','جاب‌ویژن'),
            ('irantalent','ایران‌تلنت'), ('telegram','تلگرام')]
IG_PAGES = {'greenlifeclinics':'گرین‌لایف', 'drjavaherian':'دکتر جواهریان'}

def public_branches():
    return Branch.objects.filter(is_active=True,country__code='IR',country__is_active=True).order_by('name')

class GeneralForm(forms.Form):
    name = forms.CharField(label='نام و نام خانوادگی',max_length=160)
    phone = forms.CharField(label='شماره موبایل',max_length=40,widget=forms.TextInput(attrs={'inputmode':'tel','dir':'ltr','autocomplete':'tel'}))
    roles = forms.MultipleChoiceField(label='سمت‌های مورد علاقه (چند انتخاب مجاز است)',choices=TALENT_ROLES,widget=forms.CheckboxSelectMultiple)
    other_role = forms.CharField(label='اگر سمت دیگری انتخاب کردید، نام آن',max_length=160,required=False)
    branches = forms.ModelMultipleChoiceField(label='شعب مورد علاقه',queryset=Branch.objects.none(),required=False,widget=forms.CheckboxSelectMultiple)
    any_branch = forms.BooleanField(label='محدودیتی برای شعبه ندارم',required=False)
    city = forms.CharField(label='شهر محل سکونت',max_length=120,required=False)
    intro = forms.CharField(label='معرفی کوتاه و سابقه کار',max_length=5000,required=False,widget=forms.Textarea(attrs={'rows':4}))
    age = forms.IntegerField(label='سن (اختیاری)',min_value=1,max_value=120,required=False)
    salary = forms.IntegerField(label='حقوق پیشنهادی به تومان (اختیاری)',min_value=0,max_value=10**12,required=False)
    resume = forms.FileField(label='رزومه PDF (اختیاری، تا ۵ مگابایت)',required=False,widget=forms.ClearableFileInput(attrs={'accept':'application/pdf,.pdf'}))
    photo = forms.FileField(label='عکس (اختیاری، JPG یا PNG تا ۲ مگابایت)',required=False,widget=forms.ClearableFileInput(attrs={'accept':'image/jpeg,image/png'}))
    consent = forms.BooleanField(label='با نگهداری اطلاعات برای بررسی استخدام و تماس همکاری در آینده موافقم.')

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['branches'].queryset = public_branches()

    def clean_phone(self):
        value = normalize_phone(self.cleaned_data['phone'],'IR')
        if not re.fullmatch(r'\+989[0-9]{9}',value):
            raise forms.ValidationError('شماره موبایل معتبر ایران را وارد کنید.')
        return value

    def clean_resume(self):
        upload = self.cleaned_data.get('resume')
        if not upload: return None
        if upload.size > 5*1024*1024 or not upload.name.lower().endswith('.pdf'):
            raise forms.ValidationError('رزومه باید PDF و حداکثر ۵ مگابایت باشد.')
        data = upload.read()
        # Delivery is attachment-only. Reject obviously malformed or non-PDF inputs.
        if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-4096:]:
            raise forms.ValidationError('رزومه PDF معتبر نیست.')
        return data

    def clean_photo(self):
        upload = self.cleaned_data.get('photo')
        if not upload: return None
        if upload.size > 2*1024*1024:
            raise forms.ValidationError('حداکثر حجم عکس ۲ مگابایت است.')
        try:
            with Image.open(upload) as original:
                if original.format not in {'JPEG','PNG'} or original.width*original.height > 4_000_000:
                    raise ValueError('invalid photo')
                original.load()
                image = ImageOps.exif_transpose(original).convert('RGB')
                image.thumbnail((900,900))
                output = io.BytesIO()
                image.save(output,format='JPEG',quality=83)
                return output.getvalue()
        except (OSError,ValueError,Image.DecompressionBombError):
            raise forms.ValidationError('عکس JPG یا PNG معتبر انتخاب کنید.')

    def clean(self):
        data = super().clean()
        if 'other' in data.get('roles',[]) and not data.get('other_role'):
            self.add_error('other_role','سمت دیگر را مشخص کنید.')
        if not data.get('any_branch') and not data.get('branches'):
            self.add_error('branches','حداقل یک شعبه یا گزینه بدون محدودیت را انتخاب کنید.')
        return data


def referral(request):
    source = request.GET.get('utm_source','website').lower()
    if source not in dict(CHANNELS): source = 'website'
    detail = request.GET.get('utm_content','').lower() if source == 'instagram' else ''
    return source,detail if detail in IG_PAGES else ''


@transaction.atomic
def save_general(data,source,detail,country):
    # Unique country/phone constraint serializes get_or_create races. Existing
    # identity or data is never overwritten by an unverified internet request.
    candidate,created = Candidate.objects.get_or_create(country=country,phone=data['phone'],
        defaults={'name':data['name']})
    candidate = Candidate.objects.select_for_update().get(pk=candidate.pk)
    if not created and ' '.join(candidate.name.split()) != ' '.join(data['name'].split()):
        return False
    if TalentIntake.objects.filter(candidate=candidate).exists():
        return False
    intake = TalentIntake.objects.create(candidate=candidate,other_role=data['other_role'] if 'other' in data['roles'] else '',
        city=data['city'],intro=data['intro'],age=data['age'],requested_salary=data['salary'],
        any_branch=data['any_branch'],resume_data=data['resume'],photo_data=data['photo'],
        source=source,source_detail=detail,consent_at=timezone.now())
    intake.branches.set(data['branches'])
    TalentInterest.objects.bulk_create([TalentInterest(intake=intake,role=r) for r in data['roles']])
    return True


@never_cache
@csrf_protect
@require_http_methods(['GET','POST'])
def general(request):
    from .careers import publications
    source,detail = referral(request)
    country = Country.objects.filter(code='IR',is_active=True).first()
    if request.method == 'POST':
        if not country: return HttpResponse('ثبت درخواست موقتاً در دسترس نیست.',status=503)
        key = salted_hmac('general-careers',request.META.get('REMOTE_ADDR','')).hexdigest()
        cache.add(key,0,600)
        if cache.incr(key)>30: return HttpResponse('کمی بعد دوباره تلاش کنید.',status=429)
    form = GeneralForm(request.POST or None,request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        save_general(form.cleaned_data,source,detail,country)
        # Same response for conflict, duplicate or new; no phone-existence oracle.
        return render(request,'recruitment/talent_public.html',{'done':True})
    ads = publications().values('pk','title','body') if country else []
    return render(request,'recruitment/talent_public.html',{'form':form,'ads':ads,'available':bool(country),'source':source,'detail':detail})


def scoped_intakes(request):
    if not can_manage(request.user): raise PermissionDenied
    qs = TalentIntake.objects.select_related('candidate').defer('resume_data','photo_data','candidate__resume_data','candidate__resume_text')
    if getattr(request,'country_scope_code','') == 'ALL': return qs
    country = getattr(request,'country_scope',None)
    return qs.filter(candidate__country=country) if country else qs.none()


def date_bounds(params):
    # Tehran-local reporting day and Persian calendar month; custom Jalali
    # strings converted through the application's existing date utilities.
    from core.jalali import gregorian_to_jalali,jalali_to_gregorian
    today=timezone.localdate()
    mode=params.get('period','')
    if mode=='today': return today,today
    if mode=='month':
        y,m,_=gregorian_to_jalali(today.year,today.month,today.day)
        y2,m2=(y+1,1) if m==12 else (y,m+1)
        return date(*jalali_to_gregorian(y,m,1)),date(*jalali_to_gregorian(y2,m2,1))-timedelta(days=1)
    if mode=='range':
        def parse(value):
            if not value:return None
            value=value.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
            if not re.fullmatch(r'1[34]\d{2}/\d{1,2}/\d{1,2}',value): raise ValueError
            y,m,d=map(int,value.split('/'))
            g=date(*jalali_to_gregorian(y,m,d))
            if tuple(gregorian_to_jalali(g.year,g.month,g.day))!=(y,m,d):raise ValueError
            return g
        start,end=parse(params.get('date_from','')),parse(params.get('date_to',''))
        if start and end and start>end:raise ValueError
        return start,end
    return None,None


@never_cache
@ensure_csrf_cookie
@require_GET
def bank(request):
    base=scoped_intakes(request)
    qs=base
    q=request.GET.get('q','').strip()[:160]
    if q: qs=qs.filter(Q(candidate__name__icontains=q)|Q(candidate__phone__icontains=q))
    role=request.GET.get('role','')
    if role in dict(TALENT_ROLES):qs=qs.filter(interests__role=role)
    branch=request.GET.get('branch','')
    if branch=='any':qs=qs.filter(any_branch=True)
    elif branch.isdigit():qs=qs.filter(branches__id=int(branch))
    source=request.GET.get('source','')
    if source in dict(CHANNELS):qs=qs.filter(source=source)
    page_source=request.GET.get('page_source','')
    if page_source in IG_PAGES:qs=qs.filter(source='instagram',source_detail=page_source)
    status=request.GET.get('status','')
    if status in dict(TALENT_STATUSES):qs=qs.filter(status=status)
    filter_error=False
    try:
        start,end=date_bounds(request.GET)
        if start:qs=qs.filter(created_at__date__gte=start)
        if end:qs=qs.filter(created_at__date__lte=end)
    except (TypeError,ValueError,OverflowError):
        qs=qs.none()
        filter_error=True
    qs=qs.distinct().prefetch_related('interests','branches').order_by('-created_at','-id')
    page=Paginator(qs,25).get_page(request.GET.get('page'))
    query=request.GET.copy();query.pop('page',None)
    branches=public_branches()
    if getattr(request,'country_scope_code','')!='ALL':
        branches=branches.filter(country=getattr(request,'country_scope',None))
    return render(request,'recruitment/talent_bank.html',{'page':page,'query':query.urlencode(),
        'total':base.count(),'new_count':base.filter(status='new').count(),'roles':TALENT_ROLES,
        'statuses':TALENT_STATUSES,'channels':CHANNELS,'branches':branches,'filter':request.GET,
        'filter_error':filter_error,'ig_url':'https://app.greenlifeclinics.com/careers/?utm_source=instagram&utm_content=greenlifeclinics',
        'doctor_ig_url':'https://app.greenlifeclinics.com/careers/?utm_source=instagram&utm_content=drjavaherian'})


@never_cache
@require_GET
def detail(request,pk):
    intake=get_object_or_404(scoped_intakes(request).prefetch_related('interests','branches'),pk=pk)
    return render(request,'recruitment/talent_detail.html',{'intake':intake,'statuses':TALENT_STATUSES,'has_resume':TalentIntake.objects.filter(pk=pk,resume_data__isnull=False).exists(),'has_photo':TalentIntake.objects.filter(pk=pk,photo_data__isnull=False).exists()})


@never_cache
@csrf_protect
@require_POST
@transaction.atomic
def update_status(request,pk):
    intake=get_object_or_404(scoped_intakes(request).select_for_update(of=('self',)),pk=pk)
    status=request.POST.get('status')
    if status not in dict(TALENT_STATUSES):return HttpResponse('وضعیت معتبر نیست.',status=400)
    if status!=intake.status:
        TalentReviewEvent.objects.create(intake=intake,actor=request.user,before=intake.status,after=status)
        intake.status=status
        intake.save(update_fields=['status','updated_at'])
    return redirect('recruitment:talent_detail',pk=pk)


@never_cache
@require_GET
def document(request,pk,kind):
    if kind not in {'resume','photo'}:raise Http404
    intake=get_object_or_404(scoped_intakes(request),pk=pk)
    data=getattr(intake,kind+'_data')
    if not data:raise Http404
    content_type,fname=('application/pdf','candidate-resume.pdf') if kind=='resume' else ('image/jpeg','candidate-photo.jpg')
    response=HttpResponse(bytes(data),content_type=content_type)
    response['Content-Disposition']=f'attachment; filename="{fname}"'
    response['X-Content-Type-Options']='nosniff'
    response['Cache-Control']='private, no-store'
    return response
