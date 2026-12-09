from django.urls import path

from gardens.api_views import (
    CreateGarden, ExploreGardens, MyGardens, OwnedGardenDetail,
    OwnedPlantingDetail, OwnedPlantings, PublicGardenDetail,
)

app_name = 'gardens_api'

urlpatterns = [
    path('', CreateGarden.as_view(), name='create'),
    path('mine/', MyGardens.as_view(), name='mine'),
    path('explore/', ExploreGardens.as_view(), name='explore'),
    path('explore/<int:pk>/', PublicGardenDetail.as_view(), name='public_detail'),
    path('<int:pk>/', OwnedGardenDetail.as_view(), name='detail'),
    path('<int:garden_pk>/plantings/', OwnedPlantings.as_view(), name='plantings'),
    path(
        '<int:garden_pk>/plantings/<int:planting_pk>/',
        OwnedPlantingDetail.as_view(),
        name='planting_detail',
    ),
]
