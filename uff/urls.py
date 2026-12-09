"""
URL configuration for uff project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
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
from django.contrib import admin
from django.urls import include, path, re_path

from main.views import serve_media

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('main.urls')),
    path('', include('accounts.urls')),
    path('journal/', include('journal.urls')),
    path('marketplace/', include('marketplace.urls')),
    path('forum/', include('forum.urls')),
    path('gardens/', include('gardens.urls')),
    path('care/', include('care.urls')),
    path('api/auth/', include('accounts.api_urls')),
    path('api/marketplace/', include('marketplace.api_urls')),
    path('api/forum/', include('forum.api_urls')),
    path('api/journal/', include('journal.api_urls')),
    path('api/care/', include('care.api_urls')),
]

# Uploaded photos, served by Django with or without DEBUG (see serve_media)
urlpatterns += [
    re_path(r'^%s(?P<path>.*)$' % settings.MEDIA_URL.lstrip('/'), serve_media, name='media'),
]
