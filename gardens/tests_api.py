from datetime import date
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
