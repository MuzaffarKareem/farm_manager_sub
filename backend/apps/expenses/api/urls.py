from django.urls import path

from . import views

urlpatterns = [
    path("heads/", views.heads),
    path("heads/<int:pk>/<str:action>/", views.head_active),
    path("totals/", views.totals),
    path("expenses/", views.expenses),
    path("expenses/<int:pk>/", views.expense_detail),
    path("reimbursements/", views.reimbursements),
    path("reimbursements/<int:pk>/", views.reimbursement_detail),
    path("money-in/", views.money_in),
    path("money-in/<int:pk>/", views.money_in_detail),
]
