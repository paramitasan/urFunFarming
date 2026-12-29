import datetime
import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from accounts.models import Profile
from forum.models import Forum, Reply
from gardens.models import Garden, Planting
from journal.models import EntryPhoto, JournalEntry
from marketplace.models import HarvestListing
from accounts.forms import ROLE_ERROR

PASSWORD = 'tomato-Balcony-42'
USER_FIELDS = {'username', 'display_name', 'is_grower', 'is_buyer', 'last_login'}


class ApiAuthTestCase(APITestCase):
    def setUp(self):
        # The auth API is rate limited and the cache outlives a test, so every test starts with a clean count
        cache.clear()
        self.user = User.objects.create_user('idris_k', password=PASSWORD, email='idris@example.com')
        self.profile = Profile.objects.create(user=self.user, display_name='Muhammad Idris', is_grower=True)

    def use_token(self, key):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {key}')


class RegisterApiTest(APITestCase):
    url = reverse('accounts_api:register')

    def setUp(self):
        # The auth API is rate limited and the cache outlives a test, so every test starts with a clean count
        cache.clear()

    def data(self, **extra):
        return {
            'display_name': 'Muhammad Idris',
            'username': 'idris_k',
            'password1': PASSWORD,
            'password2': PASSWORD,
            'is_grower': True,
            **extra,
        }

    def test_register_creates_user_and_profile(self):
        response = self.client.post(self.url, self.data(is_buyer=True), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(set(response.data), USER_FIELDS)
        self.assertEqual(response.data['display_name'], 'Muhammad Idris')
        self.assertTrue(response.data['is_grower'])
        self.assertTrue(response.data['is_buyer'])
        self.assertIsNone(response.data['last_login'])
        user = User.objects.get(username='idris_k')
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.profile.display_name, 'Muhammad Idris')

    def test_register_accepts_form_data(self):
        response = self.client.post(self.url, self.data(is_grower='on'))
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_register_does_not_return_password_or_token(self):
        response = self.client.post(self.url, self.data(), format='json')
        self.assertNotIn('password', response.data)
        self.assertNotIn('token', response.data)
        self.assertNotIn(PASSWORD, response.content.decode())

    def test_register_without_role_gives_role_error(self):
        response = self.client.post(self.url, self.data(is_grower=False), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['errors']['__all__'], [ROLE_ERROR])
        self.assertFalse(User.objects.exists())

    def test_register_password_mismatch_gives_field_error(self):
        response = self.client.post(self.url, self.data(password2='something-Else-99'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('password2', response.data['errors'])

    def test_register_duplicate_username_gives_field_error(self):
        User.objects.create_user('idris_k', password=PASSWORD)
        response = self.client.post(self.url, self.data(), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('username', response.data['errors'])

    def test_register_missing_fields_gives_field_errors(self):
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        for field in ('display_name', 'username', 'password1', 'password2'):
            self.assertIn(field, response.data['errors'])

    def test_register_json_that_is_not_an_object_gives_400(self):
        for body in ('[]', '"idris_k"', '42'):
            response = self.client.post(self.url, body, content_type='application/json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('__all__', response.data['errors'])

    def test_register_malformed_json_gives_400(self):
        response = self.client.post(self.url, '{bad', content_type='application/json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_ignores_a_bad_token(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        response = self.client.post(self.url, self.data(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_register_rejects_get(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class LoginApiTest(ApiAuthTestCase):
    url = reverse('accounts_api:login')

    def login(self, password=PASSWORD):
        return self.client.post(self.url, {'username': 'idris_k', 'password': password}, format='json')

    def test_login_returns_token_and_user_fields(self):
        response = self.login()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data), USER_FIELDS | {'token'})
        self.assertEqual(response.data['token'], Token.objects.get(user=self.user).key)
        self.assertEqual(response.data['username'], 'idris_k')
        self.assertEqual(response.data['display_name'], 'Muhammad Idris')
        self.assertTrue(response.data['is_grower'])
        self.assertFalse(response.data['is_buyer'])

    def test_login_sets_last_login_from_the_user(self):
        self.assertIsNone(self.user.last_login)
        response = self.login()
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_login)
        self.assertEqual(response.data['last_login'], self.user.last_login.astimezone().isoformat())
        self.assertNotIn('last_login', response.cookies)

    def test_login_does_not_start_a_session(self):
        self.login()
        self.assertNotIn('sessionid', self.client.cookies)

    def test_login_twice_returns_the_same_token(self):
        first = self.login().data['token']
        second = self.login().data['token']
        self.assertEqual(first, second)
        self.assertEqual(Token.objects.filter(user=self.user).count(), 1)

    def test_login_does_not_return_password_or_email(self):
        content = self.login().content.decode()
        self.assertNotIn(PASSWORD, content)
        self.assertNotIn('idris@example.com', content)

    def test_login_wrong_password_gives_400_without_token(self):
        response = self.login(password='wrong-Password-1')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("don't match", response.data['errors']['__all__'][0])
        self.assertNotIn('token', response.data)
        self.assertFalse(Token.objects.exists())

    def test_login_inactive_user_gives_400(self):
        self.user.is_active = False
        self.user.save()
        response = self.login()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Token.objects.exists())

    def test_login_missing_fields_gives_field_errors(self):
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('username', response.data['errors'])
        self.assertIn('password', response.data['errors'])

    def test_login_json_that_is_not_an_object_gives_400(self):
        for body in ('[]', '"idris_k"', '42'):
            response = self.client.post(self.url, body, content_type='application/json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertFalse(Token.objects.exists())

    def test_login_ignores_a_bad_token(self):
        self.use_token('not-a-real-token')
        self.assertEqual(self.login().status_code, status.HTTP_200_OK)

    def test_login_user_without_profile_falls_back_to_username(self):
        self.profile.delete()
        response = self.login()
        self.assertEqual(response.data['display_name'], 'idris_k')
        self.assertFalse(response.data['is_grower'])
        self.assertFalse(response.data['is_buyer'])


class MeApiTest(ApiAuthTestCase):
    url = reverse('accounts_api:me')

    def test_me_with_token_returns_own_fields(self):
        self.use_token(Token.objects.create(user=self.user).key)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data), USER_FIELDS)
        self.assertEqual(response.data['username'], 'idris_k')
        self.assertNotIn('token', response.data)

    def test_me_returns_the_token_owner_only(self):
        other = User.objects.create_user('paramita', password=PASSWORD)
        Profile.objects.create(user=other, display_name='Paramita', is_buyer=True)
        Token.objects.create(user=self.user)
        self.use_token(Token.objects.create(user=other).key)
        response = self.client.get(self.url)
        self.assertEqual(response.data['username'], 'paramita')
        self.assertNotIn(Token.objects.get(user=self.user).key, response.content.decode())

    def test_me_without_token_gives_401(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response['WWW-Authenticate'], 'Token')

    def test_me_with_bad_token_gives_401(self):
        self.use_token('not-a-real-token')
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_with_wrong_scheme_gives_401(self):
        key = Token.objects.create(user=self.user).key
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {key}')
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_with_token_of_inactive_user_gives_401(self):
        self.use_token(Token.objects.create(user=self.user).key)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_ignores_a_website_session(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)


class LogoutApiTest(ApiAuthTestCase):
    url = reverse('accounts_api:logout')

    def test_logout_deletes_the_token(self):
        key = Token.objects.create(user=self.user).key
        self.use_token(key)
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Token.objects.filter(key=key).exists())

    def test_token_stops_working_after_logout(self):
        self.use_token(Token.objects.create(user=self.user).key)
        self.client.post(self.url)
        response = self.client.get(reverse('accounts_api:me'))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_only_deletes_own_token(self):
        other = User.objects.create_user('paramita', password=PASSWORD)
        other_token = Token.objects.create(user=other)
        self.use_token(Token.objects.create(user=self.user).key)
        self.client.post(self.url)
        self.assertTrue(Token.objects.filter(pk=other_token.pk).exists())

    def test_logout_without_token_gives_401(self):
        self.assertEqual(self.client.post(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_with_bad_token_gives_401(self):
        self.use_token('not-a-real-token')
        self.assertEqual(self.client.post(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_rejects_get(self):
        self.use_token(Token.objects.create(user=self.user).key)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_new_login_after_logout_gets_a_new_token(self):
        old = Token.objects.create(user=self.user).key
        self.use_token(old)
        self.client.post(self.url)
        self.client.credentials()
        response = self.client.post(
            reverse('accounts_api:login'), {'username': 'idris_k', 'password': PASSWORD}, format='json',
        )
        self.assertNotEqual(response.data['token'], old)


class WebsiteLoginUnchangedTest(ApiAuthTestCase):
    def test_website_login_still_uses_session_and_cookie(self):
        response = self.client.post(reverse('accounts:login'), {'username': 'idris_k', 'password': PASSWORD})
        self.assertEqual(response.status_code, 302)
        self.assertIn('sessionid', self.client.cookies)
        self.assertIn('last_login', response.cookies)
        self.assertFalse(Token.objects.exists())


class CorsTest(APITestCase):
    """CORS for `flutter run -d chrome`: only /api/, /media/ and /gardens/api/, only localhost origins, never credentials."""

    LOCALHOST = 'http://localhost:53421'

    def preflight(self, origin, url=None):
        return self.client.options(
            url or reverse('accounts_api:login'),
            HTTP_ORIGIN=origin,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS='authorization, content-type',
        )

    def assert_allowed_preflight(self, origin):
        response = self.preflight(origin)
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), origin)
        allowed = {h.strip().lower() for h in response.headers.get('Access-Control-Allow-Headers', '').split(',')}
        self.assertIn('authorization', allowed)
        self.assertIn('content-type', allowed)
        self.assertNotIn('Access-Control-Allow-Credentials', response.headers)

    def test_preflight_from_localhost(self):
        self.assert_allowed_preflight(self.LOCALHOST)

    def test_preflight_from_127_0_0_1(self):
        self.assert_allowed_preflight('http://127.0.0.1:8080')

    def test_normal_api_get_has_the_header_too(self):
        response = self.client.get(reverse('forum_api:forum_list'), HTTP_ORIGIN=self.LOCALHOST)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), self.LOCALHOST)
        self.assertNotIn('Access-Control-Allow-Credentials', response.headers)

    def test_other_origins_get_no_header(self):
        for origin in ('https://evil.example', 'http://localhost.evil.example', 'https://localhost:53421'):
            with self.subTest(origin=origin):
                for response in (self.preflight(origin), self.client.get(reverse('forum_api:forum_list'), HTTP_ORIGIN=origin)):
                    self.assertNotIn('Access-Control-Allow-Origin', response.headers)
                    self.assertNotIn('Access-Control-Allow-Credentials', response.headers)

    def test_website_pages_get_no_header_even_from_localhost(self):
        for url in (reverse('accounts:login'), reverse('main:show_main'), '/admin/login/'):
            with self.subTest(url=url):
                response = self.client.get(url, HTTP_ORIGIN=self.LOCALHOST)
                self.assertNotIn('Access-Control-Allow-Origin', response.headers)
                self.assertNotIn('Access-Control-Allow-Credentials', response.headers)
        response = self.preflight(self.LOCALHOST, url=reverse('accounts:login'))
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)

    def test_media_gets_the_header_for_flutter_image_downloads(self):
        response = self.client.get('/media/forum/missing.jpg', HTTP_ORIGIN=self.LOCALHOST)
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), self.LOCALHOST)
        # /static/ is left to WhiteNoise, which already sends "*" on public files; corsheaders must not echo the origin
        response = self.client.get('/static/css/style.css', HTTP_ORIGIN=self.LOCALHOST)
        self.assertNotEqual(response.headers.get('Access-Control-Allow-Origin'), self.LOCALHOST)

    def test_gardens_api_gets_the_header_but_gardens_pages_do_not(self):
        origin = 'http://localhost:5000'
        response = self.client.get('/gardens/api/explore/', HTTP_ORIGIN=origin)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), origin)
        # The normal website page must stay without it
        response = self.client.get('/gardens/explore/', HTTP_ORIGIN=origin)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)


class AuthThrottleTest(ApiAuthTestCase):
    """Login and register allow 10 tries a minute per client, then answer 429."""

    def test_eleventh_login_in_a_minute_is_refused(self):
        url = reverse('accounts_api:login')
        # The first 10 get their normal answers: wrong passwords stay 400, the right one is 200
        for attempt in range(9):
            response = self.client.post(url, {'username': 'idris_k', 'password': 'wrong'}, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, attempt)
        response = self.client.post(url, {'username': 'idris_k', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.post(url, {'username': 'idris_k', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn('Retry-After', response.headers)

    def test_eleventh_register_in_a_minute_is_refused(self):
        url = reverse('accounts_api:register')
        for attempt in range(10):
            response = self.client.post(url, {}, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, attempt)
        response = self.client.post(url, {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_login_and_register_share_the_auth_limit_per_client(self):
        # Same scope, so a client can't get 10 more guesses by switching endpoint
        for _ in range(5):
            self.client.post(reverse('accounts_api:login'), {'username': 'idris_k', 'password': 'wrong'}, format='json')
            self.client.post(reverse('accounts_api:register'), {}, format='json')
        response = self.client.post(reverse('accounts_api:login'), {'username': 'idris_k', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_other_clients_and_the_website_login_are_not_limited(self):
        for _ in range(11):
            self.client.post(reverse('accounts_api:login'), {'username': 'idris_k', 'password': 'wrong'}, format='json')
        # Another IP address has its own count
        response = self.client.post(
            reverse('accounts_api:login'), {'username': 'idris_k', 'password': PASSWORD}, format='json', REMOTE_ADDR='10.0.0.9',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # The website's HTML login is out of scope and still answers normally
        response = self.client.post(reverse('accounts:login'), {'username': 'idris_k', 'password': PASSWORD})
        self.assertEqual(response.status_code, 302)



TEBET_TIMUR = '31.74.01.1001'


class ProfileEndpointsTestCase(ApiAuthTestCase):
    """The app's token versions of the profile page. A second user checks nothing leaks across accounts."""

    def setUp(self):
        super().setUp()
        self.profile.adm4_code, self.profile.area, self.profile.city = TEBET_TIMUR, 'Tebet', 'Jakarta Selatan'
        self.profile.save()
        self.token = Token.objects.create(user=self.user)
        self.other = User.objects.create_user('sekar_a', password=PASSWORD)
        self.other_profile = Profile.objects.create(user=self.other, display_name='Sekar', is_buyer=True, bio='Buyer bio')
        self.other_token = Token.objects.create(user=self.other)
        self.use_token(self.token.key)

    def assert_needs_token(self, method, url, data=None):
        self.client.credentials()
        self.assertEqual(getattr(self.client, method)(url, data, format='json').status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(getattr(self.client, method)(url, data, format='json').status_code, status.HTTP_401_UNAUTHORIZED)
        # A website session is not enough either: these endpoints take a token only
        self.client.credentials()
        self.client.force_login(self.user)
        self.assertEqual(getattr(self.client, method)(url, data, format='json').status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.logout()
        self.use_token(self.token.key)

    def assert_other_user_untouched(self):
        self.other.refresh_from_db()
        self.other_profile.refresh_from_db()
        self.assertTrue(self.other.check_password(PASSWORD))
        self.assertEqual(self.other_profile.display_name, 'Sekar')
        self.assertEqual(self.other_profile.bio, 'Buyer bio')
        self.assertTrue(Token.objects.filter(key=self.other_token.key).exists())


class ProfileApiTest(ProfileEndpointsTestCase):
    url = reverse('accounts_api:profile')

    def payload(self, **extra):
        return {'display_name': 'Idris K', 'bio': 'Chili on the balcony', 'phone': '+62 812 0000 0000',
                'contact_email': 'idris@example.com', 'is_grower': True, 'is_buyer': True, **extra}

    def test_needs_a_token(self):
        self.assert_needs_token('get', self.url)
        self.assert_needs_token('post', self.url, self.payload())

    def test_get_returns_own_profile(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {
            'username': 'idris_k', 'display_name': 'Muhammad Idris', 'bio': '', 'phone': '', 'contact_email': '',
            'is_grower': True, 'is_buyer': False, 'location': TEBET_TIMUR, 'area': 'Tebet', 'city': 'Jakarta Selatan',
        })

    def test_get_creates_a_missing_profile(self):
        self.profile.delete()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['display_name'], 'idris_k')
        self.assertTrue(Profile.objects.filter(user=self.user).exists())

    def test_save_without_location_keeps_the_area(self):
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()['display_name'], 'Idris K')
        self.assertEqual(response.json()['is_buyer'], True)
        self.assertEqual((response.json()['location'], response.json()['area'], response.json()['city']),
                         (TEBET_TIMUR, 'Tebet', 'Jakarta Selatan'))
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.display_name, self.profile.adm4_code), ('Idris K', TEBET_TIMUR))
        self.assert_other_user_untouched()

    def test_save_with_a_valid_code_updates_the_area(self):
        response = self.client.post(self.url, self.payload(location='31.71.05.1002'), format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual((response.json()['location'], response.json()['area'], response.json()['city']),
                         ('31.71.05.1002', 'Cempaka Putih', 'Jakarta Pusat'))

    def test_save_with_an_unknown_code_is_400(self):
        response = self.client.post(self.url, self.payload(location='99.99.99.9999'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('location', response.json()['errors'])
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.adm4_code, TEBET_TIMUR)

    def test_form_errors_use_the_errors_shape(self):
        response = self.client.post(self.url, self.payload(display_name='', is_grower=False, is_buyer=False), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        errors = response.json()['errors']
        self.assertIn('display_name', errors)
        self.assertEqual(errors['__all__'], [ROLE_ERROR])
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.display_name, 'Muhammad Idris')

    def test_non_object_body(self):
        response = self.client.post(self.url, ['not', 'an', 'object'], format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json(), {'errors': {'__all__': ['Send the fields as a JSON object or form data.']}})

    def test_user_id_in_the_body_is_ignored(self):
        response = self.client.post(self.url, self.payload(user=self.other.pk, username='sekar_a', id=self.other_profile.pk), format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['username'], 'idris_k')
        self.assert_other_user_untouched()


class LocationsApiTest(ProfileEndpointsTestCase):
    url = reverse('accounts_api:locations')

    def test_needs_a_token(self):
        self.assert_needs_token('get', self.url)

    def test_search_is_case_insensitive(self):
        response = self.client.get(self.url, {'q': 'tebet TIMUR'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn({'code': TEBET_TIMUR, 'label': 'Tebet Timur, Tebet, Jakarta Selatan'}, response.json())
        for item in response.json():
            self.assertIn('tebet timur', item['label'].lower())

    def test_at_most_20_results(self):
        response = self.client.get(self.url, {'q': 'a'})
        self.assertEqual(len(response.json()), 20)

    def test_no_query_gives_an_empty_list(self):
        self.assertEqual(self.client.get(self.url).json(), [])
        self.assertEqual(self.client.get(self.url, {'q': '   '}).json(), [])

    def test_no_match(self):
        self.assertEqual(self.client.get(self.url, {'q': 'atlantis'}).json(), [])


class PasswordApiTest(ProfileEndpointsTestCase):
    url = reverse('accounts_api:password')
    NEW = 'chili-Rooftop-77'

    def payload(self, old=PASSWORD, new=NEW, confirm=NEW):
        return {'old_password': old, 'new_password1': new, 'new_password2': confirm}

    def test_needs_a_token(self):
        self.assert_needs_token('post', self.url, self.payload())
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_change_password(self):
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {'message': 'Password updated.'})
        # The current token keeps working
        self.assertEqual(self.client.get(reverse('accounts_api:me')).status_code, status.HTTP_200_OK)
        self.assert_other_user_untouched()

        self.client.credentials()
        login = reverse('accounts_api:login')
        self.assertEqual(self.client.post(login, {'username': 'idris_k', 'password': self.NEW}, format='json').status_code, 200)
        self.assertEqual(self.client.post(login, {'username': 'idris_k', 'password': PASSWORD}, format='json').status_code, 400)

    def test_wrong_old_password(self):
        response = self.client.post(self.url, self.payload(old='wrong'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('old_password', response.json()['errors'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_mismatch_and_weak_passwords(self):
        response = self.client.post(self.url, self.payload(confirm='something-Else-99'), format='json')
        self.assertIn('new_password2', response.json()['errors'])
        response = self.client.post(self.url, self.payload(new='12345678', confirm='12345678'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('new_password2', response.json()['errors'])

    def test_non_object_body(self):
        self.assertEqual(self.client.post(self.url, 'text', format='json').status_code, status.HTTP_400_BAD_REQUEST)

    def test_rate_limited(self):
        for _ in range(10):
            self.client.post(self.url, self.payload(old='wrong'), format='json')
        response = self.client.post(self.url, self.payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))


class DeleteApiTest(ProfileEndpointsTestCase):
    url = reverse('accounts_api:delete')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media_root = tempfile.mkdtemp()
        cls.media_override = override_settings(MEDIA_ROOT=cls.media_root)
        cls.media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.media_override.disable()
        shutil.rmtree(cls.media_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.files = self.add_data(self.user, replier=self.other)
        self.other_files = self.add_data(self.other, replier=self.user)

    @staticmethod
    def add_data(user, replier):
        image = lambda name: SimpleUploadedFile(name, b'not really a jpeg', content_type='image/jpeg')
        garden = Garden.objects.create(owner=user, name='Balcony', location='Tebet', growing_method='Pots', photo=image('g.jpg'))
        planting = Planting.objects.create(garden=garden, crop='Chili', planting_date=datetime.date(2026, 10, 1), photo=image('p.jpg'))
        entry = JournalEntry.objects.create(
            planting=planting, date=datetime.date(2026, 10, 2), time=datetime.time(7, 30), height_cm=3, observation='Sprouted',
        )
        photo = EntryPhoto.objects.create(entry=entry, image=image('j.jpg'))
        HarvestListing.objects.create(
            owner=user, title='Chili', description='Hot', category='vegetables', quantity=1, unit='kg', price=10000, area='Tebet',
        )
        question = Forum.objects.create(author=user, title='Aphids?', description='Help', image=image('f.jpg'))
        Reply.objects.create(forum=question, author=replier, body='Try neem oil')
        return [garden.photo.name, planting.photo.name, photo.image.name, question.image.name]

    def test_needs_a_token(self):
        self.assert_needs_token('post', self.url, {'password': PASSWORD})
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_wrong_password_deletes_nothing(self):
        response = self.client.post(self.url, {'password': 'wrong'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('password', response.json()['errors'])
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertTrue(Garden.objects.filter(owner=self.user).exists())
        for name in self.files:
            self.assertTrue(default_storage.exists(name))

    def test_missing_password_and_non_object_body(self):
        self.assertIn('password', self.client.post(self.url, {}, format='json').json()['errors'])
        self.assertEqual(self.client.post(self.url, [PASSWORD], format='json').status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_delete_removes_user_token_data_and_files(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url, {'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(User.objects.filter(username='idris_k').exists())
        self.assertFalse(Token.objects.filter(key=self.token.key).exists())
        self.assertFalse(Garden.objects.filter(owner__username='idris_k').exists())
        self.assertFalse(HarvestListing.objects.filter(owner__username='idris_k').exists())
        self.assertFalse(Forum.objects.filter(author__username='idris_k').exists())
        self.assertFalse(Reply.objects.filter(author__username='idris_k').exists())
        for name in self.files:
            self.assertFalse(default_storage.exists(name), name)
        # The old token now gets 401
        self.assertEqual(self.client.get(reverse('accounts_api:me')).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_other_user_is_untouched(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url, {'password': PASSWORD}, format='json')
        self.assert_other_user_untouched()
        self.assertTrue(Garden.objects.filter(owner=self.other).exists())
        self.assertTrue(HarvestListing.objects.filter(owner=self.other).exists())
        self.assertTrue(Forum.objects.filter(author=self.other).exists())
        for name in self.other_files:
            self.assertTrue(default_storage.exists(name), name)

    def test_only_the_token_owner_is_deleted_whatever_the_body_says(self):
        response = self.client.post(self.url, {'password': PASSWORD, 'user': self.other.pk, 'username': 'sekar_a'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.other.pk).exists())

    def test_last_superuser_cannot_delete(self):
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        response = self.client.post(self.url, {'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('__all__', response.json()['errors'])
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_rate_limited(self):
        for _ in range(10):
            self.client.post(self.url, {'password': 'wrong'}, format='json')
        response = self.client.post(self.url, {'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
