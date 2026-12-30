from rest_framework import serializers
from journal.models import EntryPhoto, JournalEntry
from gardens.models import Planting
from journal.views import display_name as grower_display_name


class EntryPhotoSerializer(serializers.ModelSerializer):
    src = serializers.SerializerMethodField()

    class Meta:
        model = EntryPhoto
        fields = ("id", "src")
        read_only_fields = fields

    def get_src(self, photo):
        request = self.context.get('request')
        if photo.image and request is not None:
            return request.build_absolute_uri(photo.image.url)
        return photo.src

class JournalEntrySerializer(serializers.ModelSerializer):
    stage_label = serializers.CharField(source='get_stage_display', read_only=True)
    health_label = serializers.CharField(source='get_health_display', read_only=True)
    height_cm = serializers.DecimalField(max_digits=6, decimal_places=2, coerce_to_string=False, read_only=True)
    photos = EntryPhotoSerializer(many=True, read_only=True)

    class Meta:
        model = JournalEntry
        fields = (
            'id', 'planting', 'date', 'time', 'height_cm', 'stage', 'stage_label',
            'health', 'health_label', 'observation', 'photos', 'created_at', 'updated_at',
        )
        read_only_fields = fields


class PlantingSerializer(serializers.ModelSerializer):
    garden_id = serializers.IntegerField(read_only=True)
    garden_name = serializers.CharField(source='garden.name', read_only=True)
    is_public = serializers.BooleanField(read_only=True)

    class Meta:
        model = Planting
        fields = ('id', 'display_name', 'garden_id', 'garden_name', 'planting_date', 'is_public')
        read_only_fields = fields

class JournalListItemSerializer(PlantingSerializer):
    entry_count = serializers.IntegerField(read_only=True)
    latest_entry = JournalEntrySerializer(source='latest', read_only=True)

    class Meta(PlantingSerializer.Meta):
        fields = PlantingSerializer.Meta.fields + ('entry_count', 'latest_entry')
        read_only_fields = fields


class PlantDetailSerializer(PlantingSerializer):
    grower_name = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()
    entries = serializers.SerializerMethodField()

    class Meta(PlantingSerializer.Meta):
        fields = PlantingSerializer.Meta.fields + ('day_number', 'grower_name', 'is_owner', 'entries')
        read_only_fields = fields

    def get_grower_name(self, planting):
        return grower_display_name(planting.garden.owner)

    def get_is_owner(self, planting):
        return self.context['is_owner']

    def get_entries(self, planting):
        return JournalEntrySerializer(self.context['entries'], many=True, context=self.context).data