from django.urls import path

from journal.api_views import (
    journal_list_api, my_plants_api, plant_detail_api, entry_detail_api,
    plant_visibility_api, plant_entries_delete_api, entry_create_api)

app_name = 'journal_api'

urlpatterns = [
    path('', journal_list_api, name='journal_list'),
    path('my-plants/', my_plants_api, name='my_plants'),
    path('plants/<int:planting_id>/', plant_detail_api, name='plant_detail'),
    path('entries/<int:entry_id>/', entry_detail_api, name='entry_detail'),
    path('plants/<int:planting_id>/visibility/', plant_visibility_api, name='plant_visibility'),
    path('plants/<int:planting_id>/entries/', plant_entries_delete_api, name='plant_entries_delete'),
    path('entries/', entry_create_api, name='entry_create'),
]