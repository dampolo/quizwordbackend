from django.urls import path

from .views import CaptureOrderView, CreateOrderView, ResumeOrderView


urlpatterns = [
    path('paypal/create-order/', CreateOrderView.as_view(), name='paypal-create-order'),
    path('paypal/capture-order/', CaptureOrderView.as_view(), name='paypal-capture-order'),
    path('paypal/resume-order/', ResumeOrderView.as_view(), name='paypal-resume-order'),
]
