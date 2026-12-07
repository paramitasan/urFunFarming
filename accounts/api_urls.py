from django.urls import path

from accounts.api_views import (
    delete_api, locations_api, login_api, logout_api, me_api, password_api, profile_api, register_api,
)

app_name = 'accounts_api'

urlpatterns = [
    path('register/', register_api, name='register'),
    path('login/', login_api, name='login'),
    path('logout/', logout_api, name='logout'),
    path('me/', me_api, name='me'),
    path('profile/', profile_api, name='profile'),
    path('locations/', locations_api, name='locations'),
    path('password/', password_api, name='password'),
    path('delete/', delete_api, name='delete'),
]
