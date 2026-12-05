from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated

from accounts.permissions import IsGrower, check_object_permissions
from journal.forms import JournalFilterForm
from journal.models import JournalEntry, PlantJournal
from journal.permissions import IsEntryOwnerOrReadOnly, IsPlantingOwnerOrReadOnly
from journal.serializers import (
    JournalEntrySerializer, JournalListItemSerializer, PlantDetailSerializer, PlantingSerializer,
)
from journal.views import journal_plants
from gardens.models import Planting

PLANTS_PER_PAGE = 10


def public_journal():
    # True when the plant's journal is public. A plant with no journal row yet counts as private
    return Exists(PlantJournal.objects.filter(planting=OuterRef('pk'), is_public=True))

@api_view(['GET'])
@permission_classes([IsGrower])
def journal_list_api(request):
    # Same filters as the website list; a bad value (not one of the choices) is ignored
    form = JournalFilterForm(request.user, request.query_params)
    filters = form.cleaned_data if form.is_valid() else {}
    plants = journal_plants(request.user, filters).annotate(is_public=public_journal())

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


# Reading one entry follows the plant page's rules. Piece 4 adds PUT and DELETE to this view
@api_view(['GET'])
@permission_classes([AllowAny])
def entry_detail_api(request, entry_id):
    entry = get_object_or_404(
        JournalEntry.objects.select_related('planting__garden__owner').prefetch_related('photos'),
        pk=entry_id,
    )
    is_owner = check_can_view(request, entry.planting)
    # On the plant page a private journal shows no entries, so one entry gives 403 here
    if not is_owner and not PlantJournal.objects.filter(planting=entry.planting, is_public=True).exists():
        raise PermissionDenied('This journal is private.')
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