from django.urls import path

from gardens.api_views import CreateGarden, MyGardens, OwnedGardenDetail

app_name = 'gardens_api'

urlpatterns = [
    path('', CreateGarden.as_view(), name='create'),
    path('mine/', MyGardens.as_view(), name='mine'),
    path('<int:pk>/', OwnedGardenDetail.as_view(), name='detail'),
]
