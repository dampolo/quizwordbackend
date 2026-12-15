from django.contrib import admin
from django.http import Http404
from django.urls import path, reverse
from django.utils.html import format_html

from .models import ContractWithdrawal, DiscountCode, Invoice, ServiceCatalog, Tax
from .pdf import invoice_pdf_response
from .withdrawals import send_withdrawal_confirmation


@admin.register(ServiceCatalog)
class ServiceCatalogAdmin(admin.ModelAdmin):
    list_display = ("abo_choice", "amount")


@admin.register(DiscountCode)
class DiscountCodeAdmin(admin.ModelAdmin):
    list_display = ("code", "percent_value", "active", "expires_at")
    list_filter = ("active", "expires_at")
    search_fields = ("code",)
    readonly_fields = ("created_at", "updated_at")

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "percent_value":
            kwargs["max_value"] = 100
        return super().formfield_for_dbfield(db_field, request, **kwargs)


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = (
        "invoice_number", "invoice_type", "related_invoice", "gross_amount", "payment_method", "paypal_order_id", "abo_choice", "invoice_status", "is_finalized", "issue_date",
        "pdf_download_link",
    )
    list_filter = ("invoice_status", "is_finalized")
    search_fields = ("invoice_number", "customer__email")

    def get_urls(self):
        return [
            path(
                "<int:invoice_id>/pdf/",
                self.admin_site.admin_view(self.download_pdf),
                name="invoice_app_invoice_pdf",
            ),
        ] + super().get_urls()


    @admin.display(description="PDF")
    def pdf_download_link(self, invoice):
        url = reverse("admin:invoice_app_invoice_pdf", args=[invoice.pk])
        return format_html('<a href="{}">PDF</a>', url)


    def download_pdf(self, request, invoice_id):
        invoice = self.get_object(request, str(invoice_id))
        if invoice is None or not self.has_view_permission(request, invoice):
            raise Http404

        return invoice_pdf_response(request, invoice, download=True)


    def has_add_permission(self, request):
        return False


    def has_change_permission(self, request, obj=None):
        return False


    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj)
        # return False


@admin.register(Tax)
class TaxAdmin(admin.ModelAdmin):
    list_display = (
        "name", "percent", "active",
    )


@admin.register(ContractWithdrawal)
class ContractWithdrawalAdmin(admin.ModelAdmin):
    list_display = ("invoice_number", "first_name", "last_name", "created_at", "confirmation_sent_at")
    search_fields = ("invoice_number", "first_name", "last_name", "email")
    ordering = ("-created_at",)
    readonly_fields = (
        "invoice_number", "first_name", "last_name", "email", "declaration",
        "created_at", "updated_at", "confirmation_sent_at",
    )
    actions = ["resend_confirmation"]

    def has_add_permission(self, request):
        return False


    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj)
        # return False


    @admin.action(permissions=["change"], description="Fehlende Eingangsbestätigungen senden")
    def resend_confirmation(self, request, queryset):
        pending = queryset.filter(confirmation_sent_at__isnull=True).values_list("pk", flat=True)
        sent = sum(send_withdrawal_confirmation(withdrawal_id) for withdrawal_id in pending)
        self.message_user(request, f"Eingangsbestätigungen gesendet: {sent} von {len(pending)}.")
