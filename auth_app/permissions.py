from rest_framework.permissions import BasePermission
from rest_framework import permissions

class DiscountCodePermission(BasePermission):
    """
    Admins can CRUD.
    Customers can only use validate_code action.
    """
       
    # Allow authenticated users to validate code
    def has_permission(self, request, view):
        if view.action == 'validate_code':
            return True
        
        # Only admin/staff can do CRUD actions
        return request.user and request.user.is_staff

class TaxPermission(BasePermission):
    """
    Admins can CRUD.
    Customers can only get tax
    """
    def has_permission(self, request, view):
        # Read permissions are allowed to any request,
        # so we'll always allow GET, HEAD or OPTIONS requests.
        if request.method in permissions.SAFE_METHODS:
            return True
        
        # Only admin/staff can do CRUD actions
        return request.user and request.user.is_staff

class ServiceCatalogPermission(BasePermission):
    """
    Admins can CRUD.
    Customers can only get tax
    """
    def has_permission(self, request, view):
        # Read permissions are allowed to any request,
        # so we'll always allow GET, HEAD or OPTIONS requests.
        if request.method in permissions.SAFE_METHODS:
            return True
        
        # Only admin/staff can do CRUD actions
        return request.user and request.user.is_staff