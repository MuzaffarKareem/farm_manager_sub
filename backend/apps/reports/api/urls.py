from django.urls import path

from . import views

urlpatterns = [
    path("daily-sales/", views.daily_sales),
    path("eggs-by-category/", views.eggs_by_category),
    path("average-rate/", views.average_rate),
    path("sales-by-customer/", views.sales_by_customer),
    path("payments-received/", views.payments_received),
    path("cash-book/", views.cash_book),
    path("trial-balance/", views.trial_balance),
    path("money-check/", views.money_check),
    path("day-summary/", views.day_summary),
    path("receivables-aging/", views.receivables_aging),
    path("payables-aging/", views.payables_aging),
    path("partner-balances/", views.partner_balances),
    path("expense-detail/", views.expense_detail),
    path("monthly-summary/", views.monthly_summary),
    path("income-expenses/", views.income_expenses),
    path("cost-per-box/", views.cost_per_box),
    path("carry-over/", views.carry_over),
    path("dashboard/", views.dashboard),
]
