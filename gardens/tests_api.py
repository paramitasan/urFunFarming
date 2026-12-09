from datetime import date, datetime, time, timezone
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from accounts.models import Profile
from gardens.models import Garden, Planting
from journal.models import JournalEntry, PlantJournal


class OwnerGardenAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username='owner')
        cls.other = user_model.objects.create_user(username='other')
        Profile.objects.update_or_create(
            user=cls.owner, defaults={'display_name': 'Garden Owner', 'is_grower': True},
        )
        Profile.objects.update_or_create(
            user=cls.other, defaults={'display_name': 'Buyer', 'is_buyer': True},
        )
        cls.token = Token.objects.create(user=cls.owner).key
        cls.other_token = Token.objects.create(user=cls.other).key
        cls.garden = Garden.objects.create(
            owner=cls.owner, name='Balcony', location='Depok', growing_method='Pots',
            private_notes='Owner notes',
        )
        cls.public_garden = Garden.objects.create(
            owner=cls.owner, name='a rooftop', location='Depok', growing_method='Soil',
            is_public=True,
        )
        cls.other_garden = Garden.objects.create(
            owner=cls.other, name='Elsewhere', location='Jakarta', growing_method='Soil',
            is_public=True,
        )
        for crop in ('Cherry tomato', 'Basil'):
            Planting.objects.create(garden=cls.garden, crop=crop, planting_date=date(2026, 9, 1))

    def setUp(self):
        self.mine = reverse('gardens:gardens_api:mine')
        self.create_url = reverse('gardens:gardens_api:create')
        self.detail = reverse('gardens:gardens_api:detail', args=[self.garden.pk])
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
        self.fields = {'name': 'Window garden', 'location': 'Depok', 'growing_method': 'Pots'}

    def test_private_routes_require_a_token_even_with_a_website_session(self):
        self.client.credentials()
        self.client.force_login(self.owner)
        for method, url in [
            ('get', self.mine), ('post', self.create_url),
            ('get', self.detail), ('put', self.detail), ('delete', self.detail),
        ]:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 401)

    def test_owner_list_filters_sort_and_counts(self):
        response = self.client.get(self.mine, {'sort': 'name', 'location': 'Depok'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        results = response.data['results']
        self.assertEqual([garden['id'] for garden in results], [self.public_garden.pk, self.garden.pk])
        self.assertEqual(response.data['locations'], ['Depok'])
        self.assertEqual(response.data['visibility_counts'], {'total': 2, 'public': 1, 'private': 1})

        filtered = self.client.get(self.mine, {'q': 'tomato', 'visibility': 'private'}).data
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['results'][0]['id'], self.garden.pk)
        self.assertEqual(filtered['results'][0]['planting_count'], 2)

    def test_create_assigns_owner_and_validates_fields(self):
        response = self.client.post(
            self.create_url, {**self.fields, 'owner': self.other.pk}, format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['planting_count'], 0)
        self.assertFalse(response.data['is_public'])
        self.assertEqual(Garden.objects.get(pk=response.data['id']).owner_id, self.owner.pk)

        invalid = self.client.post(self.create_url, {'name': ''}, format='json')
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('name', invalid.data['errors'])
        bad_body = self.client.post(self.create_url, ['name'], format='json')
        self.assertEqual(bad_body.status_code, 400)

    def test_owner_without_grower_role_can_read_edit_and_delete(self):
        Profile.objects.filter(user=self.owner).update(is_grower=False)
        self.assertEqual(self.client.get(self.mine).status_code, 200)
        self.assertEqual(self.client.post(self.create_url, self.fields, format='json').status_code, 403)
        detail = self.client.get(self.detail)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data['private_notes'], 'Owner notes')
        self.assertEqual(detail.data['planting_count'], 2)

        edited = self.client.put(
            self.detail, {**self.fields, 'is_public': True, 'private_notes': 'Updated'}, format='json',
        )
        self.assertEqual(edited.status_code, 200)
        self.assertTrue(edited.data['is_public'])
        self.assertEqual(edited.data['private_notes'], 'Updated')
        self.assertEqual(self.client.delete(self.detail).status_code, 204)
        self.assertFalse(Garden.objects.filter(pk=self.garden.pk).exists())
        self.assertFalse(Planting.objects.filter(garden_id=self.garden.pk).exists())

    def test_other_user_cannot_read_or_mutate_even_a_public_garden(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.other_token}')
        url = reverse('gardens:gardens_api:detail', args=[self.public_garden.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.put(url, self.fields, format='json').status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(Garden.objects.filter(pk=self.public_garden.pk).exists())

    def test_multipart_photo_replaces_link_and_can_be_cleared(self):
        self.garden.photo_url = 'https://example.com/garden.png'
        self.garden.save(update_fields=['photo_url'])
        buffer = BytesIO()
        Image.new('RGB', (4, 4), 'green').save(buffer, 'PNG')
        upload = SimpleUploadedFile('garden.png', buffer.getvalue(), 'image/png')

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            response = self.client.put(self.detail, {**self.fields, 'photo': upload}, format='multipart')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data['photo_url'], '')
            self.assertIn('/media/gardens/garden', response.data['image_url'])

            unchanged = self.client.put(self.detail, self.fields, format='json')
            self.assertEqual(unchanged.data['image_url'], response.data['image_url'])
            cleared = self.client.put(self.detail, {**self.fields, 'photo-clear': True}, format='json')
            self.assertEqual(cleared.status_code, 200)
            self.assertIsNone(cleared.data['image_url'])


class PublicGardenAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.grower = users.create_user(
            username='grower', date_joined=datetime(2026, 9, 30, 18, tzinfo=timezone.utc),
        )
        Profile.objects.update_or_create(
            user=cls.grower, defaults={'display_name': 'Garden Grower', 'area': 'Depok'},
        )
        cls.member = users.create_user(username='member')
        inactive = users.create_user(username='inactive', is_active=False)
        cls.token = Token.objects.create(user=cls.member).key
        cls.public_garden = Garden.objects.create(
            owner=cls.grower, name='Balcony', location='Depok', growing_method='Pots',
            is_public=True, public_summary='Open to visitors', private_notes='Only the owner',
        )
        cls.member_garden = Garden.objects.create(
            owner=cls.member, name='a rooftop', location='Jakarta', growing_method='Soil',
            is_public=True,
        )
        cls.private_garden = Garden.objects.create(
            owner=cls.member, name='Private garden', location='Bogor', growing_method='Raised bed',
        )
        cls.inactive_garden = Garden.objects.create(
            owner=inactive, name='Inactive garden', location='Bandung', growing_method='Hydroponics',
            is_public=True,
        )
        cls.tomato = Planting.objects.create(
            garden=cls.public_garden, crop='Cherry tomato', planting_date=date(2026, 9, 1),
        )
        cls.basil = Planting.objects.create(
            garden=cls.public_garden, name='Sweet basil', crop='Basil',
            planting_date=date(2026, 10, 1), growing_method='Soil',
        )
        for plant, is_public in [(cls.tomato, False), (cls.basil, True)]:
            PlantJournal.objects.update_or_create(planting=plant, defaults={'is_public': is_public})
            JournalEntry.objects.create(
                planting=plant, date=plant.planting_date, time=time(8), height_cm=12,
                observation='First entry',
            )

    def setUp(self):
        self.explore = reverse('gardens:gardens_api:explore')

    def detail_url(self, garden):
        return reverse('gardens:gardens_api:public_detail', args=[garden.pk])

    def test_visitor_sees_public_gardens_of_active_owners_only(self):
        response = self.client.get(self.explore, {'sort': 'name'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response.data['count'], 2)
        rooftop, balcony = response.data['results']
        self.assertEqual([rooftop['id'], balcony['id']], [self.member_garden.pk, self.public_garden.pk])
        self.assertEqual(response.data['locations'], ['Depok', 'Jakarta'])
        self.assertEqual(response.data['methods'], ['Pots', 'Soil'])
        self.assertEqual(balcony['owner'], {
            'username': 'grower', 'display_name': 'Garden Grower', 'area': 'Depok',
            'member_since': '2026-10-01',
        })
        self.assertNotIn('private_notes', balcony)

    def test_member_excludes_own_garden_and_search_preserves_planting_count(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
        self.assertEqual(self.client.get(self.explore).data['count'], 1)

        response = self.client.get(self.explore, {'q': 'tomato', 'location': 'Depok', 'method': 'Pots'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['locations'], ['Depok'])
        self.assertEqual(response.data['methods'], ['Pots'])
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['planting_count'], 2)
        self.assertEqual(self.client.get(self.explore, {'q': 'Only the owner'}).data['count'], 0)

    def test_public_detail_includes_plantings_but_hides_private_journal_counts(self):
        url = self.detail_url(self.public_garden)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('private_notes', response.data)
        self.assertEqual(response.data['planting_count'], 2)
        basil, tomato = response.data['plantings']
        self.assertEqual([basil['id'], tomato['id']], [self.basil.pk, self.tomato.pk])
        self.assertTrue(basil['journal_is_public'])
        self.assertEqual(basil['journal_entry_count'], 1)
        self.assertFalse(tomato['journal_is_public'])
        self.assertEqual(tomato['journal_entry_count'], 0)
        self.assertEqual(tomato['display_name'], 'Cherry tomato')
        self.assertEqual(tomato['method'], 'Pots')

        filtered = self.client.get(url, {'q': 'tomato', 'month': '9', 'method': 'Pots'}).data
        self.assertEqual(filtered['planting_count'], 2)
        self.assertEqual(filtered['filtered_planting_count'], 1)
        self.assertEqual([plant['id'] for plant in filtered['plantings']], [self.tomato.pk])

    def test_private_and_inactive_gardens_are_hidden_and_owner_is_redirected(self):
        for garden in (self.private_garden, self.inactive_garden):
            self.assertEqual(self.client.get(self.detail_url(garden)).status_code, 404)

        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
        for garden in (self.member_garden, self.private_garden):
            response = self.client.get(self.detail_url(garden))
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response['Location'], reverse('gardens:gardens_api:detail', args=[garden.pk]))

    def test_invalid_filters_get_json_field_errors(self):
        for url in (self.explore, self.detail_url(self.public_garden)):
            response = self.client.get(url, {'q': 'a' * 101})
            self.assertEqual(response.status_code, 400)
            self.assertIn('q', response.data['errors'])


class OwnerPlantingAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user(username='plant-owner')
        cls.other = users.create_user(username='other-grower')
        for user in (cls.owner, cls.other):
            Profile.objects.update_or_create(user=user, defaults={'display_name': user.username, 'is_grower': True})
        cls.token = Token.objects.create(user=cls.owner).key
        cls.other_token = Token.objects.create(user=cls.other).key
        cls.garden = Garden.objects.create(
            owner=cls.owner, name='Balcony', location='Depok', growing_method='Pots', is_public=True,
        )
        cls.second_garden = Garden.objects.create(
            owner=cls.owner, name='Other balcony', location='Depok', growing_method='Soil',
        )
        cls.other_garden = Garden.objects.create(
            owner=cls.other, name='Rooftop', location='Jakarta', growing_method='Soil',
        )
        cls.tomato = Planting.objects.create(
            garden=cls.garden, crop='Tomato', planting_date=date(2026, 9, 1),
        )
        cls.basil = Planting.objects.create(
            garden=cls.garden, name='Sweet basil', crop='Basil', planting_date=date(2026, 10, 1),
            growing_method='Soil',
        )
        PlantJournal.objects.update_or_create(planting=cls.tomato, defaults={'is_public': False})
        JournalEntry.objects.create(
            planting=cls.tomato, date=cls.tomato.planting_date, time=time(8),
            height_cm=12, observation='Private journal entry',
        )

    def setUp(self):
        self.list_url = reverse('gardens:gardens_api:plantings', args=[self.garden.pk])
        self.detail_url = self.planting_url(self.garden)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
        self.fields = {'name': 'Pak choy', 'crop': 'Greens', 'planting_date': '2026-10-15'}

    def planting_url(self, garden):
        return reverse('gardens:gardens_api:planting_detail', args=[garden.pk, self.tomato.pk])

    def test_owner_list_preserves_legacy_fallbacks_and_journal_counts(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(response.data['methods'], ['Pots', 'Soil'])
        self.assertEqual([plant['id'] for plant in response.data['results']], [self.basil.pk, self.tomato.pk])

        filtered = self.client.get(self.list_url, {'q': 'tomato', 'month': '9', 'method': 'Pots'})
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data['count'], 1)
        [tomato] = filtered.data['results']
        self.assertEqual(tomato['display_name'], 'Tomato')
        self.assertEqual(tomato['method'], 'Pots')
        self.assertFalse(tomato['journal_is_public'])
        self.assertEqual(tomato['journal_entry_count'], 1)
        invalid = self.client.get(self.list_url, {'q': 'a' * 101})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('q', invalid.data['errors'])

    def test_grower_create_assigns_garden_from_url_and_validates_form(self):
        response = self.client.post(
            self.list_url, {**self.fields, 'garden': self.other_garden.pk}, format='json',
        )
        self.assertEqual(response.status_code, 201)
        planting = Planting.objects.get(pk=response.data['id'])
        self.assertEqual(planting.garden_id, self.garden.pk)
        self.assertEqual(response.data['journal_entry_count'], 0)
        self.assertFalse(response.data['journal_is_public'])
        invalid = self.client.post(
            self.list_url, {**self.fields, 'name': '', 'planting_date': 'yesterday'}, format='json',
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(set(invalid.data['errors']), {'name', 'planting_date'})

    def test_owner_who_stops_growing_can_read_edit_and_delete_but_cannot_add(self):
        Profile.objects.filter(user=self.owner).update(is_grower=False)
        self.assertEqual(self.client.get(self.list_url).status_code, 200)
        self.assertEqual(self.client.post(self.list_url, self.fields, format='json').status_code, 403)
        detail = self.client.get(self.detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data['journal_entry_count'], 1)

        edited = self.client.put(self.detail_url, self.fields, format='json')
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.data['display_name'], 'Pak choy')
        self.assertEqual(edited.data['garden'], self.garden.pk)
        self.assertEqual(self.client.delete(self.detail_url).status_code, 204)
        self.assertFalse(Planting.objects.filter(pk=self.tomato.pk).exists())
        self.assertFalse(JournalEntry.objects.filter(planting_id=self.tomato.pk).exists())
        self.assertTrue(Garden.objects.filter(pk=self.garden.pk).exists())

    def test_other_grower_and_mismatched_garden_cannot_access_planting(self):
        mismatched = self.planting_url(self.second_garden)
        self.assertEqual(self.client.get(mismatched).status_code, 404)
        self.assertEqual(self.client.put(mismatched, self.fields, format='json').status_code, 404)
        self.assertEqual(self.client.delete(mismatched).status_code, 404)

        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.other_token}')
        self.assertEqual(self.client.get(self.list_url).status_code, 404)
        self.assertEqual(self.client.post(self.list_url, self.fields, format='json').status_code, 404)
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        self.assertEqual(self.client.put(self.detail_url, self.fields, format='json').status_code, 404)
        self.assertEqual(self.client.delete(self.detail_url).status_code, 404)

    def test_anonymous_user_cannot_use_owner_planting_endpoints(self):
        self.client.credentials()
        for method, url in [
            ('get', self.list_url), ('post', self.list_url), ('get', self.detail_url),
            ('put', self.detail_url), ('delete', self.detail_url),
        ]:
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 401)

    def test_planting_upload_can_be_replaced_with_a_link(self):
        buffer = BytesIO()
        Image.new('RGB', (4, 4), 'green').save(buffer, 'PNG')
        upload = SimpleUploadedFile('plant.png', buffer.getvalue(), 'image/png')
        link = 'https://example.com/pak-choy.png'

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            created = self.client.post(self.list_url, {**self.fields, 'photo': upload}, format='multipart')
            self.assertEqual(created.status_code, 201)
            self.assertIn('/media/plantings/plant', created.data['image_url'])
            url = reverse('gardens:gardens_api:planting_detail', args=[self.garden.pk, created.data['id']])
            edited = self.client.put(url, {**self.fields, 'photo_url': link}, format='json')
            self.assertEqual(edited.status_code, 200)
            self.assertEqual(edited.data['image_url'], link)
            self.assertFalse(Planting.objects.get(pk=created.data['id']).photo)
