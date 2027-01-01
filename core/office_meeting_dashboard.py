"""Read-only executive notebook projection; source records remain in minutes."""
from django.db.models import Max, Prefetch
from .models import MeetingMinute, MeetingActionItem

FILTERS=(('priority','اولویت پیگیری'),('overdue','عقب‌افتاده'),('blocked','متوقف'),('no_due','بدون مهلت'),('done','انجام‌شده'))
TERMINAL=('done','cancelled')

def meeting_dashboard_context(request, today):
    selected=request.GET.get('meeting_filter','priority')
    if selected not in dict(FILTERS): selected='priority'
    actions=MeetingActionItem.objects.select_related('assigned_to','assigned_to__profile').annotate(office_latest_report=Max('updates__created_at')).prefetch_related('steps')
    meetings=MeetingMinute.objects.order_by('-meeting_date','-pk').prefetch_related('attendees',Prefetch('action_items',queryset=actions))
    active=[]; archive=[]; rows=[]
    counts={'open':0,'done':0,'overdue':0,'cancelled':0}
    for meeting in meetings:
        total=done=overdue=cancelled=open_count=0; progress=[]
        for item in meeting.action_items.all():
            terminal=item.status in TERMINAL
            due_overdue=bool(not terminal and item.due_date and item.due_date<today)
            item.office_overdue=due_overdue
            item.office_progress=item.progress_percent
            total+=1; done+=item.status=='done'; cancelled+=item.status=='cancelled'; open_count+=not terminal; overdue+=due_overdue
            if item.status!='cancelled':progress.append(item.office_progress)
            person=item.assigned_to
            item.office_name=person.get_full_name().strip() or 'نام ثبت نشده'
            item.office_avatar=getattr(getattr(person,'profile',None),'avatar',None)
            item.office_updated=max(item.updated_at,item.office_latest_report) if item.office_latest_report else item.updated_at
            item.office_meeting=meeting
            rows.append(item)
        counts['open']+=open_count;counts['done']+=done;counts['overdue']+=overdue;counts['cancelled']+=cancelled
        meeting.office_total=total;meeting.office_done=done;meeting.office_open=open_count;meeting.office_overdue=overdue;meeting.office_cancelled=cancelled
        meeting.office_progress=round(sum(progress)/len(progress)) if progress else 0
        meeting.office_attendee_count=len(meeting.attendees.all())
        # Never hide unresolved items simply because a meeting was marked closed.
        (archive if meeting.status=='closed' and not open_count else active).append(meeting)
    active.sort(key=lambda m:(not m.office_overdue,not m.office_open,-m.meeting_date.toordinal(),-m.pk))
    if selected=='done': rows=[a for a in rows if a.status=='done']
    else:
        rows=[a for a in rows if a.status not in TERMINAL]
        if selected=='overdue':rows=[a for a in rows if a.office_overdue]
        elif selected=='blocked':rows=[a for a in rows if a.status=='blocked']
        elif selected=='no_due':rows=[a for a in rows if not a.due_date]
    priority={'urgent':0,'high':1,'normal':2}
    rows.sort(key=lambda a:(not a.office_overdue,a.status!='blocked',priority.get(a.priority,3),a.due_date is None,a.due_date or today,a.pk))
    if selected=='done':rows.sort(key=lambda a:(a.office_updated,a.pk),reverse=True)
    return {'office_meeting_filters':FILTERS,'office_meeting_filter':selected,'office_meeting_counts':counts,
            'office_focus_actions':rows[:3],'office_more_actions':rows[3:],'office_active_meetings':active,
            'office_archived_meetings':archive,'office_archive_preview':archive[:2],'office_archive_more':archive[2:]}
