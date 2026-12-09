import shutil
import os
import tempfile
from datetime import date, time, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from accounts.models import Profile
from gardens.models import Garden, Planting
from journal.forms import MAX_PHOTO_SIZE, PHOTO_ERROR
from journal.models import EntryPhoto, JournalEntry, PlantJournal
from journal.tests import FAST_HASHER, make_image

# Photo files made during tests go here, never into the real media/ folder
TEST_MEDIA = tempfile.mkdtemp()
LIST_URL = reverse('journal_api:journal_list')
MY_PLANTS_URL = reverse('journal_api:my_plants')
CREATE_URL = reverse('journal_api:entry_create')


def plant_url(planting):
    return reverse('journal_api:plant_detail', args=[planting.pk])

def entry_url(entry):
    return reverse('journal_api:entry_detail', args=[entry.pk])

def entry_body(planting, **changes):
    # A valid entry as the phone sends it, with any field swapped out for a test
    body = {
        'planting': planting.pk, 'date': '2026-10-28', 'time': '08:00', 'height_cm': 95,
        'stage': 'fruiting', 'health': 'healthy', 'observation': 'More fruit this week.',
    }
    body.update(changes)
    return body


@override_settings(MEDIA_ROOT=TEST_MEDIA, PASSWORD_HASHERS=FAST_HASHER)
class JournalApiTestCase(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA, ignore_errors=True)

    def setUp(self):
        # The auth API is rate limited and the cache outlives a test, so every test starts with a clean count
        cache.clear()
        self.grower = User.objects.create_user('ranu', password='Seedling-Tray-42')
        Profile.objects.create(user=self.grower, display_name='Ranu', is_grower=True)
        self.other_grower = User.objects.create_user('idris', password='Seedling-Tray-42')
        Profile.objects.create(user=self.other_grower, display_name='Idris', is_grower=True)
        self.buyer = User.objects.create_user('dewi', password='Seedling-Tray-42')
        Profile.objects.create(user=self.buyer, display_name='Dewi', is_buyer=True)

        # A public garden: tomato has a private journal with two entries, chili has no entries yet
        self.garden = Garden.objects.create(name='Tebet Rooftop Garden', owner=self.grower, is_public=True)
        self.tomato = Planting.objects.create(crop='Cherry Tomato', garden=self.garden, planting_date=date(2026, 9, 5))
        self.chili = Planting.objects.create(crop="Bird's eye chili", garden=self.garden, planting_date=date(2026, 10, 1))
        PlantJournal.objects.create(planting=self.tomato, is_public=False)
        self.first = JournalEntry.objects.create(
            planting=self.tomato, date=date(2026, 9, 12), time=time(7, 0),
            height_cm=8, stage='seedling', observation='First true leaves are out.',
        )
        self.latest = JournalEntry.objects.create(
            planting=self.tomato, date=date(2026, 10, 24), time=time(7, 30),
            height_cm=92, stage='fruiting', observation='First fruits set on the lower truss.',
        )

        # Another grower's plant with an entry, which must never show up in Ranu's lists
        other_garden = Garden.objects.create(name='Depok Yard', owner=self.other_grower, is_public=True)
        self.okra = Planting.objects.create(crop='Okra', garden=other_garden, planting_date=date(2026, 9, 1))
        JournalEntry.objects.create(
            planting=self.okra, date=date(2026, 9, 20), time=time(9, 0),
            height_cm=30, stage='vegetative', observation='Growing fast.',
        )

    def use_token(self, user):
        # Log in the way the phone does, with the token in the Authorization header
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')


class JournalListApiTest(JournalApiTestCase):
    def test_needs_login(self):
        self.assertEqual(self.client.get(LIST_URL).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_buyer_gets_403(self):
        self.use_token(self.buyer)
        self.assertEqual(self.client.get(LIST_URL).status_code, status.HTTP_403_FORBIDDEN)

    def test_lists_my_plants_with_their_latest_entry(self):
        self.use_token(self.grower)
        response = self.client.get(LIST_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Only the tomato: chili has no entries and okra isn't mine
        self.assertEqual(response.data['count'], 1)
        [plant] = response.data['results']
        self.assertEqual(plant['id'], self.tomato.pk)
        self.assertEqual(plant['entry_count'], 2)
        self.assertFalse(plant['is_public'])
        self.assertEqual(plant['latest_entry']['id'], self.latest.pk)
        self.assertEqual(plant['latest_entry']['stage_label'], 'Fruiting')

    def test_filters_work_like_the_website(self):
        self.use_token(self.grower)
        self.assertEqual(self.client.get(LIST_URL, {'stage': 'fruiting'}).data['count'], 1)
        # Stage is checked on the latest entry only, like the website
        self.assertEqual(self.client.get(LIST_URL, {'stage': 'seedling'}).data['count'], 0)
        self.assertEqual(self.client.get(LIST_URL, {'q': 'lower truss'}).data['count'], 1)
        self.assertEqual(self.client.get(LIST_URL, {'q': 'okra'}).data['count'], 0)
        # A value that isn't one of the choices is ignored
        self.assertEqual(self.client.get(LIST_URL, {'stage': 'banana'}).data['count'], 1)

    def test_pages_of_ten(self):
        for n in range(11):
            planting = Planting.objects.create(crop=f'Okra {n}', garden=self.garden, planting_date=date(2026, 9, 1))
            JournalEntry.objects.create(
                planting=planting, date=date(2026, 9, 10), time=time(8, 0),
                height_cm=5, stage='seedling', observation='Sprouted.',
            )
        self.use_token(self.grower)
        page_two = self.client.get(LIST_URL, {'page': 2}).data
        self.assertEqual((page_two['count'], page_two['page'], page_two['num_pages']), (12, 2, 2))
        self.assertEqual(len(page_two['results']), 2)
        # A page number past the end gives the last page, as on the website
        self.assertEqual(self.client.get(LIST_URL, {'page': 99}).data['page'], 2)


class JournalListFilterApiTest(JournalApiTestCase):
    # Ticking several stages or health values at once, and the counts next to each box
    def setUp(self):
        super().setUp()
        # Next to the tomato (fruiting, healthy): basil, kale and mint. Okra (vegetative) is Idris's
        for crop, stage, health in [
            ('Basil', 'flowering', 'healthy'),
            ('Kale', 'seedling', 'pest'),
            ('Mint', 'flowering', 'attention'),
        ]:
            planting = Planting.objects.create(crop=crop, garden=self.garden, planting_date=date(2026, 9, 1))
            JournalEntry.objects.create(
                planting=planting, date=date(2026, 10, 1), time=time(8, 0),
                height_cm=10, stage=stage, health=health, observation='Doing fine.',
            )
        self.use_token(self.grower)

    def test_two_stages_at_once(self):
        # The test client sends a list as repeated params: ?stage=seedling&stage=flowering
        response = self.client.get(LIST_URL, {'stage': ['seedling', 'flowering']})
        self.assertEqual(response.data['count'], 3)

    def test_two_health_values_at_once(self):
        response = self.client.get(LIST_URL, {'health': ['healthy', 'pest']})
        self.assertEqual(response.data['count'], 3)

    def test_bad_value_is_ignored(self):
        # banana is dropped and flowering still works
        response = self.client.get(LIST_URL, {'stage': ['flowering', 'banana']})
        self.assertEqual(response.data['count'], 2)

    def test_counts(self):
        counts = self.client.get(LIST_URL).data['counts']
        # Vegetative is 0 because the only vegetative plant is Idris's okra
        self.assertEqual(counts['stage'], {
            'seedling': 1, 'vegetative': 0, 'flowering': 2, 'fruiting': 1, 'harvested': 0,
        })
        self.assertEqual(counts['health'], {'healthy': 2, 'attention': 1, 'pest': 1})

    def test_ticking_a_stage_keeps_the_counts(self):
        all_counts = self.client.get(LIST_URL).data['counts']
        response = self.client.get(LIST_URL, {'stage': 'seedling'})
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['counts'], all_counts)

    def test_search_changes_the_counts(self):
        counts = self.client.get(LIST_URL, {'q': 'basil'}).data['counts']
        self.assertEqual(counts['stage']['flowering'], 1)
        self.assertEqual(counts['health']['healthy'], 1)

    def test_sort_by_name_z_to_a(self):
        response = self.client.get(LIST_URL, {'sort': 'name_desc'})
        names = [plant['display_name'] for plant in response.data['results']]
        self.assertEqual(names, ['Mint', 'Kale', 'Cherry Tomato', 'Basil'])


class MyPlantsApiTest(JournalApiTestCase):
    def test_needs_login(self):
        self.assertEqual(self.client.get(MY_PLANTS_URL).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_lists_all_my_plants_even_without_entries(self):
        self.use_token(self.grower)
        response = self.client.get(MY_PLANTS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual((response.data['count'], response.data['page'], response.data['num_pages']), (2, 1, 1))
        names = {plant['display_name'] for plant in response.data['results']}
        self.assertEqual(names, {'Cherry Tomato', "Bird's eye chili"})
        self.assertEqual(response.data['results'][0]['garden_name'], 'Tebet Rooftop Garden')


class PlantDetailApiTest(JournalApiTestCase):
    def test_owner_sees_a_private_journal(self):
        self.use_token(self.grower)
        data = self.client.get(plant_url(self.tomato)).data
        self.assertTrue(data['is_owner'])
        self.assertFalse(data['is_public'])
        self.assertEqual(data['grower_name'], 'Ranu')
        # Newest first, like the website timeline
        self.assertEqual([entry['id'] for entry in data['entries']], [self.latest.pk, self.first.pk])

    def test_others_see_the_plant_but_not_a_private_journal(self):
        for user in (None, self.other_grower):
            if user:
                self.use_token(user)
            response = self.client.get(plant_url(self.tomato))
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertFalse(response.data['is_owner'])
            self.assertEqual(response.data['entries'], [])

    def test_others_see_a_public_journal(self):
        PlantJournal.objects.filter(planting=self.tomato).update(is_public=True)
        self.use_token(self.other_grower)
        self.assertEqual(len(self.client.get(plant_url(self.tomato)).data['entries']), 2)

    def test_private_garden_gives_403_except_to_the_owner(self):
        self.garden.is_public = False
        self.garden.save()
        self.assertEqual(self.client.get(plant_url(self.tomato)).status_code, status.HTTP_403_FORBIDDEN)
        self.use_token(self.grower)
        self.assertEqual(self.client.get(plant_url(self.tomato)).status_code, status.HTTP_200_OK)

    def test_inactive_owner_gives_403(self):
        self.grower.is_active = False
        self.grower.save()
        self.assertEqual(self.client.get(plant_url(self.tomato)).status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_plant_gives_404(self):
        response = self.client.get(reverse('journal_api:plant_detail', args=[99999]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class EntryDetailApiTest(JournalApiTestCase):
    def test_owner_reads_an_entry_with_labels_and_photos(self):
        EntryPhoto.objects.create(entry=self.latest, url='https://example.com/tomato.jpg')
        self.use_token(self.grower)
        data = self.client.get(entry_url(self.latest)).data
        self.assertEqual((data['stage_label'], data['health_label']), ('Fruiting', 'Healthy'))
        self.assertEqual(data['height_cm'], 92)
        self.assertEqual(data['photos'][0]['src'], 'https://example.com/tomato.jpg')

    def test_uploaded_photo_gets_a_full_address(self):
        EntryPhoto.objects.create(entry=self.latest, image=make_image())
        self.use_token(self.grower)
        src = self.client.get(entry_url(self.latest)).data['photos'][0]['src']
        # The phone can't open /media/..., it needs the whole address
        self.assertTrue(src.startswith('http://testserver/media/journal/'))

    def test_private_journal_entry_gives_403_to_others(self):
        self.use_token(self.other_grower)
        response = self.client.get(entry_url(self.latest))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['detail'], 'This journal is private.')

    def test_public_journal_entry_is_open_to_visitors(self):
        PlantJournal.objects.filter(planting=self.tomato).update(is_public=True)
        self.assertEqual(self.client.get(entry_url(self.latest)).status_code, status.HTTP_200_OK)


class EntryCreateApiTest(JournalApiTestCase):
    def test_needs_a_grower(self):
        self.assertEqual(self.client.post(CREATE_URL, entry_body(self.tomato), format='json').status_code, 401)
        self.use_token(self.buyer)
        self.assertEqual(self.client.post(CREATE_URL, entry_body(self.tomato), format='json').status_code, 403)

    def test_creates_an_entry_with_photo_links(self):
        self.use_token(self.grower)
        links = ['https://example.com/a.jpg', 'https://example.com/b.jpg']
        response = self.client.post(CREATE_URL, entry_body(self.chili, photo_urls=links), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        entry = JournalEntry.objects.get(pk=response.data['id'])
        self.assertEqual(entry.planting, self.chili)
        self.assertEqual([photo['src'] for photo in response.data['photos']], links)
        # Like the website, the first entry gives the plant a private journal
        self.assertFalse(PlantJournal.objects.get(planting=self.chili).is_public)

    def test_follows_the_website_form_rules(self):
        self.use_token(self.grower)
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        cases = [
            (entry_body(self.tomato, date=tomorrow), 'date', "The date can't be in the future."),
            (entry_body(self.tomato, date='2026-09-01'), 'date', "This entry can't be before the latest entry (24 Oct 2026, 07:30)."),
            (entry_body(self.tomato, observation='  '), 'observation', 'Please write what you noticed.'),
            (entry_body(self.okra), 'planting', 'Select a valid choice. That choice is not one of the available choices.'),
        ]
        for body, field, message in cases:
            response = self.client.post(CREATE_URL, body, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.data['errors'][field], [message])
        self.assertEqual(JournalEntry.objects.count(), 3)   # nothing was saved

    def test_first_entry_can_be_before_the_planting_date(self):
        # The chili was planted on 1 Oct 2026 and has no entries yet
        self.use_token(self.grower)
        response = self.client.post(CREATE_URL, entry_body(self.chili, date='2026-09-20'), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['date'], '2026-09-20')

    def test_photo_link_errors_come_under_photo_urls(self):
        self.use_token(self.grower)
        cases = [
            (['https://example.com/a.jpg'] * 6, 'You can add up to 5 photos to one entry.'),
            (['https://example.com/a.jpg', 'not a link'], 'Enter a valid URL.'),
            ('https://example.com/a.jpg', 'Send the photo links as a list.'),
        ]
        for links, message in cases:
            response = self.client.post(CREATE_URL, entry_body(self.tomato, photo_urls=links), format='json')
            self.assertEqual(response.data['errors'], {'photo_urls': [message]})

    def test_creates_an_entry_with_an_uploaded_photo(self):
        # The phone sends multipart: the photo file plus a link, as repeated fields
        self.use_token(self.grower)
        body = entry_body(self.chili, photos=[make_image()], photo_urls=['https://example.com/a.jpg'])
        response = self.client.post(CREATE_URL, body, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        srcs = [photo['src'] for photo in response.data['photos']]
        # Uploads are saved first, then links, like on the website
        self.assertTrue(srcs[0].startswith('http://testserver/media/'))
        self.assertEqual(srcs[1], 'https://example.com/a.jpg')
        upload = EntryPhoto.objects.get(entry_id=response.data['id'], url='')
        self.assertTrue(os.path.exists(upload.image.path))

    @override_settings(SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'))
    def test_uploaded_photo_link_is_https_behind_the_proxy(self):
        # Same setting as on PWS: the proxy's header says the phone used https (on port 443,
        # the normal https port, so the link has no port in it)
        self.use_token(self.grower)
        body = entry_body(self.chili, photos=[make_image()])
        response = self.client.post(
            CREATE_URL, body, format='multipart', HTTP_X_FORWARDED_PROTO='https', SERVER_PORT='443',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['photos'][0]['src'].startswith('https://testserver/media/'))

    def test_bad_photo_files_give_400(self):
        self.use_token(self.grower)
        # A real PNG with zeros after it, so it's still a PNG but over 5 MB
        too_big = SimpleUploadedFile('big.png', make_image().read() + b'\0' * MAX_PHOTO_SIZE)
        bad_files = [
            make_image('plant.gif', 'GIF'),
            SimpleUploadedFile('plant.jpg', b'not an image'),
            too_big,
        ]
        for bad_file in bad_files:
            body = entry_body(self.chili, photos=[bad_file])
            response = self.client.post(CREATE_URL, body, format='multipart')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.data['errors'], {'photo_urls': [PHOTO_ERROR]})
        self.assertEqual(JournalEntry.objects.count(), 3)   # nothing was saved

    def test_six_photos_in_total_give_400(self):
        # 2 uploads and 4 links: each part is fine, but together they're over the limit
        self.use_token(self.grower)
        links = ['https://example.com/a.jpg'] * 4
        body = entry_body(self.chili, photos=[make_image(), make_image()], photo_urls=links)
        response = self.client.post(CREATE_URL, body, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['errors'], {'photo_urls': ['You can add up to 5 photos to one entry.']})
        self.assertFalse(JournalEntry.objects.filter(planting=self.chili).exists())

    def test_body_must_be_an_object(self):
        self.use_token(self.grower)
        response = self.client.post(CREATE_URL, ['not', 'an', 'object'], format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('__all__', response.data['errors'])


class VisibilityApiTest(JournalApiTestCase):
    def url(self, planting):
        return reverse('journal_api:plant_visibility', args=[planting.pk])

    def test_needs_login_and_ownership(self):
        self.assertEqual(self.client.post(self.url(self.tomato), {'is_public': True}, format='json').status_code, 401)
        self.use_token(self.other_grower)
        response = self.client.post(self.url(self.tomato), {'is_public': True}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(PlantJournal.objects.get(planting=self.tomato).is_public)

    def test_sets_the_value_instead_of_toggling(self):
        self.use_token(self.grower)
        for _ in range(2):
            response = self.client.post(self.url(self.tomato), {'is_public': True}, format='json')
            self.assertEqual(response.data, {'is_public': True, 'message': 'Cherry Tomato is now public'})
        self.assertTrue(PlantJournal.objects.get(planting=self.tomato).is_public)

    def test_makes_a_journal_for_a_plant_without_one(self):
        self.use_token(self.grower)
        self.client.post(self.url(self.chili), {'is_public': True}, format='json')
        self.assertTrue(PlantJournal.objects.get(planting=self.chili).is_public)

    def test_only_true_or_false(self):
        self.use_token(self.grower)
        response = self.client.post(self.url(self.tomato), {'is_public': 'yes'}, format='json')
        self.assertEqual(response.data, {'errors': {'is_public': ['Send true or false.']}})


class PlantEntriesDeleteApiTest(JournalApiTestCase):
    def url(self, planting_id):
        return reverse('journal_api:plant_entries_delete', args=[planting_id])

    def test_needs_login(self):
        self.assertEqual(self.client.delete(self.url(self.tomato.pk)).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.tomato.journal_entries.count(), 2)

    def test_only_the_owner(self):
        self.use_token(self.other_grower)
        response = self.client.delete(self.url(self.tomato.pk))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['detail'], 'You can only change your own plants.')
        self.assertEqual(self.tomato.journal_entries.count(), 2)

    def test_unknown_plant_gives_404(self):
        self.use_token(self.grower)
        self.assertEqual(self.client.delete(self.url(99999)).status_code, status.HTTP_404_NOT_FOUND)

    def test_deletes_entries_and_photos_but_keeps_the_plant(self):
        upload = EntryPhoto.objects.create(entry=self.latest, image=make_image())
        path = upload.image.path
        EntryPhoto.objects.create(entry=self.first, url='https://example.com/tomato.jpg')
        self.use_token(self.grower)

        response = self.client.delete(self.url(self.tomato.pk))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {
            'message': 'Entries deleted',
            'detail': "Cherry Tomato's entries were removed. The plant stays in My gardens.",
        })
        # The entries, their photos and the uploaded file are gone
        self.assertEqual(self.tomato.journal_entries.count(), 0)
        self.assertFalse(EntryPhoto.objects.filter(entry__planting=self.tomato).exists())
        self.assertFalse(os.path.exists(path))
        # The plant and its journal setting stay, and Idris's okra is untouched
        self.assertTrue(Planting.objects.filter(pk=self.tomato.pk).exists())
        self.assertTrue(PlantJournal.objects.filter(planting=self.tomato).exists())
        self.assertEqual(self.okra.journal_entries.count(), 1)


class EntryEditDeleteApiTest(JournalApiTestCase):
    def test_needs_login_and_ownership(self):
        url = entry_url(self.latest)
        self.assertEqual(self.client.put(url, entry_body(self.tomato), format='json').status_code, 401)
        self.assertEqual(self.client.delete(url).status_code, 401)
        self.use_token(self.other_grower)
        response = self.client.put(url, entry_body(self.tomato, observation='Hacked'), format='json')
        self.assertEqual(response.data['detail'], 'You can only change your own entries.')
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_403_FORBIDDEN)
        self.latest.refresh_from_db()   # still there, still the same
        self.assertEqual(self.latest.observation, 'First fruits set on the lower truss.')

    def test_owner_edits_an_entry(self):
        self.use_token(self.grower)
        # Sending another plant does nothing: editing never moves an entry
        body = entry_body(self.chili, stage='harvested', height_cm=100.5)
        response = self.client.put(entry_url(self.latest), body, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['stage_label'], 'Harvested')
        self.latest.refresh_from_db()
        self.assertEqual((self.latest.planting, self.latest.height_cm), (self.tomato, 100.5))

    def test_edit_cannot_move_past_its_neighbours(self):
        # The tomato has two entries: 12 Sep 2026 07:00 and 24 Oct 2026 07:30
        self.use_token(self.grower)
        cases = [
            (self.first, '2026-10-24', '07:31', "This entry can't be after the entry after it (24 Oct 2026, 07:30)."),
            (self.latest, '2026-09-12', '06:59', "This entry can't be before the entry before it (12 Sep 2026, 07:00)."),
        ]
        for entry, new_date, new_time, message in cases:
            body = entry_body(self.tomato, date=new_date, time=new_time)
            response = self.client.put(entry_url(entry), body, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.data['errors']['date'], [message])
        self.first.refresh_from_db()   # not saved
        self.assertEqual(self.first.date, date(2026, 9, 12))

    def test_first_entry_can_be_edited_earlier(self):
        # No entry before it, so even before the planting date (5 Sep) is fine
        self.use_token(self.grower)
        body = entry_body(self.tomato, date='2026-09-01', time='06:00')
        response = self.client.put(entry_url(self.first), body, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.first.refresh_from_db()
        self.assertEqual(self.first.date, date(2026, 9, 1))

    def test_put_needs_the_whole_entry(self):
        self.use_token(self.grower)
        response = self.client.put(entry_url(self.latest), {'observation': 'Only this'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('date', response.data['errors'])
        self.assertIn('height_cm', response.data['errors'])

    def test_removes_and_adds_photos(self):
        old = EntryPhoto.objects.create(entry=self.latest, url='https://example.com/a.jpg')
        EntryPhoto.objects.create(entry=self.latest, url='https://example.com/b.jpg')
        self.use_token(self.grower)
        body = entry_body(self.tomato, remove_photos=[old.pk], photo_urls=['https://example.com/c.jpg'])
        response = self.client.put(entry_url(self.latest), body, format='json')
        srcs = [photo['src'] for photo in response.data['photos']]
        self.assertEqual(srcs, ['https://example.com/b.jpg', 'https://example.com/c.jpg'])
        self.assertFalse(EntryPhoto.objects.filter(pk=old.pk).exists())

    def test_cannot_remove_someone_elses_photo(self):
        okra_entry = JournalEntry.objects.get(planting=self.okra)
        their_photo = EntryPhoto.objects.create(entry=okra_entry, url='https://example.com/okra.jpg')
        self.use_token(self.grower)
        body = entry_body(self.tomato, remove_photos=[their_photo.pk])
        response = self.client.put(entry_url(self.latest), body, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('remove_photos', response.data['errors'])
        self.assertTrue(EntryPhoto.objects.filter(pk=their_photo.pk).exists())

    def test_photo_limit_counts_the_photos_already_there(self):
        for letter in 'abc':
            EntryPhoto.objects.create(entry=self.latest, url=f'https://example.com/{letter}.jpg')
        self.use_token(self.grower)
        body = entry_body(self.tomato, photo_urls=['https://example.com/new.jpg'] * 3)
        response = self.client.put(entry_url(self.latest), body, format='json')
        self.assertEqual(response.data['errors'], {'photo_urls': ['You can add up to 5 photos to one entry.']})
        body = entry_body(self.tomato, photo_urls=['https://example.com/new.jpg'] * 6)
        response = self.client.put(entry_url(self.latest), body, format='json')
        self.assertEqual(response.data['errors'], {'photo_urls': ['You can add up to 5 photos to one entry.']})

    def test_edit_with_multipart(self):
        # remove_photos comes as repeated fields, next to the new photo file
        old = EntryPhoto.objects.create(entry=self.latest, url='https://example.com/a.jpg')
        EntryPhoto.objects.create(entry=self.latest, url='https://example.com/b.jpg')
        self.use_token(self.grower)
        body = entry_body(self.tomato, remove_photos=[old.pk], photos=[make_image()])
        response = self.client.put(entry_url(self.latest), body, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        srcs = [photo['src'] for photo in response.data['photos']]
        self.assertEqual(srcs[0], 'https://example.com/b.jpg')
        self.assertTrue(srcs[1].startswith('http://testserver/media/'))
        self.assertFalse(EntryPhoto.objects.filter(pk=old.pk).exists())

    def test_upload_limit_counts_the_photos_already_there(self):
        for letter in 'abc':
            EntryPhoto.objects.create(entry=self.latest, url=f'https://example.com/{letter}.jpg')
        self.use_token(self.grower)
        body = entry_body(self.tomato, photos=[make_image(), make_image(), make_image()])
        response = self.client.put(entry_url(self.latest), body, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['errors'], {'photo_urls': ['You can add up to 5 photos to one entry.']})
        self.assertEqual(self.latest.photos.count(), 3)   # nothing was added

    def test_delete_removes_the_entry_and_its_photo_files(self):
        photo = EntryPhoto.objects.create(entry=self.latest, image=make_image())
        path = photo.image.path
        self.assertTrue(os.path.exists(path))
        self.use_token(self.grower)
        response = self.client.delete(entry_url(self.latest))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(response.content, b'')   # 204 has no body, so the app mustn't read JSON from it
        self.assertFalse(JournalEntry.objects.filter(pk=self.latest.pk).exists())
        self.assertFalse(os.path.exists(path))