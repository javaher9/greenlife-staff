from core import consultation_bot, social_consultation, telegram_setup
from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from core import call_center_views, consultant_sales_views, instagram_views, instagram_api_views, lead_ingest_views, lead_action_views, lead_admin_views, lead_management_fixed_views, website_integration_views, website_public_lead_views, whatsapp_views

from recruitment.careers import careers

urlpatterns=[
    path('careers/', careers, name='careers'),
    path('careers/<int:pk>/', careers, name='career_apply'),
    path('admin/',admin.site.urls),
    path('payments/',include('payments.urls')),
    path('management/recruitment/',include('recruitment.urls')),

    path('api/integrations/leads/',lead_ingest_views.ingest_lead,name='lead_ingest'),
    path('api/whatsapp/events/',whatsapp_views.whatsapp_bridge_event,name='whatsapp_bridge_event'),
    path('settings/website-leads/',website_integration_views.website_lead_settings,name='website_lead_settings'),
    path('settings/instagram-ai/',instagram_api_views.instagram_settings,name='instagram_settings'),
    path('whatsapp/',whatsapp_views.whatsapp_hub,name='whatsapp_hub'),
    path('settings/instagram-ai/subscription/', instagram_api_views.instagram_message_subscription, name='instagram_message_subscription'),
    path('instagram/oauth/start/',instagram_api_views.instagram_oauth_start,name='instagram_oauth_start'),
    path('api/instagram/oauth-health/',instagram_api_views.instagram_oauth_health,name='instagram_oauth_health'),
    path('api/instagram/callback/',instagram_api_views.instagram_oauth_callback,name='instagram_oauth_callback'),
    path('api/instagram/webhook/',instagram_api_views.instagram_webhook,name='instagram_webhook'),
    path('website/lead/',website_public_lead_views.website_lead,name='website_public_lead'),
    # Short public Instagram link for Green Life's own page. Uses the same
    # verified CRM form, its default source greenlifeclinics and POST workflow.
    path('g/', instagram_views.instagram_lead, name='greenlife_instagram_short'),
    path('instagram/',instagram_views.instagram_lead,name='instagram_lead'),
    # Lightweight public entry: reuse the verified CRM intake, consent and duplicate checks.
    path('instagram/fast/',instagram_views.instagram_lead,name='instagram_fast_lead'),
    path('instagram/ads/',instagram_views.instagram_ads_lead,name='instagram_ads_lead'),
    path('instagram/ads/link-builder/',instagram_views.instagram_ads_link_builder,name='instagram_ads_link_builder'),
    path('management/animated-agents/telegram/setup/', telegram_setup.setup, name='telegram_bot_setup'),
    path('integrations/telegram/consultation/', consultation_bot.consultation_bot, name='telegram_consultation_webhook'),
    path('youtube/consult/', social_consultation.consultation, {'source': 'youtube'}, name='youtube_consultation'),
    path('telegram/consult/', social_consultation.consultation, {'source': 'telegram'}, name='telegram_consultation'),
    path('telegram/',instagram_views.telegram_lead,name='telegram_lead'),
    path('instagram/manual/',instagram_views.instagram_manual_lead,name='instagram_manual_lead'),
    path('instagram/entry/<slug:operator>/<str:token>/',instagram_views.instagram_operator_quick_lead,name='instagram_operator_quick_lead'),
    path('call-center/alerts/check/',call_center_views.check_lead_delay_alerts,name='call_center_check_lead_delay_alerts'),path('call-center/leads/<int:pk>/call-started/',call_center_views.mark_call_started,name='call_center_mark_call_started'),
    path('call-center/leads/<int:pk>/result/',call_center_views.save_call_result,name='call_center_save_call_result'),
    path('lead-management/',lead_management_fixed_views.lead_management_dashboard,name='lead_management_dashboard'),
    path('lead-management/leads/<int:pk>/edit/',lead_admin_views.admin_lead_edit,name='admin_lead_edit'),
    path('lead-management/leads/<int:pk>/delete/',lead_admin_views.admin_lead_delete,name='admin_lead_delete'),
    # Lead Hub managers must be able to act on every lead, including leads whose
    # referrer is a technical/inactive integration source. Keep the historical
    # URL so existing dashboard links continue to work, but resolve it here
    # before the referral-network-scoped route in core.urls.
    path('referrals/leads/<int:pk>/manage/',lead_action_views.management_lead_follow_up,name='management_lead_follow_up'),
    path('consultant/sales/',consultant_sales_views.consultant_sales_outcomes,name='consultant_sales_outcomes'),
    path('',include('public_network.urls')),
    path('',include('intake.urls')),
    path('',include('core.urls')),
]
if settings.DEBUG: urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns += [path('', include('schools.urls'))]
