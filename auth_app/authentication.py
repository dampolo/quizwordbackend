from rest_framework.exceptions import NotAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication


class CookieJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        # Token aus Cookie lesen
        raw_token = request.COOKIES.get('access_token')

        if raw_token is None:
            if request.COOKIES.get('refresh_token'):
                # Trigger the client's JWT refresh before DRF tries session authentication.
                raise NotAuthenticated('Access token missing.')
            return None  # Kein Token -> keine Authentifizierung

        validated_token = self.get_validated_token(raw_token)
        return self.get_user(validated_token), validated_token
