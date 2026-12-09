from django.core.paginator import Paginator
from django.db.models import Count, Q, Value
from django.db.models.functions import Coalesce, Lower, NullIf
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.api_views import NOT_AN_OBJECT
from accounts.permissions import IsGrower, check_object_permissions
from accounts.views import form_errors
from care.forms import CareSettingsForm, CareTaskForm, StatusForm, TaskFilterForm
from care.models import CareSettings, CareTask
from care.permissions import IsTaskOwnerOrReadOnly
from care.planning import best_times, today_card
from care.serializers import (
    SETTINGS_FIELDS, CareSettingsSerializer, CareTaskSerializer, PlantingSerializer)
from weather.services import forecast_for_user, mark_good

TASKS_PER_PAGE = 10
TASK_FIELDS = ('activity', 'planting', 'title', 'target_date', 'target_time', 'notes', 'status')


def owned_task(request, pk):
    # Someone else's task is a 404, never a peek at it, exactly as on the website
    task = get_object_or_404(CareTask.objects.select_related('planting__garden'), pk=pk, owner=request.user)
    # The queryset already keeps others out; this is the object check a function view has to run itself
    check_object_permissions(request, task)
    return task


def task_form_data(request, task=None):
    # Turns the JSON body into data for CareTaskForm. Returns (data, None), or (None, errors)
    if not isinstance(request.data, dict):
        return None, NOT_AN_OBJECT['errors']

    data = {name: request.data.get(name) for name in TASK_FIELDS}
    # The website's form always sends one: a new task starts as "To do", an edit keeps what it has
    if data['status'] is None:
        data['status'] = task.status if task else CareTask.Status.TODO
    return data, None


def filtered_tasks(request):
    """The list page's filters, sorts and counts, as (tasks, totals)."""
    # Mirrored from care/views.py on purpose, not pulled out into a shared helper: the website
    # is already handed in, so its view stays untouched
    form = TaskFilterForm(request.query_params)
    form.is_valid()
    chosen = form.cleaned_data.get('status') or 'todo'
    sort = form.cleaned_data.get('sort') or 'soonest'

    tasks = CareTask.objects.filter(owner=request.user)
    # The counts behind the app's tabs: always every task, never only the filtered ones
    totals = tasks.aggregate(
        all=Count('id'),
        todo=Count('id', filter=Q(status=CareTask.Status.TODO)),
        in_progress=Count('id', filter=Q(status=CareTask.Status.IN_PROGRESS)),
        completed=Count('id', filter=Q(status=CareTask.Status.COMPLETED)),
    )
    if chosen != 'all':
        tasks = tasks.filter(status=chosen)
    order = {
        'latest': ('-target_date', '-target_time', '-id'),
        'plant': (Lower(Coalesce(NullIf('planting__name', Value('')), 'planting__crop')), 'target_date', 'id'),
        'newest': ('-created_at', '-id'),
    }.get(sort, ('target_date', 'target_time', 'id'))
    return tasks.select_related('planting__garden').order_by(*order), totals


@api_view(['GET', 'POST'])
@permission_classes([IsGrower])
def task_list_api(request):
    if request.method == 'POST':
        return task_create(request)

    tasks, totals = filtered_tasks(request)
    # Bad page numbers are clamped, as on the website
    page = Paginator(tasks, TASKS_PER_PAGE).get_page(request.query_params.get('page'))
    return Response({
        'count': page.paginator.count,
        'page': page.number,
        'num_pages': page.paginator.num_pages,
        'totals': totals,
        'results': CareTaskSerializer(page.object_list, many=True, context={'request': request}).data,
    })


def task_create(request):
    data, errors = task_form_data(request)
    if errors:
        return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)

    # The website's form, so the rules and messages are the same: only your own plantings,
    # and a blank title becomes the activity and the plant, like "Water Cherry tomato"
    form = CareTaskForm(data, user=request.user)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    task = form.save(commit=False)
    task.owner = request.user   # the owner comes from the token, never from the body
    task.save()
    return Response(CareTaskSerializer(task, context={'request': request}).data, status=status.HTTP_201_CREATED)


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsGrower, IsTaskOwnerOrReadOnly])
def task_detail_api(request, pk):
    task = owned_task(request, pk)

    if request.method == 'DELETE':
        task.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # PUT: the whole task again, checked by the website's form
    if request.method == 'PUT':
        data, errors = task_form_data(request, task)
        if errors:
            return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)
        form = CareTaskForm(data, instance=task, user=request.user)
        if not form.is_valid():
            return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)
        task = form.save()

    return Response(CareTaskSerializer(task, context={'request': request}).data)


@api_view(['POST'])
@permission_classes([IsGrower, IsTaskOwnerOrReadOnly])
def task_status_api(request, pk):
    task = owned_task(request, pk)
    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)

    # Same one-field form as the website's status buttons, so "done" is refused there and here
    form = StatusForm({'status': request.data.get('status')})
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    task.status = form.cleaned_data['status']
    task.save(update_fields=['status', 'updated_at'])
    return Response(CareTaskSerializer(task, context={'request': request}).data)


@api_view(['GET'])
@permission_classes([IsGrower])
def my_plantings_api(request):
    # Straight off the website's form, so the app's picker holds exactly what the dropdown holds.
    # Not paged, because the picker needs them all, but in the same shape as the group's other lists
    plantings = CareTaskForm(user=request.user).fields['planting'].queryset
    results = PlantingSerializer(plantings, many=True, context={'request': request}).data
    return Response({'count': len(results), 'page': 1, 'num_pages': 1, 'results': results})


@api_view(['GET', 'PUT'])
@permission_classes([IsGrower])
def care_settings_api(request):
    # for_user writes the row with the defaults on the first read, as opening a Plant care page does
    care_settings = CareSettings.for_user(request.user)

    if request.method == 'PUT':
        if not isinstance(request.data, dict):
            return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)
        data = {name: request.data.get(name) for name in SETTINGS_FIELDS}
        form = CareSettingsForm(data, instance=care_settings)
        if not form.is_valid():
            return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)
        care_settings = form.save()

    return Response(CareSettingsSerializer(care_settings, context={'request': request}).data)


def slot_data(slot):
    # One forecast hour, with the same readings the website's hour chips show
    return {
        'time': slot['time'].isoformat(),
        'temp': slot['temp'],
        'rain_mm': slot['rain_mm'],
        'wind_kmh': slot['wind_kmh'],
        'kind': slot['kind'],
        'description': slot['description'],
        'good': slot['good'],
    }


def window_data(window):
    # One "best times" window from the task form, flattened into what the app needs
    return {
        'label': window['label'],
        'date': window['date'].isoformat(),
        'time': f'{window["time"]:%H:%M}',
        'temp': window['temp'],
        'rain_mm': window['rain_mm'],
        'kind': window['kind'],
        'description': window['description'],
    }


@api_view(['GET'])
@permission_classes([IsGrower])
def care_weather_api(request):
    care_settings = CareSettings.for_user(request.user)
    # forecast_for_user never raises, so a silent BMKG gives 200 with available false and empty
    # lists, the same as the list page showing its "weather is unavailable" card
    weather = forecast_for_user(request.user)
    limits = (care_settings.max_rain_mm, care_settings.max_temp_c, care_settings.max_wind_kmh)
    card = today_card(weather, care_settings)
    return Response({
        'available': weather['available'],
        'error': weather['error'],
        # The village from the grower's profile and when BMKG was last read,
        # the two the website's card names above the hours
        'location_name': weather['location_name'],
        'fetched_at': weather['fetched_at'].isoformat() if weather['fetched_at'] else None,
        'today': {
            'summary': card['summary'],
            'rain': card['rain'],
            'slots': [slot_data(slot) for slot in card['slots']],
        },
        # The "Next 2 days" hours, green by the same limits
        'later': [slot_data(slot) for slot in mark_good(weather['later'], *limits)],
        'best_times': [window_data(window) for window in best_times(weather, care_settings)],
    })
