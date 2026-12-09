from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.api_views import NOT_AN_OBJECT
from accounts.permissions import IsGrower
from accounts.views import form_errors
from gardens.forms import GardenExploreFilterForm, GardenForm, GardenListFilterForm, PlantingForm
from gardens.models import Garden, Planting
from gardens.serializers import (
    OwnedGardenSerializer, OwnedPlantingSerializer, PlantingSerializer, PublicGardenSerializer,
)
from gardens.views import (
    _filtered_plantings, _owned_garden, _public_gardens, _search_gardens, _with_journal_metadata,
)


def _owner_gardens(user):
    return Garden.objects.filter(owner=user)


def _with_planting_count(gardens):
    return gardens.select_related('owner__profile').annotate(
        planting_count=Count('plantings', distinct=True),
    )


def _garden_order(sort):
    return {
        'oldest': ('created_at', 'id'),
        'name': (Lower('name'), 'id'),
    }.get(sort, ('-created_at', '-id'))


def _owner_data(request, garden):
    return OwnedGardenSerializer(garden, context={'request': request}).data


def _validated_photo_form(request, form_class, instance=None):
    if not isinstance(request.data, dict):
        raise ValidationError(NOT_AN_OBJECT)

    data = dict(request.data.items())
    if instance is not None:
        # Leaving the photo fields out of an edit keeps the current source.
        data.setdefault('photo_url', instance.photo_url)
    form = form_class(data, request.FILES, instance=instance)
    if not form.is_valid():
        raise ValidationError({'errors': form_errors(form)})
    return form


def _save_garden(request, garden=None):
    form = _validated_photo_form(request, GardenForm, garden)
    saved = form.save(commit=False)
    if garden is None:
        saved.owner = request.user
        saved.planting_count = 0
    saved.save()
    code = status.HTTP_201_CREATED if garden is None else status.HTTP_200_OK
    return Response(_owner_data(request, saved), status=code)


def _owned_planting_data(request, planting):
    return OwnedPlantingSerializer(
        planting, context={'request': request, 'owner_view': True},
    ).data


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
        results = OwnedGardenSerializer(
            _with_planting_count(gardens).order_by(*_garden_order(form.cleaned_data['sort'])),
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


class ExploreGardens(GardenEndpoint):
    permission_classes = [AllowAny]

    def get(self, request):
        form = GardenExploreFilterForm(request.query_params)
        if not form.is_valid():
            return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

        gardens = _public_gardens()
        if request.user.is_authenticated:
            gardens = gardens.exclude(owner=request.user)
        locations = list(gardens.order_by('location').values_list('location', flat=True).distinct())
        methods = list(gardens.order_by('growing_method').values_list('growing_method', flat=True).distinct())

        query = form.cleaned_data['q']
        location = form.cleaned_data['location']
        method = form.cleaned_data['method']
        if query:
            gardens = _search_gardens(gardens, query)
        if location:
            gardens = gardens.filter(location=location)
        if method:
            gardens = gardens.filter(growing_method=method)
        results = PublicGardenSerializer(
            _with_planting_count(gardens).order_by(*_garden_order(form.cleaned_data['sort'])),
            many=True,
            context={'request': request},
        ).data
        return Response({'count': len(results), 'results': results, 'locations': locations, 'methods': methods})


class PublicGardenDetail(GardenEndpoint):
    permission_classes = [AllowAny]

    def get(self, request, pk):
        if request.user.is_authenticated and _owner_gardens(request.user).filter(pk=pk).exists():
            return redirect('gardens:gardens_api:detail', pk=pk)

        garden = get_object_or_404(_with_planting_count(_public_gardens()), pk=pk)
        form, plantings, count, methods = _filtered_plantings(garden, request.query_params)
        if not form.is_valid():
            return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

        context = {'request': request}
        return Response({
            **PublicGardenSerializer(garden, context=context).data,
            'plantings': PlantingSerializer(plantings, many=True, context=context).data,
            'filtered_planting_count': count,
            'planting_methods': methods,
        })


class OwnedPlantings(GardenEndpoint):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsGrower()]
        return super().get_permissions()

    def get(self, request, garden_pk):
        garden = _owned_garden(request, garden_pk)
        form, plantings, count, methods = _filtered_plantings(garden, request.query_params)
        if not form.is_valid():
            return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)
        results = OwnedPlantingSerializer(
            plantings, many=True, context={'request': request, 'owner_view': True},
        ).data
        return Response({'count': count, 'results': results, 'methods': methods})

    def post(self, request, garden_pk):
        garden = _owned_garden(request, garden_pk)
        form = _validated_photo_form(request, PlantingForm)
        planting = form.save(commit=False)
        planting.garden = garden
        planting.save()
        planting.journal_entry_count = 0
        planting.journal_is_public = False
        return Response(_owned_planting_data(request, planting), status=status.HTTP_201_CREATED)


class OwnedPlantingDetail(GardenEndpoint):
    def planting(self, request, garden_pk, planting_pk):
        return get_object_or_404(
            _with_journal_metadata(Planting.objects.select_related('garden')),
            pk=planting_pk,
            garden_id=garden_pk,
            garden__owner=request.user,
        )

    def get(self, request, garden_pk, planting_pk):
        return Response(_owned_planting_data(request, self.planting(request, garden_pk, planting_pk)))

    def put(self, request, garden_pk, planting_pk):
        planting = self.planting(request, garden_pk, planting_pk)
        form = _validated_photo_form(request, PlantingForm, planting)
        return Response(_owned_planting_data(request, form.save()))

    def delete(self, request, garden_pk, planting_pk):
        self.planting(request, garden_pk, planting_pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
