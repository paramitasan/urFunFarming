from django.utils import timezone
from rest_framework import serializers

from gardens.models import Garden, Planting


class PhotoSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    def get_image_url(self, obj):
        if obj.photo:
            return self.context['request'].build_absolute_uri(obj.photo.url)
        return obj.photo_url or None


class PlantingSerializer(PhotoSerializer):
    display_name = serializers.CharField(read_only=True)
    method = serializers.CharField(read_only=True)
    day_number = serializers.IntegerField(read_only=True)
    journal_entry_count = serializers.IntegerField(read_only=True)
    journal_is_public = serializers.BooleanField(read_only=True)

    class Meta:
        model = Planting
        fields = (
            'id', 'garden', 'name', 'crop', 'planting_date', 'growing_method',
            'display_name', 'method', 'day_number', 'image_url',
            'journal_entry_count', 'journal_is_public', 'created_at', 'updated_at',
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get('owner_view') and not data.get('journal_is_public'):
            data['journal_entry_count'] = 0
        return data


class OwnedPlantingSerializer(PlantingSerializer):
    class Meta(PlantingSerializer.Meta):
        fields = (*PlantingSerializer.Meta.fields, 'photo_url')


class PublicGardenSerializer(PhotoSerializer):
    owner = serializers.SerializerMethodField()
    planting_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Garden
        fields = (
            'id', 'name', 'location', 'growing_method', 'public_summary', 'is_public',
            'image_url', 'owner', 'planting_count', 'created_at', 'updated_at',
        )

    def get_owner(self, obj):
        profile = getattr(obj.owner, 'profile', None)
        return {
            'username': obj.owner.username,
            'display_name': getattr(profile, 'display_name', '') or obj.owner.username,
            'area': getattr(profile, 'area', ''),
            'member_since': timezone.localdate(obj.owner.date_joined).isoformat(),
        }


class OwnedGardenSerializer(PublicGardenSerializer):
    class Meta(PublicGardenSerializer.Meta):
        fields = (*PublicGardenSerializer.Meta.fields, 'private_notes', 'photo_url')
