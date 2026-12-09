from rest_framework import serializers

from care.forms import PlantingChoiceField
from care.models import CareSettings, CareTask
from gardens.models import Planting

SETTINGS_FIELDS = ('max_rain_mm', 'max_temp_c', 'max_wind_kmh')

# The website's dropdown field, borrowed for its label text so app and website read the same
PLANTING_FIELD = PlantingChoiceField(queryset=Planting.objects.none())


class PlantingSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField()
    garden_name = serializers.CharField(source='garden.name', read_only=True)

    class Meta:
        model = Planting
        fields = ('id', 'label', 'display_name', 'garden_name')
        read_only_fields = fields

    def get_label(self, planting):
        return PLANTING_FIELD.label_from_instance(planting)


class CareTaskSerializer(serializers.ModelSerializer):
    planting_label = serializers.SerializerMethodField()
    activity_label = serializers.CharField(source='get_activity_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    # 07:00, not 07:00:00, the same way the website's time field shows it
    target_time = serializers.TimeField(format='%H:%M', read_only=True)

    class Meta:
        model = CareTask
        fields = (
            'id', 'planting', 'planting_label', 'activity', 'activity_label', 'title',
            'target_date', 'target_time', 'notes', 'status', 'status_label',
            'created_at', 'updated_at',
        )
        read_only_fields = fields

    def get_planting_label(self, task):
        return PLANTING_FIELD.label_from_instance(task.planting)


class CareSettingsSerializer(serializers.ModelSerializer):
    # Numbers, not strings like "2.0": the app compares them with its own readings
    max_rain_mm = serializers.DecimalField(max_digits=4, decimal_places=1, coerce_to_string=False, read_only=True)
    max_temp_c = serializers.DecimalField(max_digits=4, decimal_places=1, coerce_to_string=False, read_only=True)
    max_wind_kmh = serializers.DecimalField(max_digits=4, decimal_places=1, coerce_to_string=False, read_only=True)
    defaults = serializers.SerializerMethodField()

    class Meta:
        model = CareSettings
        fields = ('max_rain_mm', 'max_temp_c', 'max_wind_kmh', 'defaults', 'updated_at')
        read_only_fields = fields

    def get_defaults(self, care_settings):
        # What "Reset to defaults" fills in, read off the model so the app and
        # the website's reset button can never drift apart
        return {name: float(CareSettings._meta.get_field(name).default) for name in SETTINGS_FIELDS}
