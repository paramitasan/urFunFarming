from django.urls import path

from journal.api_views import journal_list_api, my_plants_api, plant_detail_api

app_name = 'journal_api'

urlpatterns = [
    path('', journal_list_api, name='journal_list'),
    path('my-plants/', my_plants_api, name='my_plants'),
    path('plants/<int:planting_id>/', plant_detail_api, name='plant_detail'),
]