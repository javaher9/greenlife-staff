from inbound import views as inbound_views
from . import me_members_views
from . import me_diet_views, me_meal_monitor
from . import me_nutrition_views
from . import me_sync_views
from . import lead_contact_views, all_leads_views, follow_up_views
from .website_article_report import website_article_report
from . import call_plaque_views
from django.urls import path, re_path
from . import views
from . import executive_finance_hub_views, call_center_group_analysis_views, flower_attribution_views, doctor_attribution_views, call_center_display_views
from . import skin_care_views
from . import management_alert_views
from . import action_center_views
from . import camp_views
from . import monthly_staff_network_views
from . import referral_views, private_event_views
from . import referral_admin_views
from . import referral_tree_views
from . import meeting_views
from . import internal_manager_office_views
from . import appointment_views
from . import message_views
from . import sms_views
from . import marketing_sms_views
from . import bulk_sms_views
from . import bulk_sms_automation_views
from . import sms_interest_views
from . import sms_center_views
from . import task_management_views
from . import lead_command_views
from . import lead_management_views
from . import doctor_views
from . import independent_treatment_views
from . import treatment_content_views
from . import diet_companion_views
from . import diet_daily_views
from . import diet_excel_sample_previews
from . import me_desk_views
from . import intake_views, me_visit_views, device_session_survey_views
from . import customer_portal_views
from . import diet_template_views
from . import payroll_views, family_benefit_views, lipolytic_session_views
from . import device_booking_views
from . import consultant_expense_views
from . import body_progress_views
from . import scan_station_views
from . import patient_360_views, patient_360_search
from . import phone_center_views, server_health_views, phone_assistant_desk_views
from . import assistant_queue_views, phone_call_metrics, phone_control_views, phone_ratings
from . import phone_voice_samples
from . import live_status_views
from . import quality_command_views
from . import lead_freshness_views
from . import call_center_deposit_views
from . import sales_target_views
from .mcp import mcp_endpoint
from .finance_readonly_api import finance_totals_readonly
from . import animated_agents, instagram_room_receipt, franchise_views, agent_office, agent_campaigns, agent_acquisition

from . import creative_ideas_views

urlpatterns = [
    path("management/phone-center/inbound/", inbound_views.desk, name="inbound_desk"),
    path("api/private/phone-center/shatel/", inbound_views.feeder, name="shatel_feeder"),
    path("management/my-office/", internal_manager_office_views.office, name="internal_manager_office"),
    path("creative-ideas/", creative_ideas_views.submit, name="creative_idea_submit"),
    path("management/creative-ideas/", creative_ideas_views.inbox, name="creative_ideas_inbox"),
    path("management/creative-ideas/<int:pk>/review/", creative_ideas_views.review, name="creative_idea_review"),
    path("management/creative-ideas/<int:pk>/refer/", creative_ideas_views.refer_to_meeting, name="creative_idea_refer"),
    path('api/integrations/instagram-room-status/', instagram_room_receipt.ingest, name='instagram_room_receipt'),
    path('website/agents/<slug:key>/', agent_acquisition.landing, name='agent_landing'),
    path('call-center/priorities/', agent_office.priorities, name='agent_priorities'),
    path('management/animated-agents/campaign/', agent_campaigns.campaign, name='agent_campaign'),
    path('management/animated-agents/office/', agent_office.office, name='agent_office'),
    path('management/animated-agents/', animated_agents.room, name='animated_agents'),
    path('management/animated-agents/franchise/', franchise_views.board, name='franchise_board'),
    path("management/phone-center/", phone_center_views.phone_center, name="phone_center"),
    path("management/phone-center/assistants/", phone_assistant_desk_views.assistant_desk, name="phone_assistant_desk"),
    path("management/phone-center/assistants/recording/<int:pk>/", phone_assistant_desk_views.assistant_recording, name="phone_assistant_recording"),
    path("management/phone-center/assistants/call-recording/<int:pk>/", phone_assistant_desk_views.assistant_event_recording, name="phone_assistant_call_recording"),
    path("management/phone-center/assistants/call/<int:pk>/", phone_assistant_desk_views.assistant_call_detail, name="phone_assistant_call_detail"),
    path("management/phone-center/assistants/content/", phone_assistant_desk_views.assistant_content_library, name="phone_assistant_content_library"),
    path("api/private/phone-center/knowledge/", phone_assistant_desk_views.assistant_knowledge_read, name="phone_assistant_knowledge"),
    path("api/private/phone-center/unanswered/", phone_assistant_desk_views.assistant_unanswered_capture, name="phone_assistant_unanswered_capture"),
    path("api/private/phone-center/assistant-status/", phone_assistant_desk_views.assistant_heartbeat, name="phone_assistant_heartbeat"),
    path("management/phone-center/sample/<slug:assistant>/", phone_voice_samples.play_sample, name="phone_voice_sample"),
    path("api/private/phone-center/sample/<slug:assistant>/install/", phone_voice_samples.install_sample, name="phone_voice_sample_install"),
    path("management/phone-center/follow-ups/", phone_center_views.phone_center_follow_ups, name="phone_center_follow_ups"),
    path("management/phone-center/control/", phone_control_views.phone_control, name="phone_center_control"),
    path("management/phone-center/control/live/", phone_control_views.phone_control_live, name="phone_center_live"),
    path("management/phone-center/assistant-queue/", assistant_queue_views.assistant_queue, name="phone_assistant_queue"),
    path("api/private/phone-center/ratings/", phone_ratings.ingest_rating, name="phone_center_ingest_rating"),
    path("api/private/phone-center/metrics/", phone_call_metrics.ingest_metric, name="phone_center_ingest_metric"),
    path("greenlife-me/members/", me_members_views.dashboard, name="me_members"),
    path("greenlife-me/members/<int:pk>/", me_members_views.detail, name="me_member_detail"),
    path("customer/me/messages/", me_members_views.inbox, name="me_member_inbox"),
    path("customer/me/connect/", me_sync_views.connect, name="me_connect"),
    re_path(r"^customer/me/(?P<module>home|diet|visit|visits)/connect/?$", me_sync_views.connect, name="me_connect_section"),
    re_path(r"^customer/me/resume/(?P<module>[a-z]{1,32})/?$", me_sync_views.connect, name="me_connect_resume"),
    path("customer/me/state/", me_sync_views.state),
    path("customer/me/visits/", me_visit_views.visits, name="me_visits"),
    path("customer/me/diet/", me_diet_views.diet, name="me_diet"),
    path("customer/me/nutrition/", me_nutrition_views.nutrition, name="me_nutrition"),
    path("customer/me/logout/", me_sync_views.logout),
path('call-center/follow-ups/',follow_up_views.call_center_follow_up_agenda,name='call_center_follow_up_agenda'),
path('lead-management/follow-ups/',follow_up_views.management_follow_up_agenda,name='management_follow_up_agenda'),
path('management/all-leads/',all_leads_views.all_leads,name='management_all_leads'),
path('management/website-articles/',website_article_report,name='management_website_articles'),
path('management/all-leads/data/',all_leads_views.all_leads_data,name='management_all_leads_data'),
path('management/all-leads/comparison/',all_leads_views.all_leads_comparison,name='management_all_leads_comparison'),
path('api/leads/last-arrival/',lead_freshness_views.live_last_lead,name='live_last_lead'),
path('skin-care/',skin_care_views.skin_care_home,name='skin_care_home'),
path('finance/executive/',executive_finance_hub_views.executive_finance_hub,name='executive_finance_hub'),
path('finance/flower/mine/',flower_attribution_views.my_unassigned_income,name='my_unassigned_income'),
path('finance/doctor/mine/',doctor_attribution_views.doctor_attribution_mine,name='doctor_attribution_mine'),
path('finance/doctor/<int:pk>/',doctor_attribution_views.doctor_attribution,name='doctor_attribution'),
path('finance/flower/<int:pk>/',flower_attribution_views.flower_attribution,name='flower_attribution'),
path('finance/flower/<int:pk>/inline/',flower_attribution_views.flower_attribution_inline,name='flower_attribution_inline'),
path('call-center/deposits/new/',call_center_deposit_views.call_center_deposit_entry,name='call_center_deposit_entry'),
path('sales-targets/',sales_target_views.sales_targets_dashboard,name='sales_targets_dashboard'),
path('my-sales-targets/',sales_target_views.my_sales_targets,name='my_sales_targets'),
path('customer/diets/',diet_companion_views.customer_diets,name='customer_diets'),
path('customer/diets/<int:pk>/',diet_companion_views.customer_diet,name='customer_diet'),
path('customer/diets/<int:pk>/log/',diet_companion_views.customer_diet_log,name='customer_diet_log'),
path('treatment-content/<int:item_id>/companion/',diet_companion_views.companion_preview,name='diet_companion_preview'),
path('scan/',scan_station_views.scan_station,name='scan_station'),
path('scan/progress-photos/',body_progress_views.upload_progress_photos,name='body_progress_photo_upload'),
path('customer/body/',body_progress_views.customer_body,name='customer_body'),
path('customer/body/photo/<uuid:public_id>/',body_progress_views.customer_body_photo,name='customer_body_photo'),
path('alerts/',management_alert_views.alert_center,name='management_alert_center'),
path('api/alerts/management/',management_alert_views.alert_center_api,name='management_alert_api'),
path('customer/intake/photo/<uuid:public_id>/',intake_views.intake_photo,name='customer_intake_photo'),
path('customer/login/',customer_portal_views.customer_login,name='customer_login'),
path('customer/logout/',customer_portal_views.customer_logout,name='customer_logout'),
path('customer/club/',customer_portal_views.customer_club,name='customer_club'),
path('customer/appointments/',me_visit_views.customer_appointments,name='customer_appointments'),
path('customer/device-surveys/<int:pk>/rate/',device_session_survey_views.submit_device_session_survey,name='customer_device_survey'),
path('customer/invite/<str:code>/',customer_portal_views.customer_join,name='customer_join'),
path('customer/request/<str:kind>/',customer_portal_views.customer_request,name='customer_request'),
path('staff/customer-requests/',customer_portal_views.staff_customer_requests,name='staff_customer_requests'),
path('staff/customer-requests/<int:pk>/action/',customer_portal_views.staff_customer_request_action,name='staff_customer_request_action'),
path('staff/customer-club/',customer_portal_views.staff_customer_club,name='staff_customer_club'),
path('doctor/content/',treatment_content_views.treatment_content_browse,name='treatment_content_browse'),
path('treatment-content/<int:item_id>/template/',diet_template_views.diet_template_preview,name='diet_template_preview'),
path('treatment-content/<int:item_id>/daily/',diet_daily_views.diet_daily_preview,name='diet_daily_preview'),
path('treatment-content/<int:item_id>/preview/',treatment_content_views.treatment_content_preview,name='treatment_content_preview'),
path('settings/treatment-content/',treatment_content_views.treatment_content_library,name='treatment_content_library'),
path('settings/treatment-content/excel-samples/<int:legacy_id>/',diet_excel_sample_previews.excel_diet_sample_preview,name='excel_diet_sample_preview'),
path('settings/treatment-content/<int:item_id>/',treatment_content_views.treatment_content_manage,name='treatment_content_manage'),
path('quality-center/',quality_command_views.quality_command_center,name='quality_command_center'),
path('quality-center/data/',quality_command_views.quality_command_data,name='quality_command_data'),
path('api/staff-live-status/',live_status_views.staff_live_status_api,name='staff_live_status_api'),
path('api/staff-live-status/sms/',live_status_views.staff_live_quick_sms,name='staff_live_quick_sms'),
path('workspace/language/',views.language_switch,name='language_switch'),
path('workspace/country/',views.country_switch,name='country_switch'),
path('settings/device-capacity/',device_booking_views.device_capacity_settings,name='device_capacity_settings'),
path('device-bookings/',device_booking_views.device_booking_schedule,name='device_booking_schedule'),
path('patients/search/',patient_360_search.patient_360_search,name='patient_360_search'),
path('patients/<int:pk>/',patient_360_views.patient_360,name='patient_360'),
path('patients/<int:pk>/sms/',patient_360_views.patient_360_send_sms,name='patient_360_send_sms'),
path('patients/<int:pk>/photo/',patient_360_views.patient_360_photo,name='patient_360_photo'),
path('patients/<int:pk>/rating/',patient_360_views.patient_360_rating,name='patient_360_rating'),
path('patients/<int:pk>/follow-up/<int:task_id>/complete/',patient_360_views.patient_360_followup_complete,name='patient_360_followup_complete'),
path('patients/from-appointment/<int:appointment_id>/quick/',patient_360_views.patient_360_quick_from_appointment,name='patient_360_quick_from_appointment'),
path('patients/from-appointment/<int:appointment_id>/',patient_360_views.patient_360_from_appointment,name='patient_360_from_appointment'),
path('patients/from-lead/<int:lead_id>/',patient_360_views.patient_360_from_lead,name='patient_360_from_lead'),
path('consultant/expenses/',consultant_expense_views.consultant_expense_entry,name='consultant_expense_entry'),
path('device-bookings/<int:pk>/cancel/',device_booking_views.device_booking_cancel,name='device_booking_cancel'),
path('device-bookings/<int:pk>/status/<str:status>/',device_booking_views.device_booking_status,name='device_booking_status'),
path('lead-management/attention/assign/',lead_management_views.lead_attention_bulk_action,name='lead_attention_bulk_action'),path('lead-management/<int:pk>/reassign/',lead_management_views.lead_reassign_operator,name='lead_reassign_operator'),path('lead-management/api/trend/',lead_management_views.lead_management_trend_data,name='lead_management_trend_data'),path('lead-command/',lead_command_views.lead_command_center,name='lead_command_center'),path('lead-command/api/live/',lead_command_views.lead_command_center_live,name='lead_command_center_live'),path('service-worker.js',views.service_worker,name='service_worker'),path('camp/',camp_views.camp_dashboard,name='camp_dashboard'),
path('independent-treatment/',independent_treatment_views.independent_treatment_home,name='independent_treatment_home'),
path('independent-treatment/<int:pk>/',independent_treatment_views.independent_treatment_detail,name='independent_treatment_detail'),
path('doctor/',doctor_views.doctor_dashboard,name='doctor_dashboard'),
path('api/doctor/actions/',doctor_views.doctor_action_api,name='doctor_action_api'),
path('payroll/',payroll_views.payroll_dashboard,name='payroll_dashboard'),
path('treatments/lipolytic/patient/<int:patient_id>/',lipolytic_session_views.patient_lipolytic_sessions,name='patient_lipolytic_sessions'),
path('treatments/lipolytic/visit/<int:appointment_id>/',lipolytic_session_views.lipolytic_sessions_from_visit,name='lipolytic_sessions_from_visit'),
path('treatments/lipolytic/review/',lipolytic_session_views.lipolytic_session_queue,name='lipolytic_session_queue'),
path('treatments/lipolytic/session/<int:pk>/action/',lipolytic_session_views.lipolytic_session_action,name='lipolytic_session_action'),

path('staff/meal-monitor/',me_meal_monitor.monitor,name='me_meal_monitor'),
path('call-center/greenlife-me/',me_desk_views.workspace,name='me_desk'),
path('call-center/greenlife-me/<int:pk>/',me_desk_views.detail,name='me_desk_detail'),
path('call-center/greenlife-me/<int:pk>/followup/',me_desk_views.followup,name='me_desk_followup'),
path('call-center/display/',call_center_display_views.display,name='call_center_display'),
path('call-center/display/data/',call_center_display_views.display_data,name='call_center_display_data'),
path('call-center/display/message/',call_center_display_views.display_message,name='call_center_display_message'),
path('call-center/display/photo/<int:pk>/',call_center_display_views.display_photo,name='call_center_display_photo'),
path('management/call-center-display/',call_center_display_views.management_display,name='management_call_center_display'),
path('management/call-center-display/data/',call_center_display_views.management_display_data,name='management_call_center_display_data'),
path('management/call-center-display/message/',call_center_display_views.management_display_message,name='management_call_center_display_message'),
path('management/call-center-display/photo/<int:pk>/',call_center_display_views.management_display_photo,name='management_call_center_display_photo'),
path('call-center/',referral_views.call_center_dashboard,name='call_center_dashboard'),
path('call-center/groups/ai-analysis/',call_center_group_analysis_views.call_center_group_ai_analysis,name='call_center_group_ai_analysis'),
path('call-center/private-event/<slug:slug>/',private_event_views.private_call_center_event,name='private_call_center_event'),
path('call-center/groups/new/',referral_views.call_center_group_create,name='call_center_group_create'),path('call-center/quick-message/',referral_views.call_center_quick_message,name='call_center_quick_message'),path('call-center/notebook/',referral_views.call_center_notebook,name='call_center_notebook'),path('call-center/today-appointments/live/',referral_views.call_center_today_appointments_live,name='call_center_today_appointments_live'),
path('call-center/leads/new/',referral_views.call_center_lead_create,name='call_center_lead_create'),path('call-center/leads/direct/new/',referral_views.call_center_direct_lead_create,name='call_center_direct_lead_create'),
path('call-center/leads/<int:pk>/',referral_views.call_center_lead,name='call_center_lead'),
path('call-center/leads/<int:pk>/deposit/',call_center_deposit_views.call_center_lead_deposit,name='call_center_lead_deposit'),
path('call-center/leads/<int:pk>/phones/',lead_contact_views.lead_contacts,name='call_center_lead_contacts'),
path('call-center/leads/<int:pk>/call-plaque/',call_plaque_views.call_center_call_plaque,name='call_center_call_plaque'),
path('call-center/leads/<int:pk>/oneclick-pilot/',call_plaque_views.call_center_oneclick_pilot,name='call_center_oneclick_pilot'),
path('call-center/leads/<int:pk>/name/',referral_views.call_center_lead_name_update,name='call_center_lead_name_update'),
path('call-center/leads/<int:pk>/transfer/',referral_views.call_center_lead_transfer,name='call_center_lead_transfer'),
path('call-center/leads/<int:pk>/appointment/',appointment_views.call_center_appointment_create,name='call_center_appointment_create'),
path('call-center/leads/<int:pk>/appointment/slot/',appointment_views.call_center_appointment_slot_create,name='call_center_appointment_slot_create'),
path('appointments/',appointment_views.appointment_schedule,name='appointment_schedule'),
path('appointments/<int:pk>/edit/',appointment_views.appointment_edit,name='appointment_edit'),
path('appointments/availability/',appointment_views.appointment_availability,name='appointment_availability'),
path('appointments/new/',appointment_views.receptionist_appointment_create,name='receptionist_appointment_create'),
path('appointments/<int:pk>/status/<str:status>/',appointment_views.receptionist_appointment_status,name='receptionist_appointment_status'),
path('referrals/',referral_views.referral_dashboard,name='referral_dashboard'),
path('referrals/staff-monthly/',monthly_staff_network_views.monthly_staff_network_report,name='monthly_staff_network_report'),
path('referrals/supervision/',referral_views.referral_supervisor_dashboard,name='referral_supervisor_dashboard'),
path('referrals/guide/',referral_views.referral_guide,name='referral_guide'),
path('referrals/network/',referral_views.referral_network,name='referral_network'),
path('referrals/network/tree/',referral_tree_views.referral_tree_all,name='referral_tree_all'),
path('referrals/network/tree/<int:pk>/',referral_tree_views.referral_tree_person,name='referral_tree_person'),
path('referrals/network/new/',referral_views.referral_member_create,name='referral_member_create'),
path('referrals/network/<int:pk>/sms/',referral_views.referral_member_sms_resend,name='referral_member_sms_resend'),
path('referrals/network/<int:pk>/edit/',referral_views.referral_member_edit,name='referral_member_edit'),
path('referrals/network/<int:pk>/message/',referral_views.referral_member_custom_sms,name='referral_member_custom_sms'),
path('referrals/network/<int:pk>/delete/',referral_admin_views.referral_member_delete,name='referral_member_delete'),
path('referrals/leads/',referral_views.referral_lead_list,name='referral_lead_list'),
path('referrals/leads/new/',referral_views.referral_lead_create,name='referral_lead_create'),
path('referrals/leads/<int:pk>/manage/',referral_views.referral_lead_manage,name='referral_lead_manage'),
path('referrals/sales/',referral_views.referral_sales,name='referral_sales'),
path('referrals/sales/<int:lead_pk>/',referral_views.referral_sale_edit,name='referral_sale_edit'),
path('referrals/export/leads.csv',referral_views.referral_export_csv,name='referral_export_csv'),
path('referrals/export/crm.json',referral_views.referral_crm_export,name='referral_crm_export'),
path('lead/free/',referral_views.public_admin_qr_lead,name='public_admin_qr_lead'),path('beytoote/',referral_views.public_beytoote_lead,name='beytoote_public_lead'),path('aparat/',referral_views.public_aparat_lead,name='aparat_public_lead'),path('persian-beauty/',referral_views.public_persian_beauty_lead,name='persian_beauty_public_lead'),
path('r/<str:code>/',referral_views.public_referral_lead,name='public_referral_lead'),
path('r/<str:code>/qr/',referral_views.referral_qr,name='referral_qr'),
path('camp/purchases/',camp_views.purchase_list,name='camp_purchase_list'),
path('camp/purchases/new/',camp_views.purchase_create,name='camp_purchase_create'),
path('camp/purchases/<int:pk>/<str:action>/',camp_views.purchase_review,name='camp_purchase_review'),
path('camp/purchases/<int:pk>/invoice/',camp_views.invoice_create,name='camp_invoice_create'),
path('camp/inventory/',camp_views.inventory,name='camp_inventory'),
path('camp/inventory/new/',camp_views.inventory_item_create,name='camp_inventory_item_create'),
path('camp/inventory/<int:pk>/movement/',camp_views.inventory_movement,name='camp_inventory_movement'),
path('camp/workers/',camp_views.workers,name='camp_workers'),
path('camp/workers/new/',camp_views.worker_create,name='camp_worker_create'),
path('camp/workers/attendance/',camp_views.worker_attendance,name='camp_worker_attendance'),
path('camp/tasks/',camp_views.tasks,name='camp_tasks'),
path('camp/tasks/new/',camp_views.task_create,name='camp_task_create'),
path('camp/tasks/<int:pk>/<str:status>/',camp_views.task_toggle,name='camp_task_toggle'),
path('camp/projects/',camp_views.projects,name='camp_projects'),
path('camp/projects/new/',camp_views.project_create,name='camp_project_create'),
path('camp/food/',camp_views.food_plan,name='camp_food'),
path('camp/food/new/',camp_views.food_create,name='camp_food_create'),
path('camp/photos/',camp_views.photos,name='camp_photos'),
path('camp/photos/new/',camp_views.photo_create,name='camp_photo_create'),
path('camp/reports/',camp_views.reports,name='camp_reports'),
path('camp/commander/',camp_views.commander,name='camp_commander'),
path('camp/api/summary/',camp_views.camp_api_summary,name='camp_api_summary'),path('camp/demo/seed/',camp_views.seed_demo,name='camp_seed_demo'),path('ceo-score/',views.ceo_score_view,name='ceo_score'),path('trends/',views.trend_dashboard,name='trend_dashboard'),path('calendar/',views.management_calendar,name='management_calendar'),path('calendar/new/',views.management_event_add,name='management_event_add'),path('audit/',views.audit_log_view,name='audit_log'),path('api/ceo-score/',views.ceo_score_api,name='ceo_score_api'),path('brief/',views.morning_brief,name='morning_brief'),path('command/',views.command_center,name='command_center'),path('my-office/',views.executive_workspace,name='executive_workspace'),path('action-center/quick/',action_center_views.quick_action,name='action_center_quick_action'),path('action-center/',views.action_center,name='action_center'),path('employees/<int:pk>/360/',views.employee_360,name='employee_360'),path('employees/<int:pk>/action/',views.personnel_action_add,name='personnel_action_add'),path('actions/<int:pk>/ack/',views.personnel_action_ack,name='personnel_action_ack'),path('goals/',views.goals,name='goals'),path('goals/new/',views.goal_add,name='goal_add'),path('service-requests/',views.internal_requests,name='internal_requests'),path('service-requests/new/',views.internal_request_add,name='internal_request_add'),
path('messages/',message_views.internal_messages,name='internal_messages'),path('messages/updates/',message_views.internal_message_updates,name='internal_message_updates'),path('messages/live/',message_views.internal_message_live_widget,name='internal_message_live_widget'),
path('mcp/',mcp_endpoint,name='mcp_endpoint'),path('api/health/',views.health_check,name='health_check'),
path('server-health/',server_health_views.server_health_dashboard,name='server_health'),path('api/server-health/',server_health_views.server_health_api,name='server_health_api'),path('api/attendance/today/',views.attendance_api_today,name='attendance_api_today'),
path('api/management/attendance/summary/',views.management_attendance_summary_api,name='management_attendance_summary_api'),path('api/management/query/',views.management_query_api,name='management_query_api'),path('api/management/finance/summary/',views.management_finance_summary_api,name='management_finance_summary_api'),path('api/management/finance/totals-readonly/',finance_totals_readonly,name='finance_totals_readonly'),

path('api/management/employee/status/',views.management_employee_status_api,name='management_employee_status_api'),
path('today/',views.executive_today,name='executive_today'),path('live/',views.branch_live_dashboard,name='branch_live_dashboard'),path('api/live/',views.branch_live_api,name='branch_live_api'),path('api/alerts/run/',views.smart_alerts_run,name='smart_alerts_run'),
path('notifications/',views.notifications_list,name='notifications'),
path('shifts/',views.shift_list,name='shift_list'),path('shifts/today/',views.shift_today_bulk,name='shift_today_bulk'),path('shifts/new/',views.shift_create,name='shift_create'),path('shifts/assign/',views.shift_assign,name='shift_assign'),
path('attendance/corrections/',views.correction_list,name='correction_list'),path('attendance/corrections/new/',views.correction_create,name='correction_create'),path('attendance/corrections/<int:pk>/review/',views.correction_review,name='correction_review'),
path('kpi/automatic/',views.automatic_kpi_dashboard,name='automatic_kpi_dashboard'),
path('sms/send/',marketing_sms_views.marketing_sms_compose,name='marketing_sms_compose'),
path('sms/groups/',bulk_sms_views.bulk_sms_groups,name='bulk_sms_groups'),
path('api/sms/groups/counts/',bulk_sms_views.bulk_sms_group_counts_api,name='bulk_sms_group_counts_api'),
path('api/sms/groups/preview/',bulk_sms_views.bulk_sms_preview_api,name='bulk_sms_preview_api'),
path('api/sms/groups/campaign/',bulk_sms_views.bulk_sms_campaign_api,name='bulk_sms_campaign_api'),
path('api/sms/groups/campaigns/',bulk_sms_views.bulk_sms_campaigns_status_api,name='bulk_sms_campaigns_status_api'),
path('api/sms/groups/automations/',bulk_sms_automation_views.automations_api,name='bulk_sms_automations_api'),
path('api/sms/groups/automations/<int:pk>/report/',bulk_sms_automation_views.automation_report,name='bulk_sms_automation_report'),
path('s/c/<uuid:token>/',bulk_sms_automation_views.participate,name='bulk_sms_participate'),
path('s/c/interest/<uuid:token>/', sms_interest_views.public, name='sms_interest_public'),
path('g/<str:code>/', sms_interest_views.public, name='sms_interest_short'),
path('sms/responses/', sms_interest_views.inbox, name='sms_interest_inbox'),
path('login/',views.login_view,name='login'),path('logout/',views.logout_view,name='logout'),path('settings/catalog/',views.treatment_catalog_settings,name='treatment_catalog_settings'),path('settings/access/',views.credential_settings,name='credential_settings'),path('staff-panel-preview/',views.staff_panel_preview,name='staff_panel_preview'),path('settings/api/',sms_views.api_server_settings,name='api_server_settings'),path('settings/sms/',sms_views.sms_management,name='sms_management'),path('settings/sms/leads/',sms_center_views.sms_leads,name='sms_leads'),path('api/sms-center/callback/',sms_center_views.sms_center_callback,name='sms_center_callback'),path('settings/access/<int:pk>/update/',views.credential_update,name='credential_update'),path('settings/access/<int:pk>/reveal/<str:kind>/',views.credential_reveal,name='credential_reveal'),path('settings/access/<int:pk>/view-as/',views.impersonate_start,name='impersonate_start'),path('settings/access/return/',views.impersonate_return,name='impersonate_return'),path('',views.dashboard,name='dashboard'),
path('reports/',views.report_list,name='report_list'),path('reports/new/',views.report_create,name='report_create'),path('reports/<int:pk>/',views.report_detail,name='report_detail'),
path('tasks/',views.task_list,name='task_list'),path('my-tasks/',views.my_task_list,name='my_task_list'),path('tasks/new/',views.task_create,name='task_create'),path('tasks/<int:pk>/manage/',task_management_views.manager_task_edit,name='manager_task_edit'),path('tasks/<int:pk>/delete/',task_management_views.manager_task_delete,name='manager_task_delete'),path('tasks/<int:pk>/',views.task_update,name='task_update'),
path('meeting-minutes/',meeting_views.meeting_minute_list,name='meeting_minute_list'),
path('meeting-minutes/new/',meeting_views.meeting_minute_create,name='meeting_minute_create'),
path('meeting-minutes/dashboard/',meeting_views.meeting_dashboard,name='meeting_dashboard'),
path('meeting-minutes/<int:pk>/',meeting_views.meeting_minute_detail,name='meeting_minute_detail'),
path('meeting-actions/<int:pk>/',meeting_views.meeting_action_update,name='meeting_action_update'),
path('meeting-actions/<int:pk>/steps/new/',meeting_views.meeting_step_add,name='meeting_step_add'),
path('meeting-steps/<int:pk>/toggle/',meeting_views.meeting_step_toggle,name='meeting_step_toggle'),
path('announcements/',views.announcement_list,name='announcement_list'),path('announcements/new/',views.announcement_create,name='announcement_create'),
path('blackboard/',views.blackboard_manage,name='blackboard_manage'),path('blackboard/new/',views.blackboard_edit,name='blackboard_create'),path('blackboard/<int:pk>/edit/',views.blackboard_edit,name='blackboard_edit'),
path('requests/',views.leave_list,name='leave_list'),path('requests/new/',views.leave_create,name='leave_create'),path('requests/<int:pk>/review/',views.leave_review,name='leave_review'),
path('finance/summary/',views.finance_dashboard_summary,name='finance_dashboard_summary'),
path('attendance/',views.attendance,name='attendance'),path('finance/',views.finance_dashboard,name='finance_dashboard'),path('finance/entry/',views.finance_entry,name='finance_entry'),path('finance/entries/<int:pk>/analyze/',views.finance_entry_analyze,name='finance_entry_analyze'),path('finance/entries/<int:pk>/delete/',views.finance_entry_delete,name='finance_entry_delete'),path('finance/entries/<int:pk>/<str:action>/',views.finance_entry_review,name='finance_entry_review'),path('finance/sync/',views.finance_sync,name='finance_sync'),path('analytics/',views.analytics_dashboard,name='analytics_dashboard'),path('kpi/',views.kpi_list,name='kpi_list'),path('kpi/new/',views.kpi_create,name='kpi_create'),path('scores/new/',views.score_create,name='score_create'),path('attendance/team/',views.attendance_team,name='attendance_team'),path('attendance/new/',views.attendance_create,name='attendance_create'),path('attendance/<int:pk>/edit/',views.attendance_edit,name='attendance_edit'),
path('sop/',views.sop_list,name='sop_list'),path('employees/',views.employee_list,name='employee_list'),path('employees/<int:pk>/file/',views.employee_file,name='employee_file'),path('employees/<int:pk>/family-benefits/',family_benefit_views.employee_family_benefit,name='employee_family_benefit'),path('employees/<int:pk>/edit/',views.employee_edit,name='employee_edit'),path('employees/<int:pk>/access/',views.employee_status_change,name='employee_status_change'),path('employees/<int:pk>/reports/',views.employee_reports,name='employee_reports'),path('employees/<int:pk>/attendance/',views.employee_attendance,name='employee_attendance'),path('employees/<int:pk>/tasks/new/',views.employee_task_create,name='employee_task_create'),path('employees/<int:pk>/documents/new/',views.employee_document_add,name='employee_document_add'),path('employees/new/',views.employee_create,name='employee_create'),path('employees/<int:pk>/photo/',views.employee_avatar_edit,name='employee_avatar_edit'),path('checklists/',views.checklist_today,name='checklist_today'),path('checklists/toggle/<int:item_id>/',views.checklist_toggle,name='checklist_toggle'),path('checklists/manage/',views.checklist_templates,name='checklist_templates'),path('checklists/manage/new/',views.checklist_template_create,name='checklist_template_create'),path('checklists/manage/<int:pk>/',views.checklist_template_detail,name='checklist_template_detail'),path('checklists/team/',views.checklist_team_status,name='checklist_team_status'),path('profile/security/',views.staff_security,name='staff_security'),path('profile/',views.profile_view,name='profile'),
path('device-issues/new/',views.device_issue_create,name='device_issue_create'),
path('device-issues/mine/',views.device_issue_mine,name='device_issue_mine'),
path('device-issues/manage/',views.device_issue_manage,name='device_issue_manage'),
path('device-issues/<int:pk>/review/',views.device_issue_review,name='device_issue_review'),
path('guidelines/',views.my_guidelines,name='my_guidelines'),
path('guidelines/<int:pk>/ack/',views.guideline_ack,name='guideline_ack'),
path('guidelines/manage/',views.guidelines_manage,name='guidelines_manage'),
path('guidelines/manage/new/',views.guideline_create,name='guideline_create'),
path('job-duties/new/',views.job_duty_create,name='job_duty_create'),
path('job-duties/<int:pk>/edit/',views.job_duty_edit,name='job_duty_edit')]


from . import research_collaboration_views
from . import telephone_inventory_views
from .phone_lock.gate import unlock as telephone_unlock
urlpatterns += [
    path('research-collaboration/', research_collaboration_views.receive, name='research_collaboration'),
    path('research-collaboration/thanks/', research_collaboration_views.thanks, name='research_collaboration_thanks'),
    path('my-office/research-intake/', research_collaboration_views.inbox, name='research_collaboration_inbox'),
    path('management/phone-center/pin/', telephone_unlock, name='telephone_pin'),
    path('my-office/telephone-lines/', telephone_inventory_views.inventory, name='telephone_inventory'),
    path('my-office/telephone-lines/new/', telephone_inventory_views.line_form, name='telephone_line_new'),
    path('my-office/telephone-lines/<int:pk>/', telephone_inventory_views.line_form, name='telephone_line_edit'),
    path('my-office/telephone-bills/new/', telephone_inventory_views.bill_form, name='telephone_bill_new'),
    path('my-office/telephone-bills/<int:pk>/', telephone_inventory_views.bill_form, name='telephone_bill_edit'),
]

from . import payroll_review_views
urlpatterns += [
    path('payroll/review/',payroll_review_views.payroll_review,name='payroll_review'),
    path('payroll/review/export/<str:kind>/',payroll_review_views.payroll_review_export,name='payroll_review_export'),
    path('payroll/review/employee/<int:pk>/',payroll_review_views.payroll_review_employee,name='payroll_review_employee'),
]

from . import payroll_mission_views
urlpatterns += [
    path('requests/mission-completed/',payroll_mission_views.mission_workspace,name='payroll_mission_workspace'),
    path('requests/mission-completed/<int:pk>/review/',payroll_mission_views.mission_review,name='payroll_mission_review'),
]
