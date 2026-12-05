from django.urls import path

from journal.api_views import journal_list_api

app_name = 'journal_api'

urlpatterns = [
    path('', journal_list_api, name='journal_list'),
]