from datetime import timedelta
from hashlib import sha256

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.contrib.messages.storage.cookie import CookieStorage
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.csrf import csrf_exempt
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.views import (TokenObtainPairView,
                                            TokenRefreshView)

from auth_app.models import User
from auth_app.user_language_status import UserLanguageStatus

from .serializer import (ChangeEmailSerializer,
                         CustomTokenObtainPairSerializer,
                         RegistrationSerializer)

from invoice_app.models import AboChoice, Invoice, InvoiceType, PaymentStatus
from invoice_app.services import GetActivePackages

class RegistrationView(APIView):
    permission_classes = [AllowAny]

    @transaction.atomic
    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)

        data = {}
        if serializer.is_valid():
            saved_account = serializer.save()
            EmailAddress.objects.get_or_create(
                user=saved_account,
                email=saved_account.email,
                defaults={"verified": False, "primary": True},
            )
            EmailService.confirm_your_email(saved_account, request)

            data = {
                'username': saved_account.username,
                'email': saved_account.email,
                'user_id': saved_account.pk,
                'customer_number': saved_account.customer_number,
            }
            return Response(data, status=status.HTTP_201_CREATED)
        else:
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# Login
class CookieTokenObtainPairView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        refresh = serializer.validated_data['refresh']
        access = serializer.validated_data['access']

        response = Response({
            "message": "Login erfolgreich",
            "languages_active": UserLanguageStatus.languages_active(serializer.user),
        })

        response.set_cookie(
            key='access_token',
            value=str(access),
            httponly=True,
            secure=settings.AUTH_COOKIE_SECURE,
            samesite='Lax',
            max_age=2 * 60 * 60,
        )

        response.set_cookie(
            key='refresh_token',
            value=str(refresh),
            httponly=True,
            secure=settings.AUTH_COOKIE_SECURE,
            samesite='Lax',
            max_age=15 * 24 * 60 * 60,
        )

        return response


class CookieTokenRefreshView(TokenRefreshView):
    def post(self, request, *args, **kwargs):
        refresh_token = request.COOKIES.get("refresh_token")

        if not refresh_token:
            return Response(
                {"message": "Refresh token not found"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        serializer = self.get_serializer(
            data={"refresh": refresh_token}
        )

        try:
            serializer.is_valid(raise_exception=True)
        except (InvalidToken, TokenError):
            response = Response(
                {"message": "Refresh token invalid or expired"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

            response.delete_cookie("access_token")
            response.delete_cookie("refresh_token")

            return response

        access_token = serializer.validated_data["access"]
        new_refresh_token = serializer.validated_data.get("refresh")

        response = Response(
            {"message": "Access token refreshed"},
            status=status.HTTP_200_OK,
        )

        response.set_cookie(
            key="access_token",
            value=str(access_token),
            httponly=True,
            secure=settings.AUTH_COOKIE_SECURE,
            samesite="Lax",
            max_age=2 * 60 * 60,
        )

        if new_refresh_token:
            response.set_cookie(
                key="refresh_token",
                value=str(new_refresh_token),
                httponly=True,
                secure=settings.AUTH_COOKIE_SECURE,
                samesite="Lax",
                max_age=15 * 24 * 60 * 60,
            )

        return response


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    # Return the user's profile and highest active package.
    # Pro takes precedence over Premium. If neither package is active, paket is null.
    def get(self, request):

        packets = GetActivePackages.get_active_packages(request.user)

        return Response({
            'id': request.user.id,
            'username': request.user.username,
            'role': request.user.role,
            'auth_provider': request.auth.get('auth_provider') if request.auth is not None else None,
            "languages_active": UserLanguageStatus.languages_active(request.user),
            "is_superuser": request.user.is_superuser,
            "is_email_verified": EmailAddress.objects.filter(
                user=request.user,
                email__iexact=request.user.email,
                verified=True,
            ).exists(),
            "packets": packets
        })


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)
        # CSRF middleware can queue a replacement for a malformed cookie.
        request.META.pop('CSRF_COOKIE_NEEDS_UPDATE', None)

        response = Response({'message': 'Logged out'})
        response.delete_cookie('access_token', path='/')
        response.delete_cookie('refresh_token', path='/')
        response.delete_cookie(
            settings.SESSION_COOKIE_NAME,
            path=settings.SESSION_COOKIE_PATH,
            domain=settings.SESSION_COOKIE_DOMAIN,
            samesite=settings.SESSION_COOKIE_SAMESITE,
        )
        response.delete_cookie(
            settings.CSRF_COOKIE_NAME,
            path=settings.CSRF_COOKIE_PATH,
            domain=settings.CSRF_COOKIE_DOMAIN,
            samesite=settings.CSRF_COOKIE_SAMESITE,
        )
        response.delete_cookie(
            CookieStorage.cookie_name,
            path='/',
            domain=settings.SESSION_COOKIE_DOMAIN,
            samesite=settings.SESSION_COOKIE_SAMESITE,
        )

        return response


class ForgotPasswordView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        email = request.data.get('email')

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            return Response({'message': 'If the email exists, a reset link was sent.'}, status=status.HTTP_200_OK)

        token = PasswordResetTokenGenerator().make_token(user)
        uid = urlsafe_base64_encode(force_bytes(user.pk))

        reset_link = f"{settings.DEFAULT_API}reset-password/{uid}/{token}"

        html_content = render_to_string(
            'templates/forgot_password.html',
            {
                'reset_link': reset_link,
            }
        )

        email_message = EmailMessage(
            subject='Passwort zurücksetzen',
            body=html_content,
            from_email=f"Quiz Word <{settings.DEFAULT_FROM_EMAIL}>",
            to=[email],
        )

        email_message.content_subtype = 'html'
        email_message.send()

        return Response({'message': 'If the email exists, a reset link was sent.'}, status=status.HTTP_200_OK)


class ResetPasswordView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        uid = request.data.get('uid')
        token = request.data.get('token')
        password = request.data.get('password')
        try:
            user_id = force_str(urlsafe_base64_decode(uid))
            user = User.objects.get(pk=user_id)
        except (User.DoesNotExist, ValueError, TypeError):
            return Response({'error': "Invalid link"}, status=400)

        if not PasswordResetTokenGenerator().check_token(user, token):
            return Response({'error': "Token is invalid or expired"}, status=400)

        user.set_password(password)
        user.save()

        return Response({'message': 'Password reset successful'})


class EmailService():

    @staticmethod
    def confirm_your_email(user, request):
        token = PasswordResetTokenGenerator().make_token(user)
        uidb64 = urlsafe_base64_encode(force_bytes(user.pk))

        active_link = f"{settings.DEFAULT_API}verify-email/{uidb64}/{token}"

        html_content = render_to_string(
            'templates/confirm_your_email.html',
            {
                'active_link': active_link,
                'valid': timezone.localtime() + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT),
            }
        )

        email_message = EmailMessage(
            subject='Bestätige deine E-Mail',
            body=html_content,
            from_email=f"Quiz Word <{settings.DEFAULT_FROM_EMAIL}>",
            to=[user.email],
        )

        email_message.content_subtype = 'html'
        email_message.send()

        return Response({'message': 'Email confirmation link sent'})


class VerifyEmailView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, uidb64, token):
        try:
            uid = force_str(urlsafe_base64_decode(uidb64))
            user = User.objects.get(pk=uid)
        except (User.DoesNotExist, ValueError, TypeError):

            return Response(
                {"error": "Invalid verification link"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not PasswordResetTokenGenerator().check_token(user, token):
            return Response(
                {"error": "Verification link is invalid or expired"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # if user.is_active:
        #     return Response(
        #         {"message": "Account already verified"},
        #         status=status.HTTP_200_OK
        #     )
        # print("TOKEN VALID, ACTIVATING USER")
        # user.is_active = True
        # user.save(update_fields=["is_active"])

        EmailAddress.objects.update_or_create(
            user=user,
            email=user.email,
            defaults={"verified": True, "primary": True},
        )

        return Response(
            {"message": "Email successfully verified"},
            status=status.HTTP_200_OK
        )


class ChangeEmailView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        serializer = ChangeEmailSerializer(
            data=request.data,
            context={"request": request}
        )

        serializer.is_valid(raise_exception=True)

        user = request.user
        user.email = serializer.validated_data["new_email"]
        user.save(update_fields=["email"])

        EmailAddress.objects.update_or_create(
            user=user,
            email=user.email,
            defaults={
                "verified": False,
                "primary": True,
            },
        )

        EmailService.confirm_your_email(user, request)

        return Response(
            {
                "detail": (
                    "E-Mail-Adresse wurde geändert. "
                    "Bitte bestätige deine neue E-Mail-Adresse."
                )
            },
            status=status.HTTP_200_OK,
        )


class ResendVerificationThrottle(AnonRateThrottle):
    scope = 'resend_verification'
    rate = '5/min'


class ResendVerificationView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ResendVerificationThrottle]

    def post(self, request):
        email = serializers.EmailField(max_length=150).run_validation(
            request.data.get('email')
        ).lower()
        response = Response(
            {'message': 'Falls für diese E-Mail-Adresse ein unbestätigtes Konto besteht, '
                        'haben wir einen neuen Bestätigungslink gesendet.'},
            status=status.HTTP_200_OK,
        )
        # Apply the same cooldown to every address without exposing account status.
        cache_key = 'resend_verification:' + sha256(email.encode()).hexdigest()
        if not cache.add(cache_key, True, timeout=60):
            return response

        user = User.objects.filter(
            email__iexact=email, is_active=True).first()

        if user is not None and not EmailAddress.objects.filter(
            user=user,
            email__iexact=user.email,
            verified=True,
        ).exists():
            try:
                EmailService.confirm_your_email(user, request)
            except Exception:
                cache.delete(cache_key)
                raise

        return response
