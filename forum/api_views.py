"""
GET    /api/forum/                  open to everyone, like the list page
POST   /api/forum/                  requires login, create a post
GET    /api/forum/<pk>/             requires login, like the discussion page
PUT    /api/forum/<pk>/             requires login, author only, edit a post
DELETE /api/forum/<pk>/             requires login, author only, delete a post
POST   /api/forum/<pk>/vote/        requires login, toggle upvote
POST   /api/forum/<pk>/answered/    requires login, author only, toggle answered

POST   /api/forum/<pk>/replies/       requires login, add a reply
PUT    /api/forum/replies/<pk>/       requires login, author only, edit a reply
DELETE /api/forum/replies/<pk>/       requires login, author only, delete a reply
POST   /api/forum/replies/<pk>/vote/  requires login, toggle upvote

GET    /api/forum/topics/             open to everyone, the topic choices
"""
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from forum.forms import ForumForm, ReplyForm
from forum.models import Forum, ForumVote, Reply, ReplyVote
from forum.serializers import ForumDetailSerializer, ForumMemberSerializer, ForumVisitorSerializer, ReplySerializer
from forum.views import FORUM_SORTS, FORUMS_PER_PAGE, REPLY_SORTS, _reply_sort, _toggle_vote, _with_votes


def _error(message, code):
    return Response({'errors': {'__all__': [message]}}, status=code)


def _form_errors(form):
    # {"title": ["Title can’t be empty"], ...}
    return {field: list(errors) for field, errors in form.errors.items()}


NOT_AN_OBJECT = 'Send the fields as a JSON object or form data.'


def _forum_detail_response(request, pk, code=status.HTTP_200_OK):
    # One place that builds the full post (with replies), used by GET, create and edit
    forum = _with_votes(
        Forum.objects.select_related('author__profile').annotate(reply_count=Count('replies', distinct=True)),
        request.user, ForumVote, 'forum',
    ).filter(pk=pk).first()
    if forum is None:
        return _error('This post does not exist.', status.HTTP_404_NOT_FOUND)

    replies = _with_votes(
        forum.replies.select_related('author__profile'), request.user, ReplyVote, 'reply',
    ).order_by(*REPLY_SORTS[_reply_sort(request)])

    serializer = ForumDetailSerializer(forum, context={'request': request, 'replies': replies})
    return Response(serializer.data, status=code)

def _filtered_forums(request):
    # Same query string rules as forum_list: bad values fall back to the default
    params = request.query_params
    user = request.user
    q = params.get('q', '').strip()[:100]
    sort = params.get('sort', 'newest')
    if sort not in FORUM_SORTS:
        sort = 'newest'
    topic = params.get('topic', '')
    if topic not in Forum.Topic.values:
        topic = ''
    show = params.get('show', '')
    if show not in ('answered', 'unanswered', 'mine') or (show == 'mine' and not user.is_authenticated):
        show = ''

    forums = Forum.objects.all()
    for word in q.split():
        match = Q(title__icontains=word)
        if user.is_authenticated:   # visitors only search titles
            match |= Q(description__icontains=word)
        forums = forums.filter(match)

    if show == 'answered':
        forums = forums.filter(is_answered=True)
    elif show == 'unanswered':
        forums = forums.filter(is_answered=False)
    elif show == 'mine':
        forums = forums.filter(author=user)
    if topic:
        forums = forums.filter(topic=topic)

    return _with_votes(
        forums.select_related('author__profile').annotate(reply_count=Count('replies', distinct=True)),
        user, ForumVote, 'forum',
    ).order_by(*FORUM_SORTS[sort])


# No @authentication_classes, so the project defaults apply: a token or a website session
@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticatedOrReadOnly])
def forum_list_api(request):
    if request.method == 'POST':
        return _forum_create(request)
    
    # Bad page numbers are clamped, as on the website
    page = Paginator(_filtered_forums(request), FORUMS_PER_PAGE).get_page(request.query_params.get('page'))

    # Visitors get the same fields the list page shows them
    serializer_class = ForumMemberSerializer if request.user.is_authenticated else ForumVisitorSerializer
    return Response({
        'count': page.paginator.count,
        'page': page.number,
        'num_pages': page.paginator.num_pages,
        'results': serializer_class(page.object_list, many=True, context={'request': request}).data,
    })


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def forum_detail_api(request, pk):
    if request.method == 'PUT':
        return _forum_update(request, pk)
    if request.method == 'DELETE':
        return _forum_delete(request, pk)
    return _forum_detail_response(request, pk)


def _forum_create(request):
    if not isinstance(request.data, dict):
        return _error(NOT_AN_OBJECT, status.HTTP_400_BAD_REQUEST)

    form = ForumForm(request.data, request.FILES)
    if not form.is_valid():
        return Response({'errors': _form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    forum = form.save(commit=False)
    forum.author = request.user
    forum.save()
    return _forum_detail_response(request, forum.pk, status.HTTP_201_CREATED)


def _forum_update(request, pk):
    forum = Forum.objects.filter(pk=pk).first()
    if forum is None:
        return _error('This post does not exist.', status.HTTP_404_NOT_FOUND)
    if forum.author_id != request.user.pk:
        return _error('You can only edit your own posts.', status.HTTP_403_FORBIDDEN)
    if not isinstance(request.data, dict):
        return _error(NOT_AN_OBJECT, status.HTTP_400_BAD_REQUEST)

    # title, description and topic are always required (full update).
    # image is optional; send remove_image=true to delete the current one.
    form = ForumForm(request.data, request.FILES, instance=forum)
    if not form.is_valid():
        return Response({'errors': _form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    if form.has_changed():
        form.save()
    return _forum_detail_response(request, pk)


def _forum_delete(request, pk):
    forum = Forum.objects.filter(pk=pk).first()
    if forum is None:
        return _error('This post does not exist.', status.HTTP_404_NOT_FOUND)
    if forum.author_id != request.user.pk:
        return _error('You can only delete your own posts.', status.HTTP_403_FORBIDDEN)

    image = forum.image
    forum.delete()                 # replies and votes go with it (CASCADE)
    image.delete(save=False)       # remove the file from media/forum/
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def forum_vote_api(request, pk):
    forum = Forum.objects.filter(pk=pk).first()
    if forum is None:
        return _error('This post does not exist.', status.HTTP_404_NOT_FOUND)

    voted = _toggle_vote(request.user, ForumVote, 'forum', forum)
    return Response({'voted': voted, 'count': forum.votes.count()})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def forum_answered_api(request, pk):
    forum = Forum.objects.filter(pk=pk).first()
    if forum is None:
        return _error('This post does not exist.', status.HTTP_404_NOT_FOUND)
    if forum.author_id != request.user.pk:
        return _error('Only the author can mark a post as answered.', status.HTTP_403_FORBIDDEN)

    new_value = not forum.is_answered
    Forum.objects.filter(pk=pk).update(is_answered=new_value)
    return Response({'is_answered': new_value})

def _reply_response(request, pk, code=status.HTTP_200_OK):
    reply = _with_votes(
        Reply.objects.select_related('author__profile'), request.user, ReplyVote, 'reply',
    ).get(pk=pk)
    return Response(ReplySerializer(reply, context={'request': request}).data, status=code)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reply_create_api(request, pk):
    forum = Forum.objects.filter(pk=pk).first()
    if forum is None:
        return _error('This post does not exist.', status.HTTP_404_NOT_FOUND)
    if not isinstance(request.data, dict):
        return _error(NOT_AN_OBJECT, status.HTTP_400_BAD_REQUEST)

    form = ReplyForm(request.data)
    if not form.is_valid():
        return Response({'errors': _form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    reply = form.save(commit=False)
    reply.forum = forum
    reply.author = request.user
    reply.save()
    return _reply_response(request, reply.pk, status.HTTP_201_CREATED)


@api_view(['PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def reply_detail_api(request, pk):
    reply = Reply.objects.filter(pk=pk).first()
    if reply is None:
        return _error('This answer does not exist.', status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        if reply.author_id != request.user.pk:
            return _error('You can only delete your own answers.', status.HTTP_403_FORBIDDEN)
        reply.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # PUT
    if reply.author_id != request.user.pk:
        return _error('You can only edit your own answers.', status.HTTP_403_FORBIDDEN)
    if not isinstance(request.data, dict):
        return _error(NOT_AN_OBJECT, status.HTTP_400_BAD_REQUEST)

    form = ReplyForm(request.data, instance=reply)
    if not form.is_valid():
        return Response({'errors': _form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    if form.has_changed():
        form.save()
    return _reply_response(request, pk)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reply_vote_api(request, pk):
    reply = Reply.objects.filter(pk=pk).first()
    if reply is None:
        return _error('This answer does not exist.', status.HTTP_404_NOT_FOUND)

    voted = _toggle_vote(request.user, ReplyVote, 'reply', reply)
    return Response({'voted': voted, 'count': reply.votes.count()})


# Static list, so a stale token in the request is ignored instead of giving 401
@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def forum_topics_api(request):
    return Response({'topics': [{'value': value, 'label': label} for value, label in Forum.Topic.choices]})