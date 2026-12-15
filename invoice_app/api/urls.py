from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (InvoiceAmountsView, InvoiceView, ServiceCatalogView,
                    TaxAPIView, DiscountCodeViewSet, CheckCustomerView)
from .withdrawals import ContractWithdrawalView, InvoiceWithdrawalView

router = DefaultRouter()
router.register(r'invoices', InvoiceView, basename='invoices')
router.register(r'service-catalog', ServiceCatalogView, basename='service-catalog')
router.register(r'discount-codes', DiscountCodeViewSet, basename='discount-code')

urlpatterns = [
    path('invoice-amounts/', InvoiceAmountsView.as_view(), name='invoice-amounts'),
    path('contract-withdrawals/', ContractWithdrawalView.as_view(), name='contract-withdrawal'),
    path('invoices/<int:invoice_id>/withdrawal/', InvoiceWithdrawalView.as_view(), name='invoice-withdrawal'),
    path('', include(router.urls)),
    path('tax/', TaxAPIView.as_view(), name="tax"),
    path('check-customer/<str:abo_choice>/', CheckCustomerView.as_view(), name='check-purchase')
]
