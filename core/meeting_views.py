from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When, F
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .meeting_forms import (
    MeetingActionFormSet, MeetingActionManageForm, MeetingActionProgressForm,
    MeetingMinuteForm, MeetingStepForm,
)
from .models import (
    AuditLog, MeetingActionItem, MeetingActionStep, MeetingActionUpdate,
    MeetingMinute, StaffNotification, Task,
)


MEETING_MANAGER_ROLES=('admin','internal_manager')


def role_of(user):
    return getattr(getattr(user,'profile',None),'role','employee')



def _meeting_light_ux(request):
    """Use the simpler manager workspace only for the opted-in account."""
    profile=getattr(request.user,'profile',None)
    return role_of(request.user)=='internal_manager' and getattr(profile,'preferred_theme','default')=='light'


def _meeting_template(request,name):
    return 'core/meetings/light/%s.html'%name if _meeting_light_ux(request) else 'core/meetings/%s.html'%name


def _pagination_query(request):
    query=request.GET.copy()
    query.pop('page',None)
    return query.urlencode()


def _light_meeting_form(form):
    # Native checkboxes keep participants visible and work without a custom modal.
    field=form.fields['attendees']
    field.widget=forms.CheckboxSelectMultiple()
    field.widget.choices=field.choices
    form.fields['summary'].widget.attrs['rows']=3


def _light_meeting_archive(request):
    today=timezone.localdate()
    overdue=Q(action_items__due_date__lt=today)&~Q(action_items__status='done')
    qs=MeetingMinute.objects.select_related('created_by').annotate(
        action_count=Count('action_items',distinct=True),
        done_count=Count('action_items',filter=Q(action_items__status='done'),distinct=True),
        overdue_count=Count('action_items',filter=overdue,distinct=True),
        awaiting_count=Count('action_items',filter=Q(action_items__status='awaiting_approval'),distinct=True),
        attendee_count=Count('attendees',distinct=True),
    )
    status=request.GET.get('status','all')
    if status not in ('all','open','closed','attention'):
        status='all'
    q=request.GET.get('q','').strip()[:120]
    if q:
        qs=qs.filter(Q(title__icontains=q)|Q(location__icontains=q))
    if status=='attention':
        qs=qs.filter(Q(overdue_count__gt=0)|Q(awaiting_count__gt=0))
    elif status in ('open','closed'):
        qs=qs.filter(status=status)
    page=Paginator(qs.order_by('-meeting_date','-created_at','-pk'),20).get_page(request.GET.get('page'))
    return render(request,_meeting_template(request,'list'),{
        'meetings':page,'page_obj':page,'selected_status':status,'q':q,
        'pagination_query':_pagination_query(request),
    })


def _light_meeting_dashboard(request):
    today=timezone.localdate()
    overdue=Q(due_date__lt=today)&~Q(status='done')
    qs=MeetingActionItem.objects.all()
    counts=qs.aggregate(
        open=Count('pk',filter=~Q(status='done')),
        awaiting=Count('pk',filter=Q(status='awaiting_approval')),
        overdue=Count('pk',filter=overdue),
        doing=Count('pk',filter=Q(status='doing')),
        done=Count('pk',filter=Q(status='done')),
    )
    status=request.GET.get('status','attention')
    if status not in ('all','open','attention','overdue',*dict(MeetingActionItem.STATUS)):
        status='attention'
    q=request.GET.get('q','').strip()[:120]
    owner=request.GET.get('owner','')
    if not owner.isdecimal() or len(owner)>10:
        owner=''
    if owner:
        qs=qs.filter(assigned_to_id=int(owner))
    if q:
        qs=qs.filter(Q(title__icontains=q)|Q(meeting__title__icontains=q))
    if status=='attention':
        qs=qs.filter(overdue|Q(status__in=('awaiting_approval','blocked')))
    elif status=='overdue':
        qs=qs.filter(overdue)
    elif status=='open':
        qs=qs.exclude(status='done')
    elif status in dict(MeetingActionItem.STATUS):
        qs=qs.filter(status=status)
    qs=qs.select_related('meeting','assigned_to').prefetch_related('steps').annotate(
        queue_rank=Case(When(status='awaiting_approval',then=Value(0)),When(overdue,then=Value(1)),When(status='blocked',then=Value(2)),When(status='done',then=Value(4)),default=Value(3),output_field=IntegerField()),
        priority_rank=Case(When(priority='urgent',then=Value(0)),When(priority='high',then=Value(1)),default=Value(2),output_field=IntegerField()),
    ).order_by('queue_rank','priority_rank',F('due_date').asc(nulls_last=True),'pk')
    page=Paginator(qs,25).get_page(request.GET.get('page'))
    owners=User.objects.filter(assigned_meeting_actions__isnull=False).distinct().order_by('first_name','last_name','pk')
    owner_rows=MeetingActionItem.objects.values('assigned_to_id','assigned_to__first_name','assigned_to__last_name').annotate(
        total=Count('pk'),done=Count('pk',filter=Q(status='done')),
        overdue=Count('pk',filter=overdue),awaiting=Count('pk',filter=Q(status='awaiting_approval')),
    ).order_by('-overdue','-awaiting','assigned_to__first_name','assigned_to_id')
    return render(request,_meeting_template(request,'dashboard'),{
        'actions':page,'page_obj':page,'counts':counts,'selected_status':status,
        'owners':owners,'owner_rows':owner_rows,'selected_owner':owner,'q':q,'pagination_query':_pagination_query(request),
        'today':today,
    })


def meeting_manager_required(view):
    @wraps(view)
    @login_required
    def wrapped(request,*args,**kwargs):
        if role_of(request.user) not in MEETING_MANAGER_ROLES:
            messages.error(request,'این بخش فقط برای مدیر سیستم و مدیر داخلی فعال است.')
            return redirect('dashboard')
        return view(request,*args,**kwargs)
    return wrapped


def _audit(request,action,obj,summary,metadata=None):
    forwarded=request.META.get('HTTP_X_FORWARDED_FOR','')
    ip=(forwarded.split(',')[0].strip() if forwarded else request.META.get('REMOTE_ADDR')) or None
    AuditLog.objects.create(
        actor=request.user,action=action,path=request.path,method=request.method,
        object_type=obj.__class__.__name__,object_id=str(obj.pk),summary=summary[:250],
        metadata=metadata or {},ip_address=ip,
    )


def _task_status(action_status):
    return {'todo':'todo','doing':'doing','blocked':'doing','awaiting_approval':'doing','done':'done'}[action_status]


def _sync_task(action,created_by=None):
    priority='high' if action.priority in ('high','urgent') else 'normal'
    description=f'مصوبه جلسه «{action.meeting.title}»'
    if action.description: description+=f'\n\n{action.description}'
    if action.task_id:
        task=action.task
        task.title=f'[مصوبه] {action.title}'
        task.description=description
        task.assigned_to=action.assigned_to
        task.due_date=action.due_date
        task.priority=priority
        task.status=_task_status(action.status)
        task.save()
    else:
        task=Task.objects.create(
            title=f'[مصوبه] {action.title}',description=description,assigned_to=action.assigned_to,
            created_by=created_by or action.meeting.created_by,due_date=action.due_date,
            priority=priority,status=_task_status(action.status),
        )
        action.task=task
        action.save(update_fields=['task'])
    return task


def _notify_assignee(action,kind='assigned'):
    title='مصوبه جدید به شما واگذار شد' if kind=='assigned' else 'مصوبه شما به‌روزرسانی شد'
    StaffNotification.objects.create(
        user=action.assigned_to,title=title,
        message=f'«{action.title}» از جلسه «{action.meeting.title}» — وضعیت: {action.get_status_display()}',
        notification_type='meeting_action',related_date=action.due_date or timezone.localdate(),
    )


@meeting_manager_required
def meeting_minute_create(request):
    form=MeetingMinuteForm(request.POST or None)
    action_forms=MeetingActionFormSet(
        request.POST or None,queryset=MeetingActionItem.objects.none(),prefix='actions',
    )
    if request.method=='POST' and form.is_valid() and action_forms.is_valid():
        with transaction.atomic():
            meeting=form.save(commit=False)
            meeting.created_by=request.user
            meeting.save()
            form.save_m2m()
            created=[]
            for action_form in action_forms:
                if not action_form.cleaned_data or not action_form.cleaned_data.get('title'): continue
                action=action_form.save(commit=False)
                action.meeting=meeting
                action.save()
                _sync_task(action,request.user)
                _notify_assignee(action)
                created.append(action)
            _audit(request,'meeting_minute_create',meeting,f'ثبت صورت‌جلسه با {len(created)} مصوبه',{
                'action_count':len(created),'attendee_ids':list(meeting.attendees.values_list('id',flat=True)),
            })
        messages.success(request,'صورت‌جلسه ثبت شد و مصوبات در «کارهای من» مسئولان قرار گرفت.')
        return redirect('meeting_minute_detail',pk=meeting.pk)
    if _meeting_light_ux(request):
        _light_meeting_form(form)
    return render(request,_meeting_template(request,'form'),{'form':form,'action_forms':action_forms})


@meeting_manager_required
def meeting_minute_list(request):
    if _meeting_light_ux(request): return _light_meeting_archive(request)
    qs=MeetingMinute.objects.select_related('created_by').prefetch_related(
        'attendees','action_items__steps','action_items__assigned_to',
    ).annotate(
        action_count=Count('action_items',distinct=True),
        done_count=Count('action_items',filter=Q(action_items__status='done'),distinct=True),
    )
    status=request.GET.get('status','')
    if status in ('open','closed'): qs=qs.filter(status=status)
    return render(request,'core/meetings/list.html',{'meetings':qs,'selected_status':status})


@meeting_manager_required
def meeting_minute_detail(request,pk):
    meeting=get_object_or_404(
        MeetingMinute.objects.select_related('created_by').prefetch_related(
            'attendees','action_items__assigned_to__profile','action_items__steps',
            'action_items__updates__user',
        ),pk=pk,
    )
    if request.method=='POST' and request.POST.get('action')=='toggle_close':
        meeting.status='closed' if meeting.status=='open' else 'open'
        meeting.closed_at=timezone.now() if meeting.status=='closed' else None
        meeting.save(update_fields=['status','closed_at','updated_at'])
        _audit(request,'meeting_minute_status',meeting,f'وضعیت جلسه به {meeting.get_status_display()} تغییر کرد')
        messages.success(request,'وضعیت صورت‌جلسه به‌روزرسانی شد.')
        return redirect('meeting_minute_detail',pk=meeting.pk)
    if not _meeting_light_ux(request):
        return render(request,_meeting_template(request,'detail'),{'meeting':meeting})
    actions=list(meeting.action_items.all())
    actions.sort(key=lambda a:(a.status!='awaiting_approval',not a.is_overdue,a.status=='done',a.due_date or timezone.localdate(),a.pk))
    return render(request,_meeting_template(request,'detail'),{'meeting':meeting,'actions':actions,
        'done_count':sum(a.status=='done' for a in actions),'overdue_count':sum(a.is_overdue for a in actions),
        'awaiting_count':sum(a.status=='awaiting_approval' for a in actions)})


@meeting_manager_required
def meeting_dashboard(request):
    if _meeting_light_ux(request): return _light_meeting_dashboard(request)
    actions=list(MeetingActionItem.objects.select_related(
        'meeting','assigned_to','assigned_to__profile',
    ).prefetch_related('steps'))
    selected=request.GET.get('status','all')
    today=timezone.localdate()
    counts={
        'open':sum(a.status!='done' for a in actions),
        'doing':sum(a.status=='doing' for a in actions),
        'awaiting':sum(a.status=='awaiting_approval' for a in actions),
        'overdue':sum(a.is_overdue for a in actions),
        'done':sum(a.status=='done' for a in actions),
    }
    total=len(actions)
    overall=round(sum(a.progress_percent for a in actions)/total) if total else 0
    owner_map={}
    for action in actions:
        row=owner_map.setdefault(action.assigned_to_id,{
            'user':action.assigned_to,'actions':[],'count':0,'progress':0,
        })
        row['actions'].append(action); row['count']+=1
    owners=[]
    for row in owner_map.values():
        row['progress']=round(sum(a.progress_percent for a in row['actions'])/row['count'])
        owners.append(row)
    owners.sort(key=lambda x:(x['progress'],-x['count']))
    visible=actions
    if selected=='overdue': visible=[a for a in actions if a.is_overdue]
    elif selected in dict(MeetingActionItem.STATUS): visible=[a for a in actions if a.status==selected]
    visible.sort(key=lambda a:(not a.is_overdue,a.status,a.due_date or today,a.id))
    return render(request,'core/meetings/dashboard.html',{
        'actions':visible[:100],'counts':counts,'owners':owners[:8],
        'overall_progress':overall,'selected_status':selected,'today':today,
    })


@login_required
def meeting_action_update(request,pk):
    action=get_object_or_404(
        MeetingActionItem.objects.select_related('meeting','assigned_to','task').prefetch_related('steps','updates__user'),pk=pk,
    )
    manager=role_of(request.user) in MEETING_MANAGER_ROLES
    if not manager and action.assigned_to_id!=request.user.id:
        messages.error(request,'این مصوبه به شما واگذار نشده است.')
        return redirect('task_list')
    progress_form=MeetingActionProgressForm(
        request.POST or None,manager=manager,initial={'status':action.status},prefix='progress',
    )
    manage_form=MeetingActionManageForm(request.POST or None,instance=action,prefix='manage') if manager else None
    if request.method=='POST' and request.POST.get('action')=='progress' and progress_form.is_valid():
        before=action.status
        action.status=progress_form.cleaned_data['status']
        note=progress_form.cleaned_data['note'].strip()
        if action.status=='done':
            action.approved_by=request.user; action.approved_at=timezone.now()
        elif before=='done':
            action.approved_by=None; action.approved_at=None
        if note: action.completion_note=note
        action.save()
        MeetingActionUpdate.objects.create(
            action=action,user=request.user,previous_status=before,new_status=action.status,note=note,
        )
        _sync_task(action,request.user)
        if manager and request.user.id!=action.assigned_to_id: _notify_assignee(action,'updated')
        _audit(request,'meeting_action_status',action,f'وضعیت مصوبه از {before} به {action.status}',{'note':note[:300]})
        messages.success(request,'پیشرفت مصوبه ثبت شد.')
        return redirect('meeting_action_update',pk=action.pk)
    if request.method=='POST' and request.POST.get('action')=='manage' and manager and manage_form.is_valid():
        old_assignee=action.assigned_to_id
        action=manage_form.save()
        _sync_task(action,request.user)
        if old_assignee!=action.assigned_to_id: _notify_assignee(action)
        _audit(request,'meeting_action_manage',action,'مسئول، مهلت یا اولویت مصوبه ویرایش شد')
        messages.success(request,'اطلاعات اجرایی مصوبه به‌روزرسانی شد.')
        return redirect('meeting_action_update',pk=action.pk)
    return render(request,_meeting_template(request,'action_update'),{
        'action_item':action,'progress_form':progress_form,'manage_form':manage_form,
        'step_form':MeetingStepForm(),'is_meeting_manager':manager,
    })


@login_required
def meeting_step_add(request,pk):
    action=get_object_or_404(MeetingActionItem,pk=pk)
    manager=role_of(request.user) in MEETING_MANAGER_ROLES
    if request.method!='POST' or (not manager and action.assigned_to_id!=request.user.id):
        messages.error(request,'دسترسی مجاز نیست.')
        return redirect('task_list')
    form=MeetingStepForm(request.POST)
    if form.is_valid():
        MeetingActionStep.objects.create(
            action=action,title=form.cleaned_data['title'],sort_order=action.steps.count(),
        )
        messages.success(request,'مرحله جدید اضافه شد.')
    return redirect('meeting_action_update',pk=action.pk)


@login_required
def meeting_step_toggle(request,pk):
    step=get_object_or_404(MeetingActionStep.objects.select_related('action'),pk=pk)
    manager=role_of(request.user) in MEETING_MANAGER_ROLES
    if request.method!='POST' or (not manager and step.action.assigned_to_id!=request.user.id):
        messages.error(request,'دسترسی مجاز نیست.')
        return redirect('task_list')
    step.is_done=not step.is_done
    step.completed_by=request.user if step.is_done else None
    step.completed_at=timezone.now() if step.is_done else None
    step.save(update_fields=['is_done','completed_by','completed_at'])
    _audit(request,'meeting_step_toggle',step,f'مرحله {"انجام شد" if step.is_done else "باز شد"}')
    return redirect('meeting_action_update',pk=step.action_id)
