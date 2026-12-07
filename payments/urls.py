from django.urls import path
from . import views
urlpatterns=[
 path('',views.workspace,name='payments_workspace'),
 path('history/<int:pk>/',views.payment_detail,name='payments_detail'),
 path('history/<int:pk>/document/<int:image_pk>/',views.payment_request_image,name='payments_request_image'),
 path('history/<int:pk>/receipt-thumbnail/',views.receipt_thumbnail,name='payments_receipt_thumbnail'),
 path('history/<int:pk>/personal-receipt-thumbnail/',views.personal_receipt_thumbnail,name='payments_personal_receipt_thumbnail'),
 path('permissions/',views.request_permission_settings,name='payments_request_permissions'),
 path('executive/recipients/save/',views.executive_save_recipient,name='payments_executive_recipient_save'),
 path('executive/new/',views.executive_quick_payment,name='payments_executive_quick'),
 path('review/<int:pk>/',views.review,name='payments_review'),
 path('executive/change/<int:pk>/',views.executive_change_unpaid,name='payments_executive_change'),
 path('executive/delete/<int:pk>/',views.executive_delete_unpaid,name='payments_executive_delete'),
 path('complete/<int:pk>/',views.mark_paid,name='payments_complete'),
 path('reassign/<int:pk>/',views.reassign_payment,name='payments_reassign'),
 path('clarification/<int:pk>/answer/',views.answer_clarification,name='payments_clarification_answer'),
 path('receipt/<int:pk>/',views.receipt,name='payments_receipt'),
 path('personal-receipt/<int:pk>/',views.personal_expense_receipt,name='payments_personal_receipt'),
 path('petty-receipt/<int:pk>/',views.petty_receipt,name='payments_petty_receipt'),
 path('admin/',views.admin_dashboard,name='payments_admin'),
 path('expenses/',views.expenses_dashboard,name='payments_expenses'),
 path('accounting/',views.accounting_hub,name='payments_accounting'),
]
