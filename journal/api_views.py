from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef
from django.http import QueryDict
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAuthenticatedOrReadOnly

from accounts.permissions import IsGrower, check_object_permissions
from accounts.api_views import NOT_AN_OBJECT
from accounts.views import form_errors
from journal.forms import MAX_PHOTOS, JournalEntryForm,JournalFilterForm
from journal.models import EntryPhoto, JournalEntry, PlantJournal
from journal.permissions import IsEntryOwnerOrReadOnly, IsPlantingOwnerOrReadOnly
from journal.serializers import (
    JournalEntrySerializer, JournalListItemSerializer, PlantDetailSerializer, PlantingSerializer,
)
from journal.views import delete_photos, journal_plants, save_new_photos
from gardens.models import Planting

PLANTS_PER_PAGE = 10
ENTRY_FIELDS = ('planting', 'date', 'time', 'height_cm', 'stage', 'health', 'observation')
EDIT_FIELDS = ('date', 'time', 'height_cm', 'stage', 'health', 'observation', 'remove_photos')
PHOTO_LINK_FIELDS = ('photo_1', 'photo_2', 'photo_3', 'photo_4', 'photo_5')


def public_journal():
    # True when the plant's journal is public. A plant with no journal row yet counts as private
    return Exists(PlantJournal.objects.filter(planting=OuterRef('pk'), is_public=True))


def choice_counts(plants, field, choices):
    # How many plants have each choice, with 0 for the ones no plant has. One query grouped
    # by the field; order_by() is cleared so the list's sort doesn't split the groups
    counts = {value: 0 for value, label in choices}
    for row in plants.values(field).annotate(n=Count('pk')).order_by():
        counts[row[field]] = row['n']
    return counts


@api_view(['GET'])
@permission_classes([IsGrower])
def journal_list_api(request):
    # q, plant and sort go through the website's filter form. Stage and health are left out,
    # because the phone can tick several of each and the form only keeps one
    params = request.query_params.copy()
    params.pop('stage', None)
    params.pop('health', None)
    form = JournalFilterForm(request.user, params)
    filters = dict(form.cleaned_data) if form.is_valid() else {}

    # Every ticked value that is one of the choices; a bad value is ignored
    stage_values = [value for value, label in JournalEntry.STAGE_CHOICES]
    health_values = [value for value, label in JournalEntry.HEALTH_CHOICES]
    filters['stage'] = [stage for stage in request.query_params.getlist('stage') if stage in stage_values]
    filters['health'] = [health for health in request.query_params.getlist('health') if health in health_values]

    plants = journal_plants(request.user, filters).annotate(is_public=public_journal())

    # The counts use the search and plant filters but not stage and health,
    # so the numbers next to the boxes don't change when you tick one
    base = journal_plants(request.user, {'q': filters.get('q'), 'plant': filters.get('plant')})
    counts = {
        'stage': choice_counts(base, 'latest_stage', JournalEntry.STAGE_CHOICES),
        'health': choice_counts(base, 'latest_health', JournalEntry.HEALTH_CHOICES),
    }

    # Bad page numbers are clamped, as on the website
    page = Paginator(plants, PLANTS_PER_PAGE).get_page(request.query_params.get('page'))

    # Load this page's latest entries with their photos in two queries, then hang each one on its plant
    latest_entries = JournalEntry.objects.prefetch_related('photos').in_bulk([planting.latest_id for planting in page])
    for planting in page:
        planting.latest = latest_entries[planting.latest_id]

    return Response({
        'count': page.paginator.count,
        'page': page.number,
        'num_pages': page.paginator.num_pages,
        'counts': counts,
        'results': JournalListItemSerializer(page.object_list, many=True, context={'request': request}).data,
    })

@api_view(['GET'])
@permission_classes([IsGrower])
def my_plants_api(request):
    # Every plant the grower owns, for the plant dropdown on the new entry form. Not paged,
    # because the dropdown needs them all, but in the same shape as the group's other lists
    plants = (
        Planting.objects.filter(garden__owner=request.user)
        .select_related('garden')
        .annotate(is_public=public_journal())
    )
    results = PlantingSerializer(plants, many=True).data
    return Response({'count': len(results), 'page': 1, 'num_pages': 1, 'results': results})


def check_can_view(request, planting):
    # Same rule as the website's plant_detail: the owner always, anyone else only if the garden
    # is public and its owner is still active. Returns whether this user is the owner.
    garden = planting.garden
    is_owner = garden.owner_id == request.user.pk
    if not is_owner and not (garden.is_public and garden.owner.is_active):
        raise PermissionDenied("You don't have access to this plant.")
    return is_owner


def entry_form_data(request, fields):
    # Turns the JSON or multipart body into data for JournalEntryForm. Returns (data, None), or (None, errors)
    if not isinstance(request.data, dict):
        return None, NOT_AN_OBJECT['errors']

    data = {name: request.data.get(name) for name in fields}

    if isinstance(request.data, QueryDict):
        # A multipart body (the one with photo files) sends each list item as its own field
        # with the same name, so getlist() collects them all
        urls = request.data.getlist('photo_urls')
        if 'remove_photos' in fields:
            data['remove_photos'] = request.data.getlist('remove_photos')
    else:
        urls = request.data.get('photo_urls') or []
        if not isinstance(urls, list):
            return None, {'photo_urls': ['Send the photo links as a list.']}

    # The website form has five hidden link fields, so the list of links fills photo_1 to photo_5
    if len(urls) > MAX_PHOTOS:
        return None, {'photo_urls': [f'You can add up to {MAX_PHOTOS} photos to one entry.']}
    for number, url in enumerate(urls, start=1):
        data[f'photo_{number}'] = url
    return data, None


def entry_errors(form):
    # The form's errors in the group's shape, with every photo message under photo_urls,
    # the field the phone sent, instead of photos or photo_1 to photo_5
    errors = form_errors(form)
    photo_messages = []
    for name in ('photos',) + PHOTO_LINK_FIELDS:
        photo_messages += errors.pop(name, [])
    if photo_messages:
        errors['photo_urls'] = photo_messages
    return errors


# No login needed to read, like the website's plant page; a token just tells us if you're the owner
@api_view(['GET'])
@permission_classes([AllowAny])
def plant_detail_api(request, planting_id):
    planting = get_object_or_404(
        Planting.objects.select_related('garden__owner').annotate(is_public=public_journal()),
        pk=planting_id,
    )
    is_owner = check_can_view(request, planting)

    # A private journal still shows the plant, but its entries only to the owner
    if is_owner or planting.is_public:
        entries = planting.journal_entries.prefetch_related('photos')
    else:
        entries = []

    serializer = PlantDetailSerializer(
        planting, context={'request': request, 'is_owner': is_owner, 'entries': entries},
    )
    return Response(serializer.data)


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticatedOrReadOnly, IsEntryOwnerOrReadOnly])
def entry_detail_api(request, entry_id):
    entry = get_object_or_404(
        JournalEntry.objects.select_related('planting__garden__owner').prefetch_related('photos'),
        pk=entry_id,
    )
    # Reading passes; PUT and DELETE give 403 unless this is your entry
    check_object_permissions(request, entry)

    if request.method == 'GET':
        is_owner = check_can_view(request, entry.planting)
        # On the plant page a private journal shows no entries, so one entry gives 403 here
        if not is_owner and not PlantJournal.objects.filter(planting=entry.planting, is_public=True).exists():
            raise PermissionDenied('This journal is private.')
        return Response(JournalEntrySerializer(entry, context={'request': request}).data)

    if request.method == 'DELETE':
        # Like the website's delete: the photo files go too, then the entry
        delete_photos(entry.photos.all())
        entry.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # PUT: the whole entry again, checked by the website's edit form
    data, errors = entry_form_data(request, EDIT_FIELDS)
    if errors:
        return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)
    form = JournalEntryForm(request.user, data=data, files=request.FILES, instance=entry)
    del form.fields['planting']   # same as edit_entry: the plant can't change
    if not form.is_valid():
        return Response({'errors': entry_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    form.save()
    delete_photos(form.cleaned_data['remove_photos'])
    save_new_photos(entry, form)
    # Load the entry again, because the photos loaded at the top are now out of date
    entry = JournalEntry.objects.prefetch_related('photos').get(pk=entry.pk)
    return Response(JournalEntrySerializer(entry, context={'request': request}).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsPlantingOwnerOrReadOnly])
def plant_visibility_api(request, planting_id):
    planting = get_object_or_404(Planting.objects.select_related('garden'), pk=planting_id)
    # Function views must run the owner check themselves: 403 if this isn't your plant
    check_object_permissions(request, planting)

    # Only a real true or false, so a typo like "yes" can't quietly make a journal public
    is_public = request.data.get('is_public') if isinstance(request.data, dict) else None
    if not isinstance(is_public, bool):
        return Response({'errors': {'is_public': ['Send true or false.']}}, status=status.HTTP_400_BAD_REQUEST)

    journal, _ = PlantJournal.objects.get_or_create(planting=planting)
    journal.is_public = is_public
    journal.save()

    # Same words as the website's toast, so the app can show them in a SnackBar
    state = 'public' if is_public else 'private'
    return Response({'is_public': journal.is_public, 'message': f'{planting.display_name} is now {state}'})


@api_view(['DELETE'])
@permission_classes([IsAuthenticated, IsPlantingOwnerOrReadOnly])
def plant_entries_delete_api(request, planting_id):
    planting = get_object_or_404(Planting.objects.select_related('garden'), pk=planting_id)
    # Function views must run the owner check themselves: 403 if this isn't your plant
    check_object_permissions(request, planting)

    # Same as the website: only the entries and their photos go, the plant and its journal stay
    delete_photos(EntryPhoto.objects.filter(entry__planting=planting))
    planting.journal_entries.all().delete()
    return Response({
        'message': 'Entries deleted',
        'detail': f"{planting.display_name}'s entries were removed. The plant stays in My gardens.",
    })


@api_view(['POST'])
@permission_classes([IsGrower])
def entry_create_api(request):
    data, errors = entry_form_data(request, ENTRY_FIELDS)
    if errors:
        return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)

    # The website's form, so the rules and messages are the same: only your own plants,
    # no future dates, not before the planting date, at most 5 photos, and the same photo file
    # checks. request.FILES has the uploaded photos, and it's empty for a JSON body
    form = JournalEntryForm(request.user, data=data, files=request.FILES)
    if not form.is_valid():
        return Response({'errors': entry_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    entry = form.save()
    save_new_photos(entry, form)
    # Same as the website: the plant gets a journal (private by default) with its first entry
    PlantJournal.objects.get_or_create(planting=entry.planting)
    return Response(JournalEntrySerializer(entry, context={'request': request}).data, status=status.HTTP_201_CREATED)