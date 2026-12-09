from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone
from django.utils.html import strip_tags

from gardens.models import Planting
from journal.models import EntryPhoto, JournalEntry

MAX_PHOTOS = 5
MAX_PHOTO_SIZE = 5 * 1024 * 1024  # 5 MB
PHOTO_FORMATS = ('JPEG', 'PNG', 'WEBP')
PHOTO_ERROR = 'Use a JPG, PNG or WEBP under 5 MB.'


def when(entry):
    # An entry's date and time for error messages, like "5 Dec 2026, 07:15"
    return f'{entry.date.day} {entry.date:%b %Y}, {entry.time:%H:%M}'


class MultipleFileInput(forms.ClearableFileInput):
    # Lets the file picker select more than one photo at once
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    # Checks every chosen file like a normal ImageField and returns them as a list
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            return [single_file_clean(file, initial) for file in data]
        return [single_file_clean(data, initial)] if data else []


class JournalEntryForm(forms.ModelForm):
    photos = MultipleImageField(
        required=False,
        widget=MultipleFileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}),
        error_messages={'invalid_image': PHOTO_ERROR, 'invalid_extension': PHOTO_ERROR},
    )
    photo_1 = forms.URLField(required=False, max_length=500, assume_scheme='https', widget=forms.HiddenInput)
    photo_2 = forms.URLField(required=False, max_length=500, assume_scheme='https', widget=forms.HiddenInput)
    photo_3 = forms.URLField(required=False, max_length=500, assume_scheme='https', widget=forms.HiddenInput)
    photo_4 = forms.URLField(required=False, max_length=500, assume_scheme='https', widget=forms.HiddenInput)
    photo_5 = forms.URLField(required=False, max_length=500, assume_scheme='https', widget=forms.HiddenInput)

    # On the edit page, the saved photos the grower ticked to remove
    remove_photos = forms.ModelMultipleChoiceField(
        queryset=EntryPhoto.objects.none(), required=False, widget=forms.CheckboxSelectMultiple,
    )

    # Photos the entry already has, so the total stays at 5 or less
    kept_photos = 0

    class Meta:
        model = JournalEntry
        fields = ('planting', 'date', 'time', 'height_cm', 'stage', 'health', 'observation')
        labels = {
            'planting': 'Plant',
            'height_cm': 'Height',
            'stage': 'Growth stage',
            'health': 'Plant health',
        }
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date'}),
            'time': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'height_cm': forms.NumberInput(attrs={'min': 0, 'step': '0.01', 'placeholder': '0'}),
            'stage': forms.RadioSelect,
            'health': forms.RadioSelect,
            'observation': forms.Textarea(attrs={
                'rows': 5,
                'placeholder': 'What did you notice? New leaves, flowers, fruit, pests, color changes...',
            }),
        }
        error_messages = {
            'planting': {'required': 'Please choose a plant.'},
            'date': {'required': 'Please pick a date.'},
            'time': {'required': 'Please enter the time.'},
            'height_cm': {'required': 'Please enter the height in cm.'},
            'observation': {'required': 'Please write what you noticed.'},
        }

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only the signed-in grower's own plants can be picked
        self.fields['planting'].queryset = Planting.objects.filter(garden__owner=user)
        self.fields['planting'].empty_label = 'Choose a plant'

        if self.instance.pk:
            # Editing: only this entry's own photos can be removed, and they count towards the limit
            self.fields['remove_photos'].queryset = self.instance.photos.all()
            self.kept_photos = self.instance.photos.count()

        # The date picker stops at today; clean() checks it again along with the other entries
        self.fields['date'].widget.attrs['max'] = timezone.localdate().isoformat()

    def clean_observation(self):
        observation = strip_tags(self.cleaned_data['observation']).strip()
        if not observation:
            raise ValidationError('Please write what you noticed.')
        return observation
    
    def clean_photos(self):
        photos = self.cleaned_data['photos']
        for photo in photos:
            # ImageField already opened the file with Pillow, so photo.image.format is the real format
            if photo.size > MAX_PHOTO_SIZE or photo.image.format not in PHOTO_FORMATS:
                raise ValidationError(PHOTO_ERROR)
        return photos

    def clean(self):
        cleaned_data = super().clean()
        self.check_date(cleaned_data)
        kept = self.kept_photos - len(cleaned_data.get('remove_photos') or [])
        total = kept + len(cleaned_data.get('photos') or []) + len(self.photo_urls())
        if total > MAX_PHOTOS:
            self.add_error('photos', f'You can add up to {MAX_PHOTOS} photos to one entry.')
        return cleaned_data

    def check_date(self, cleaned_data):
        # An entry can't be from the future, so a typo like 2027 can't become the "latest"
        # entry and sit at the top of the list for good
        entry_date = cleaned_data.get('date')
        entry_time = cleaned_data.get('time')
        if not entry_date:
            return
        if entry_date > timezone.localdate():
            self.add_error('date', "The date can't be in the future.")
            return
        if not entry_time:
            return

        # The general form picks the plant; the plant and edit versions already have it
        planting = cleaned_data.get('planting')
        if planting is None and self.instance.planting_id:
            planting = self.instance.planting
        if planting is None:
            return
        entries = planting.journal_entries.all()   # newest first

        if not self.instance.pk:
            # A new entry goes at the end, so it can't be earlier than the latest one.
            # The first entry of a plant can have any past date
            latest = entries.first()
            if latest and (entry_date, entry_time) < (latest.date, latest.time):
                self.add_error('date', f"This entry can't be before the latest entry ({when(latest)}).")
            return

        # Editing: the entry stays between its neighbours, so the order never changes.
        # The instance still has the saved date and time here
        old = self.instance
        before = (
            Q(date__lt=old.date)
            | Q(date=old.date, time__lt=old.time)
            | Q(date=old.date, time=old.time, pk__lt=old.pk)
        )
        after = (
            Q(date__gt=old.date)
            | Q(date=old.date, time__gt=old.time)
            | Q(date=old.date, time=old.time, pk__gt=old.pk)
        )
        previous = entries.filter(before).first()   # the closest older entry
        following = entries.filter(after).last()    # the closest newer entry
        if previous and (entry_date, entry_time) < (previous.date, previous.time):
            self.add_error('date', f"This entry can't be before the entry before it ({when(previous)}).")
        elif following and (entry_date, entry_time) > (following.date, following.time):
            self.add_error('date', f"This entry can't be after the entry after it ({when(following)}).")

    def photo_urls(self):
        # The photo links that were filled in, in order, skipping empty ones
        names = ['photo_1', 'photo_2', 'photo_3', 'photo_4', 'photo_5']
        urls = [self.cleaned_data.get(name) for name in names]
        return [url for url in urls if url]


class NewEntryForm(JournalEntryForm):
    VISIBILITY_CHOICES = [
        ('private', 'Private'),
        ('public', 'Public'),
    ]

    # No preset: the page ticks the chosen plant's current setting, and leaving it empty keeps that
    # setting, so adding an entry never quietly turns a public journal private
    visibility = forms.ChoiceField(choices=VISIBILITY_CHOICES, required=False, widget=forms.RadioSelect)


class JournalFilterForm(forms.Form):
    # The GET form above the journal list. Every field is optional, empty means "All"
    SORT_CHOICES = [
        ('recent', 'Recently updated'),
        ('oldest', 'Oldest update'),
        ('name', 'Plant name A to Z'),
        ('name_desc', 'Plant name Z to A'),
        ('tallest', 'Tallest first'),
    ]

    q = forms.CharField(required=False, widget=forms.TextInput(attrs={
        'type': 'search',
        'placeholder': 'Search plants or notes...',
        'aria-label': 'Search plants or notes',
    }))
    plant = forms.ModelChoiceField(
        queryset=Planting.objects.none(), required=False, empty_label='All Plants',
        widget=forms.Select(attrs={'aria-label': 'Plant'}),
    )
    stage = forms.ChoiceField(
        required=False,
        choices=[('', 'All Stages')] + JournalEntry.STAGE_CHOICES,
        widget=forms.Select(attrs={'aria-label': 'Growth stage'}),
    )
    health = forms.ChoiceField(
        required=False,
        choices=[('', 'All Health')] + JournalEntry.HEALTH_CHOICES,
        widget=forms.Select(attrs={'aria-label': 'Plant health'}),
    )
    sort = forms.ChoiceField(required=False, choices=SORT_CHOICES, widget=forms.Select(attrs={'aria-label': 'Sort'}))

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only the grower's own plants that have entries, the same plants the list can show
        self.fields['plant'].queryset = Planting.objects.filter(
            garden__owner=user, journal_entries__isnull=False,
        ).distinct().order_by('crop')
        self.fields['plant'].label_from_instance = lambda planting: planting.display_name
