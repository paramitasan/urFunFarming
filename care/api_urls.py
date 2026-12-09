from django.urls import path

from care.api_views import (
    task_list_api, task_detail_api, task_status_api, my_plantings_api,
    care_settings_api, care_weather_api)

app_name = 'care_api'

urlpatterns = [
    path('tasks/', task_list_api, name='task_list'),
    path('tasks/<int:pk>/', task_detail_api, name='task_detail'),
    path('tasks/<int:pk>/status/', task_status_api, name='task_status'),
    path('my-plantings/', my_plantings_api, name='my_plantings'),
    path('settings/', care_settings_api, name='care_settings'),
    path('weather/', care_weather_api, name='care_weather'),
]
