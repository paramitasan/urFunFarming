from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.api_views import NOT_AN_OBJECT
from accounts.permissions import IsGrower
from accounts.views import form_errors
from gardens.forms import GardenForm, GardenListFilterForm
from gardens.models import Garden
from gardens.serializers import OwnedGardenSerializer
from gardens.views import _search_gardens


def _owner_gardens(user):
    return Garden.objects.filter(owner=user)


def _with_planting_count(gardens):
    return gardens.select_related('owner__profile').annotate(
        planting_count=Count('plantings', distinct=True),
    )


def _owner_data(request, garden):
    return OwnedGardenSerializer(garden, context={'request': request}).data


def _save_garden(request, garden=None):
    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)

    data = dict(request.data.items())
    if garden is not None:
        # Leaving the photo fields out of an edit keeps the current source.
        data.setdefault('photo_url', garden.photo_url)
    form = GardenForm(data, request.FILES, instance=garden)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    saved = form.save(commit=False)
    if garden is None:
        saved.owner = request.user
        saved.planting_count = 0
    saved.save()
    code = status.HTTP_201_CREATED if garden is None else status.HTTP_200_OK
    return Response(_owner_data(request, saved), status=code)


@method_decorator(never_cache, name='dispatch')
class GardenEndpoint(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]


class CreateGarden(GardenEndpoint):
    permission_classes = [IsGrower]

    def post(self, request):
        return _save_garden(request)


class MyGardens(GardenEndpoint):
    def get(self, request):
        form = GardenListFilterForm(request.query_params)
        if not form.is_valid():
            return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

        gardens = _owner_gardens(request.user)
        locations = list(gardens.order_by('location').values_list('location', flat=True).distinct())
        query = form.cleaned_data['q']
        location = form.cleaned_data['location']
        visibility = form.cleaned_data['visibility']
        if query:
            gardens = _search_gardens(gardens, query)
        if location:
            gardens = gardens.filter(location=location)

        counts = gardens.aggregate(
            total=Count('id'),
            public=Count('id', filter=Q(is_public=True)),
            private=Count('id', filter=Q(is_public=False)),
        )
        if visibility:
            gardens = gardens.filter(is_public=visibility == 'public')
        order = {
            'oldest': ('created_at', 'id'),
            'name': (Lower('name'), 'id'),
        }.get(form.cleaned_data['sort'], ('-created_at', '-id'))
        results = OwnedGardenSerializer(
            _with_planting_count(gardens).order_by(*order),
            many=True,
            context={'request': request},
        ).data
        return Response({
            'count': len(results),
            'results': results,
            'locations': locations,
            'visibility_counts': counts,
        })


class OwnedGardenDetail(GardenEndpoint):
    def garden(self, request, pk):
        return get_object_or_404(_with_planting_count(_owner_gardens(request.user)), pk=pk)

    def get(self, request, pk):
        return Response(_owner_data(request, self.garden(request, pk)))

    def put(self, request, pk):
        return _save_garden(request, self.garden(request, pk))

    def delete(self, request, pk):
        self.garden(request, pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
