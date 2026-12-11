from rest_framework import status
from django.utils.translation import gettext_lazy as _
from rest_framework.response import Response

# If profile is not complete, Customer cannot buy a course
class IsProfileComplete:

    @staticmethod
    def is_profile_complete(customer):

        required_fields = [
            "first_name",
            "last_name",
            "street",
            "street_number",
            "postcode",
            "city",
            "country",
        ]

        missing_fields = [
            field for field in required_fields
            if not getattr(customer, field)
        ]

        if missing_fields:
            return Response(
                {
                    "code": "profile_incomplete",
                    "message": _("You have to fill in your profile."),
                },
                status=status.HTTP_406_NOT_ACCEPTABLE,
            )