from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.permissions import IsGrower
from journal.forms import JournalFilterForm
from journal.models import JournalEntry, PlantJournal
from journal.serializers import JournalListItemSerializer, PlantingSerializer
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