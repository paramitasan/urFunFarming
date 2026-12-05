import shutil
import tempfile
from datetime import date, time

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from accounts.models import Profile
from gardens.models import Garden, Planting
from journal.models import JournalEntry, PlantJournal

# Photo files made during tests go here, never into the real media/ folder
TEST_MEDIA = tempfile.mkdtemp()
LIST_URL = reverse('journal_api:journal_list')
MY_PLANTS_URL = reverse('journal_api:my_plants')


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class JournalApiTestCase(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA, ignore_errors=True)

    def setUp(self):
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