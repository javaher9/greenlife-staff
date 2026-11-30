from django.urls import path
from . import views, preview
urlpatterns = [
    path('intake/preview/weight/', preview.weight_preview, name='intake_weight_preview'),
    path('intake/appointments/<int:pk>/send/', views.send_link, name='intake_send_link'),
    path('holding/real-estate/', views.real_estate, name='greenlife_real_estate'),
    path('holding/legal/', views.legal_team, name='greenlife_legal_team'),
    path('intake/form/<str:token>/start/', views.intake_form, {'questions': True}, name='intake_questions'),
    path('intake/form/<str:token>/', views.intake_form, name='intake_public_form'),
]
