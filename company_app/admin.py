# from django.contrib import admin

# from .models import Company


# @admin.register(Company)
# class CompanyAdmin(admin.ModelAdmin):
#     list_display = ("name", "city", "country", "updated_at")
#     readonly_fields = ("created_at", "updated_at")

#     def has_module_permission(self, request):
#         return request.user.is_superuser

#     def has_view_permission(self, request, obj=None):
#         return request.user.is_superuser

#     def has_add_permission(self, request):
#         return request.user.is_superuser and not self.get_queryset(request).exists()

#     def has_change_permission(self, request, obj=None):
#         return request.user.is_superuser

#     def has_delete_permission(self, request, obj=None):
#         return request.user.is_superuser
