from django.urls import path

from forum.api_views import (
    forum_detail_api, forum_list_api, forum_answered_api, forum_vote_api,
    reply_create_api, reply_detail_api, reply_vote_api, forum_topics_api,
)

app_name = 'forum_api'

urlpatterns = [
    path('', forum_list_api, name='forum_list'),                # GET list, POST create
    path('<int:pk>/', forum_detail_api, name='forum_detail'),   # GET, PUT/PATCH, DELETE
    path('<int:pk>/vote/', forum_vote_api, name='forum_vote'),
    path('<int:pk>/answered/', forum_answered_api, name='forum_answered'),

    path('<int:pk>/replies/', reply_create_api, name='reply_create'),
    path('replies/<int:pk>/', reply_detail_api, name='reply_detail'),
    path('replies/<int:pk>/vote/', reply_vote_api, name='reply_vote'),

    path('topics/', forum_topics_api, name='forum_topics'),
]
