from django.http import HttpResponse
from django.db import transaction
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework import mixins, permissions, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet, ModelViewSet

from auth_app.models import User
from invoice_app.models import AboChoice, Invoice, PaymentStatus, ServiceCatalog, Tax, DiscountCode

from .serializer import InvoiceAmountsSerializer, InvoiceSerializer, ServiceCatalogSerializer, TaxSerializer, DiscountCodeSerializer
from django.utils.translation import gettext_lazy as _

from auth_app.permissions import DiscountCodePermission, TaxPermission, ServiceCatalogPermission
from django.shortcuts import get_object_or_404
from invoice_app.services import CheckPurchase
from customer_app.services import IsProfileComplete


class InvoiceAmountsView(GenericAPIView):
    serializer_class = InvoiceAmountsSerializer
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data)


class InvoiceView(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    GenericViewSet,
):
    queryset = Invoice.objects.all()
    serializer_class = InvoiceSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == 'update_status':
            queryset = queryset.select_for_update()
        if self.request.user.role == User.ProfileType.BUSINESS:
            return queryset
        return queryset.filter(customer=self.request.user)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def update_status(self, request, pk=None):
        if request.user.role != User.ProfileType.BUSINESS:
            raise PermissionDenied()
        invoice = self.get_object()
        if invoice.paypal_order_id and not invoice.is_finalized:
            return Response(
                {"error": "Complete PayPal checkout to finalize this invoice."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        new_status = request.data.get("invoice_status")

        # Validate input
        valid_statuses = dict(PaymentStatus.choices).keys()
        if new_status not in valid_statuses:
            return Response(
                {"error": f"Invalid payment_status. Allowed: {list(valid_statuses)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update status
        invoice.invoice_status = new_status
        update_fields = ['invoice_status', 'updated_at']
        if new_status == PaymentStatus.PAID and invoice.paid_at is None:
            invoice.paid_at = timezone.now()
            update_fields.append('paid_at')
        invoice.save(update_fields=update_fields)

        return Response(
            {"status": f"Payment status updated to: {new_status}"},
            status=status.HTTP_200_OK
        )

    @action(detail=True, methods=['get'])
    def preview(self, request, pk=None):
        invoice = self.get_object()

        return render(request, 'templates/invoice.html', {
            "invoice": invoice
        })

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk='None'):
        invoice = self.get_object()

        html_string = render_to_string('templates/invoice.html', {
            "invoice": invoice
        })

        from weasyprint import HTML

        html = HTML(
            string=html_string,
            base_url=request.build_absolute_uri()
        )

        pdf = html.write_pdf()

        # check the option
        # /api/invoices/12/pdf/?download=true ---> download the invoice automaticly
        # /api/invoices/12/pdf/ ---> only view the invoice
        download = request.query_params.get('download')

        disposition_type = 'attachment' if download else 'inline'

        response = HttpResponse(pdf, content_type='application/pdf')

        response['Content-Disposition'] = (
            f'{disposition_type}; filename="invoice_{invoice.id}_{invoice.invoice_number}.pdf"'
        )

        return response

# Service will be added to invoice


class ServiceCatalogView(ModelViewSet):
    queryset = ServiceCatalog.objects.all()
    serializer_class = ServiceCatalogSerializer
    permission_classes = [ServiceCatalogPermission]


class TaxAPIView(APIView):
    permission_classes = [TaxPermission]

    def get(self, request):
        tax = get_object_or_404(Tax, pk=1)
        serializer = TaxSerializer(tax)
        return Response(serializer.data)

    def post(self, request):
        tax, created = Tax.objects.get_or_create(pk=1)

        serializer = TaxSerializer(
            tax,
            data=request.data,
            partial=True
        )

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DiscountCodeViewSet(ModelViewSet):
    queryset = DiscountCode.objects.all()
    serializer_class = DiscountCodeSerializer
    permission_classes = [DiscountCodePermission]

    @action(detail=False, methods=['post'])
    def validate_code(self, request):

        code = request.data.get('code')

        amounts_data = {"abo_choice": request.data.get("abo_choice")}

        if code is not None:
            amounts_data.update({"discount_code": code})

        amounts_serializer = InvoiceAmountsSerializer(data=amounts_data)

        discount_data = None

        if code is not None:
            try:
                discount = DiscountCode.objects.get(code=code, active=True)
            except DiscountCode.DoesNotExist:
                return Response(
                    {'message': _('Invalid discount code.')},
                    status=status.HTTP_404_NOT_FOUND
                )
            # If the code has an expiration date AND that date is already in the past
            if discount.expires_at and discount.expires_at < timezone.now():
                return Response(
                    {'message': _('Discount code expired.')},
                    status=status.HTTP_406_NOT_ACCEPTABLE
                )
            serializer = self.get_serializer(discount)

            discount_data = serializer.data
        amounts_serializer.is_valid(raise_exception=True)
        return Response({
            "amounts": amounts_serializer.data,
            "discount": discount_data,
        })


class CheckCustomerView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, abo_choice):
        if abo_choice not in AboChoice.values:
            return Response(
                {
                    'message': _('This Abo is not valid.'),
                },
                status=status.HTTP_404_NOT_FOUND
            )

        check_purchase = CheckPurchase.check_purchase(
            request.user,
            abo_choice
        )

        if check_purchase:
            return check_purchase

        customer_data = IsProfileComplete.is_profile_complete(
            request.user
        )

        if customer_data:
            return customer_data

        return Response(
            status=status.HTTP_200_OK
        )
