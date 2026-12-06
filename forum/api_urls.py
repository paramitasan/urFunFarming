from django.urls import path

from forum.api_views import (
    forum_detail_api, forum_list_api, forum_answered_api, forum_vote_api,
)

app_name = 'forum_api'

urlpatterns = [
    path('', forum_list_api, name='forum_list'),                # GET list, POST create
    path('<int:pk>/', forum_detail_api, name='forum_detail'),   # GET, PUT/PATCH, DELETE
    path('<int:pk>/vote/', forum_vote_api, name='forum_vote'),
    path('<int:pk>/answered/', forum_answered_api, name='forum_answered'),
]
