"""Read-only links to source-of-truth records for the private executive notebook.

No bank identifiers, patient data, payroll edits, or copied meeting tasks.
A closed payroll snapshot is not evidence of payment; unknown is not zero.
"""
from collections import defaultdict
from datetime import date, timedelta
from django.db.models import Count, F, Q, Sum
from django.urls import reverse
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .meeting_views import MEETING_MANAGER_ROLES
from .models import ExecutiveFutureIdea, MeetingActionItem, MeetingMinute, ManagementEvent, PayrollSnapshot
from payments.models import PaymentRequest

TABS=(('today','امروز'),('tasks','کارها و تفویض'),('meetings','جلسات و مصوبات'),('payments','پرداخت‌ها'),('salary','حقوق پرسنل'),('calendar','تقویم'),('ideas','ایده‌خانه'),('notes','یادداشت‌های من'))
MONTHS=('فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند')
WEEK=('شنبه','یکشنبه','دوشنبه','سه‌شنبه','چهارشنبه','پنجشنبه','جمعه')

def money(value):
    if value is None:return None
    return f'{value:,.1f}' if value!=int(value) else f'{int(value):,}'

def month_bounds(d):
    y,m,_=gregorian_to_jalali(d.year,d.month,d.day)
    start=date(*jalali_to_gregorian(y,m,1))
    yy,mm=(y+1,1) if m==12 else (y,m+1)
    end=date(*jalali_to_gregorian(yy,mm,1))-timedelta(days=1)
    return y,m,start,end

def selected_date(raw,today):
    try:
        d=date.fromisoformat(raw)
        if 1900<=d.year<=2200: return d
    except (TypeError,ValueError):
        pass
    return today

def office_context(request, today, own_tasks, delegated):
    """This function is called only inside the authenticated owner-only view."""
    user,query=request.user,request.GET
    from .family_benefits import can_view_payroll
    payroll_allowed=can_view_payroll(user)
    tabs=tuple(t for t in TABS if t[0]!='salary' or payroll_allowed)
    tab=query.get('tab','today')
    if tab not in dict(tabs):tab='today'
    day=selected_date(query.get('day'),today)
    jy,jm,start,end=month_bounds(day)
    week_end=today+timedelta(days=6)
    def date_scope(field):
        return Q(**{field+"__range":(start,end)}) | Q(**{field+"__range":(today,week_end)})
    role=getattr(getattr(user,'profile',None),'role','employee')
    can_meet=role in MEETING_MANAGER_ROLES
    can_manage_calendar=role in ('admin','manager','internal_manager')
    pending=PaymentRequest.objects.filter(state='pending')
    approved=PaymentRequest.objects.filter(state='approved')
    paid=PaymentRequest.objects.filter(state='paid')
    def totals(qs):
        a=qs.aggregate(n=Count('pk'),total=Sum('amount_toman'))
        return {'count':a['n'],'amount':money(a['total'] or 0)}
    payment_totals={'pending':totals(pending),'approved':totals(approved)}
    # Paid only with clear actual paid_date in selected month, not payroll-specific.
    payment_totals['paid']=totals(paid.filter(paid_at__date__range=(start,end)))
    payment_rows=[]
    if tab=='payments':
        for state,qs in (('pending',pending),('approved',approved)):
            rows=qs.order_by(F('due_date').asc(nulls_last=True),'created_at','pk').values('pk','recipient_name','description','amount_toman','due_date','assigned_to__first_name','assigned_to__last_name')[:40]
            for r in rows:
                r['state']=state;r['amount_label']=money(r['amount_toman'])
                payment_rows.append(r)
    meeting_rows=[];open_actions=[]
    if can_meet:
        meeting_rows=list(MeetingMinute.objects.annotate(total=Count('action_items',distinct=True),
             complete=Count('action_items',filter=Q(action_items__status='done'),distinct=True))
             .order_by('-meeting_date','-pk').values('pk','title','meeting_date','start_time','status','total','complete')[:(20 if tab=='meetings' else 3)])
        for r in meeting_rows:
            r['remaining']=r['total']-r['complete']
            r['progress']=round(r['complete']*100/r['total']) if r['total'] else 0
        open_actions=list(MeetingActionItem.objects.exclude(status='done').order_by(F('due_date').asc(nulls_last=True),'pk')
                          .values('pk','title','meeting__title','assigned_to__first_name','assigned_to__last_name','due_date','status')[:(30 if tab in ('meetings','tasks') else 3)])
    # Only closed snapshots for the CURRENT month; no inference from generic expense records.
    py,pm,pstart,_=month_bounds(today)
    snapshots=PayrollSnapshot.objects.filter(month_start=pstart) if payroll_allowed else PayrollSnapshot.objects.none()
    salary_agg=snapshots.aggregate(total=Sum('net_salary_toman'),n=Count('pk'))
    payroll={'month':f'{MONTHS[pm-1]} {py}','closed':bool(salary_agg['n']),
             'count':salary_agg['n'],'net':money(salary_agg['total']),
             'paid':None,'remaining':None,'branch_rows':[],'people':[]}
    if tab=='salary' and payroll['closed']:
        payroll['branch_rows']=[{'branch':r['profile__branch__name'] or 'بدون شعبه','net':money(r['total']),'count':r['n']}
           for r in snapshots.values('profile__branch__name').annotate(total=Sum('net_salary_toman'),n=Count('pk')).order_by('profile__branch__name')]
        payroll['people']=[{'name':(' '.join([r['profile__user__first_name'],r['profile__user__last_name']])).strip() or r['profile__user__username'],'net':money(r['net_salary_toman'])}
           for r in snapshots.order_by('profile__branch__name','profile__user__last_name').values('profile__user__first_name','profile__user__last_name','profile__user__username','net_salary_toman')[:100]]
    # Reuse the exact creative-ideas authorization and referral workflow.
    from .creative_ideas_views import can_manage, can_refer_to_meeting, _management_queryset
    can_ideas=can_manage(user)
    staff_ideas=[]
    if tab=='ideas' and can_ideas:
        staff_ideas=list(_management_queryset(request).exclude(status__in=('closed','implemented'))
                 .order_by('-created_at','-pk')[:30])
    future_ideas=list(ExecutiveFutureIdea.objects.filter(owner=user,kind='idea').select_related('converted_task')[:50]) if tab=='ideas' else []
    notes=list(ExecutiveFutureIdea.objects.filter(owner=user,kind='note').select_related('converted_task')[:50]) if tab=='notes' else []
    event_map=defaultdict(list)
    def add(d,kind,title,url,detail='',when=None):
        if d and (start<=d<=end or today<=d<=week_end):
            event_map[d].append({'kind':kind,'title':title,'url':url,'detail':detail,'time':when.strftime('%H:%M') if when else ''})
    for t in list(own_tasks)+list(delegated):
        add(t.due_date,'overdue' if t.due_date and t.due_date<today else 'task',t.title,reverse('executive_workspace')+'?tab=tasks', 'کار شخصی' if t.assigned_to_id==user.id else 'کار واگذارشده')
    for p in PaymentRequest.objects.filter(date_scope('due_date'),state__in=('pending','approved')).values('pk','recipient_name','due_date','amount_toman','state'):
        add(p['due_date'],'payment',p['recipient_name'] or f"درخواست پرداخت {p['pk']}",reverse('payments_admin')+(f"#approval-{p['pk']}" if p['state']=='pending' else ''),money(p['amount_toman'])+' تومان')
    if can_meet:
        for m in MeetingMinute.objects.filter(date_scope('meeting_date')).values('pk','title','meeting_date','start_time'):
            add(m['meeting_date'],'meeting',m['title'],reverse('meeting_minute_detail',args=[m['pk']]),'صورت‌جلسه',m['start_time'])
        for a in MeetingActionItem.objects.exclude(status='done').filter(date_scope('due_date')).values('pk','title','due_date'):
            add(a['due_date'],'overdue' if a['due_date']<today else 'task',a['title'],reverse('meeting_action_update',args=[a['pk']]),'مصوبه جلسه')
    if can_manage_calendar:
        # Only the executive's own calendar entries, not all employee shifts/birthdays.
        for e in ManagementEvent.objects.filter(date_scope('date'),created_by=user).values('title','event_type','date','time'):
            add(e['date'],'meeting' if e['event_type']=='meeting' else 'task',e['title'],reverse('management_calendar'),'رویداد مدیریتی',e['time'])
    def day_cell(d):
        y,m,jd=gregorian_to_jalali(d.year,d.month,d.day)
        return {'day':jd,'week':WEEK[(d.weekday()+2)%7],'iso':d.isoformat(),'selected':d==day,'today':d==today,
                'kinds':sorted({e['kind'] for e in event_map[d]}),'count':len(event_map[d])}
    days=[None]*((start.weekday()+2)%7)+[day_cell(start+timedelta(days=n)) for n in range((end-start).days+1)]
    days.extend([None]*((-len(days))%7))
    week=[day_cell(today+timedelta(days=i)) for i in range(7)]
    dashboard={}
    if can_meet and tab=='meetings':
        from .office_meeting_dashboard import meeting_dashboard_context
        dashboard=meeting_dashboard_context(request,today)
    return {**dashboard,'office_tab':tab,'office_tabs':tabs,'office_payroll_allowed':payroll_allowed,'can_meet':can_meet,'can_manage_calendar':can_manage_calendar,
            'office_meetings':meeting_rows,'office_meeting_actions':open_actions,'office_salary':payroll,
            'office_payment_totals':payment_totals,'office_payment_rows':payment_rows,
            'office_month_label':f'{MONTHS[jm-1]} {jy}','office_month_days':days,'office_week':week,
            'office_selected_day':day,'office_day_events':sorted(event_map[day],key=lambda x:(x['time'] or '99:99',x['kind'],x['title'])),
            'office_staff_ideas':staff_ideas,'office_future_ideas':future_ideas,'office_private_notes':notes,'office_can_ideas':can_ideas,'office_can_refer_ideas':can_refer_to_meeting(user),
            'office_prev_month':(start-timedelta(days=1)).isoformat(),'office_next_month':(end+timedelta(days=1)).isoformat()}
