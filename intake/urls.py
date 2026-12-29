from django.urls import path
from . import views, preview
urlpatterns = [
    path('intake/preview/', preview.welcome, name='intake_preview'),
    path('intake/preview/phone/', preview.phone, name='intake_preview_phone'),
    path('intake/preview/weight/', preview.questions, name='intake_weight_preview'),
    path('intake/preview/general/', preview.questions, {'general': True}, name='intake_general_preview'),
    path('intake/preview/complete/', preview.complete, name='intake_preview_complete'),
    path('intake/appointments/<int:pk>/send/', views.send_link, name='intake_send_link'),
    path('intake/appointments/<int:pk>/copy/', views.copy_link, name='intake_copy_link'),
    path('intake/appointments/<int:pk>/qr/', views.reception_qr, name='intake_reception_qr'),
    path('holding/real-estate/', views.real_estate, name='greenlife_real_estate'),
    path('holding/legal/', views.legal_team, name='greenlife_legal_team'),
    path('intake/form/<str:token>/start/', views.intake_form, {'questions': True}, name='intake_questions'),
    path('intake/form/<str:token>/', views.intake_form, name='intake_public_form'),
]
