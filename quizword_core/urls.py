"""
URL configuration for quizword_core project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('auth_app.api.urls')),
    path('api/', include('vocabulary_app.api.urls')),
    path('api/', include('quiz_app.api.urls')),
    path('api/', include('customer_app.api.urls')),
    path('api/', include('company_app.api.urls')),
    path('api/', include('support_app.api.urls')),
    path('api/', include('translation_app.api.urls')),
    path('api/', include('invoice_app.api.urls')),
    path('api/', include('paypal_app.api.urls')),

    # Google
    path("api/accounts/", include("allauth.urls")),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT,
    )
