from django.contrib import admin

from .models import DiscountCode, Invoice, ServiceCatalog, Tax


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
        "invoice_number", "gross_amount", "payment_method", "paypal_order_id", "abo_choice", "invoice_status", "is_finalized", "issue_date",
    )
    list_filter = ("invoice_status", "is_finalized")
    search_fields = ("invoice_number",)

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
