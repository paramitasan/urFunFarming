from datetime import date, time, timedelta
from decimal import Decimal

import requests

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from accounts.models import Profile
from care.models import CareSettings, CareTask
from care.tests import day_at, make_planting
from weather.testing import bmkg_payload, patch_bmkg, slots_from_now

TASKS_URL = reverse('care_api:task_list')
MY_PLANTINGS_URL = reverse('care_api:my_plantings')
SETTINGS_URL = reverse('care_api:care_settings')
WEATHER_URL = reverse('care_api:care_weather')


def task_url(task):
    return reverse('care_api:task_detail', args=[task.pk])

def status_url(task):
    return reverse('care_api:task_status', args=[task.pk])


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class CareApiTestCase(APITestCase):
    """Two growers with a planting each and a buyer. Only the weather endpoint needs BMKG."""

    def setUp(self):
        self.grower = User.objects.create_user('rina', password='Seedling-Tray-42')
        Profile.objects.create(user=self.grower, display_name='Rina', is_grower=True)
        self.other = User.objects.create_user('budi', password='Seedling-Tray-42')
        Profile.objects.create(user=self.other, display_name='Budi', is_grower=True)
        self.buyer = User.objects.create_user('sari', password='Seedling-Tray-42')
        Profile.objects.create(user=self.buyer, display_name='Sari', is_buyer=True)

        self.planting = make_planting(self.grower, crop='Cherry tomato')
        self.their_planting = make_planting(self.other, crop='Mango')

    def use_token(self, user):
        # Log in the way the phone does, with the token in the Authorization header
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')

    def make_task(self, owner=None, planting=None, **fields):
        values = {'title': 'Water the tomatoes', 'target_date': date(2026, 10, 28), **fields}
        return CareTask.objects.create(owner=owner or self.grower, planting=planting or self.planting, **values)

    def task_body(self, **changes):
        return {
            'activity': 'water', 'planting': self.planting.pk, 'title': 'Water the tomatoes',
            'target_date': '2026-10-28', 'target_time': '07:00', 'notes': 'Skip if it rains.', 'status': 'todo',
            **changes,
        }


class CareApiAccessTest(CareApiTestCase):
    def test_every_endpoint_needs_a_token(self):
        task = self.make_task()
        for url in (TASKS_URL, task_url(task), status_url(task), MY_PLANTINGS_URL, SETTINGS_URL, WEATHER_URL):
            self.assertEqual(self.client.get(url).status_code, status.HTTP_401_UNAUTHORIZED, url)
        self.assertEqual(self.client.post(TASKS_URL, self.task_body(), format='json').status_code, 401)
        self.assertEqual(self.client.post(status_url(task), {'status': 'completed'}, format='json').status_code, 401)
        self.assertEqual(self.client.delete(task_url(task)).status_code, 401)
        self.assertEqual(CareTask.objects.count(), 1)

    def test_a_buyer_gets_403_like_the_grower_only_pages(self):
        task = self.make_task()
        self.use_token(self.buyer)
        for url in (TASKS_URL, task_url(task), status_url(task), MY_PLANTINGS_URL, SETTINGS_URL, WEATHER_URL):
            response = self.client.get(url)
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, url)
            self.assertIn('Only growers can do this', response.data['detail'])
        self.assertEqual(self.client.delete(task_url(task)).status_code, 403)


class CareTaskListApiTest(CareApiTestCase):
    def test_lists_my_tasks_with_the_labels_the_app_shows(self):
        task = self.make_task(activity='check_ph', target_time=time(7))
        self.use_token(self.grower)
        response = self.client.get(TASKS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual((response.data['count'], response.data['page'], response.data['num_pages']), (1, 1, 1))
        [item] = response.data['results']
        self.assertEqual((item['id'], item['planting']), (task.pk, self.planting.pk))
        self.assertEqual(item['planting_label'], 'Cherry tomato · Balcony rack, Tebet')
        self.assertEqual((item['activity_label'], item['status_label']), ('Check pH', 'To do'))
        self.assertEqual(item['target_time'], '07:00')   # 07:00:00 would show up in the app
        self.assertEqual(item['notes'], '')

    def test_status_filter_and_the_totals_behind_it(self):
        for state, count in (('todo', 3), ('in_progress', 2), ('completed', 2)):
            for i in range(count):
                self.make_task(title=f'{state} {i}', status=state)
        self.use_token(self.grower)
        response = self.client.get(TASKS_URL)
        # "To do" is the default filter. The totals count every task whatever is filtered
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(response.data['totals'], {'all': 7, 'todo': 3, 'in_progress': 2, 'completed': 2})
        self.assertEqual(self.client.get(TASKS_URL, {'status': 'all'}).data['count'], 7)
        self.assertEqual(self.client.get(TASKS_URL, {'status': 'completed'}).data['count'], 2)
        # An unknown filter falls back to the default instead of failing
        self.assertEqual(self.client.get(TASKS_URL, {'status': 'nope'}).data['count'], 3)

    def test_the_four_sorts(self):
        early = self.make_task(title='Early', target_date=date(2026, 10, 27), target_time=time(9))
        late = self.make_task(title='Late', target_date=date(2026, 10, 30))
        okra = self.make_task(title='Okra', planting=make_planting(self.grower, crop='Okra'),
                              target_date=date(2026, 10, 28))
        self.use_token(self.grower)

        def ids(sort):
            return [item['id'] for item in self.client.get(TASKS_URL, {'sort': sort}).data['results']]

        self.assertEqual(ids('soonest'), [early.pk, okra.pk, late.pk])
        self.assertEqual(ids('latest'), [late.pk, okra.pk, early.pk])
        # By plant name, so both Cherry tomato tasks come before the Okra one
        self.assertEqual(ids('plant'), [early.pk, late.pk, okra.pk])
        self.assertEqual(ids('newest'), [okra.pk, late.pk, early.pk])
        self.assertEqual(ids('nope'), [early.pk, okra.pk, late.pk])

    def test_another_growers_tasks_are_never_listed(self):
        self.make_task(title='Rina task')
        self.make_task(owner=self.other, planting=self.their_planting, title='Budi task')
        self.use_token(self.grower)
        titles = [item['title'] for item in self.client.get(TASKS_URL, {'status': 'all'}).data['results']]
        self.assertEqual(titles, ['Rina task'])


class CareTaskCreateApiTest(CareApiTestCase):
    def test_creates_a_task_for_the_grower_from_the_token(self):
        self.use_token(self.grower)
        response = self.client.post(TASKS_URL, self.task_body(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        task = CareTask.objects.get(pk=response.data['id'])
        self.assertEqual((task.owner, task.planting, task.target_time), (self.grower, self.planting, time(7)))
        self.assertEqual(response.data['planting_label'], 'Cherry tomato · Balcony rack, Tebet')
        self.assertEqual((response.data['target_date'], response.data['status']), ('2026-10-28', 'todo'))

    def test_a_blank_title_is_built_from_the_activity_and_the_plant(self):
        self.use_token(self.grower)
        response = self.client.post(TASKS_URL, self.task_body(title=''), format='json')
        self.assertEqual(response.data['title'], 'Water Cherry tomato')
        # Leaving the field out works the same way, as does leaving out the status
        body = self.task_body()
        del body['title'], body['status']
        response = self.client.post(TASKS_URL, body, format='json')
        self.assertEqual((response.data['title'], response.data['status']), ('Water Cherry tomato', 'todo'))

    def test_someone_elses_planting_is_refused(self):
        self.use_token(self.grower)
        response = self.client.post(TASKS_URL, self.task_body(planting=self.their_planting.pk), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['errors']['planting'],
                         ['Select a valid choice. That choice is not one of the available choices.'])
        self.assertFalse(CareTask.objects.exists())

    def test_follows_the_website_form_rules(self):
        self.use_token(self.grower)
        cases = [
            (self.task_body(target_date=''), 'target_date', 'This field is required.'),
            (self.task_body(planting=None), 'planting', 'This field is required.'),
            (self.task_body(activity='dance'), 'activity',
             'Select a valid choice. dance is not one of the available choices.'),
        ]
        for body, field, message in cases:
            response = self.client.post(TASKS_URL, body, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.data['errors'][field], [message])
        self.assertFalse(CareTask.objects.exists())

    def test_body_must_be_an_object(self):
        self.use_token(self.grower)
        response = self.client.post(TASKS_URL, ['not', 'an', 'object'], format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('__all__', response.data['errors'])


class CareTaskDetailApiTest(CareApiTestCase):
    def test_reads_one_task_without_a_time(self):
        task = self.make_task()
        self.use_token(self.grower)
        response = self.client.get(task_url(task))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['title'], 'Water the tomatoes')
        self.assertIsNone(response.data['target_time'])
        self.assertEqual(response.data['notes'], '')

    def test_put_replaces_the_task(self):
        task = self.make_task()
        self.use_token(self.grower)
        body = self.task_body(title='Water twice', status='in_progress', target_time='18:30')
        response = self.client.put(task_url(task), body, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual((response.data['status_label'], response.data['target_time']), ('In progress', '18:30'))
        task.refresh_from_db()
        self.assertEqual((task.title, task.status), ('Water twice', 'in_progress'))

    def test_put_without_a_status_keeps_the_one_it_has(self):
        task = self.make_task(status='in_progress')
        self.use_token(self.grower)
        body = self.task_body()
        del body['status']
        self.assertEqual(self.client.put(task_url(task), body, format='json').data['status'], 'in_progress')

    def test_put_needs_the_whole_task(self):
        task = self.make_task()
        self.use_token(self.grower)
        response = self.client.put(task_url(task), {'title': 'Only this'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('planting', response.data['errors'])
        self.assertIn('target_date', response.data['errors'])

    def test_delete_leaves_no_body(self):
        task = self.make_task()
        self.use_token(self.grower)
        response = self.client.delete(task_url(task))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(response.content, b'')   # the app mustn't read JSON from a 204
        self.assertFalse(CareTask.objects.exists())

    def test_another_growers_task_is_a_404(self):
        task = self.make_task(owner=self.other, planting=self.their_planting)
        self.use_token(self.grower)
        self.assertEqual(self.client.get(task_url(task)).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.put(task_url(task), self.task_body(), format='json').status_code, 404)
        self.assertEqual(self.client.delete(task_url(task)).status_code, 404)
        self.assertEqual(self.client.get(reverse('care_api:task_detail', args=[99999])).status_code, 404)
        task.refresh_from_db()
        self.assertEqual(task.title, 'Water the tomatoes')


class CareTaskStatusApiTest(CareApiTestCase):
    def test_moves_a_task_along(self):
        task = self.make_task()
        self.use_token(self.grower)
        response = self.client.post(status_url(task), {'status': 'completed'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual((response.data['status'], response.data['status_label']), ('completed', 'Completed'))
        task.refresh_from_db()
        self.assertEqual(task.status, 'completed')

    def test_an_unknown_status_changes_nothing(self):
        task = self.make_task(status='in_progress')
        self.use_token(self.grower)
        response = self.client.post(status_url(task), {'status': 'done'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('status', response.data['errors'])
        task.refresh_from_db()
        self.assertEqual(task.status, 'in_progress')

    def test_another_growers_task_is_a_404(self):
        task = self.make_task(owner=self.other, planting=self.their_planting)
        self.use_token(self.grower)
        response = self.client.post(status_url(task), {'status': 'completed'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        task.refresh_from_db()
        self.assertEqual(task.status, 'todo')


class MyPlantingsApiTest(CareApiTestCase):
    def test_lists_only_my_plantings_with_the_dropdown_label(self):
        self.use_token(self.grower)
        response = self.client.get(MY_PLANTINGS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual((response.data['count'], response.data['page'], response.data['num_pages']), (1, 1, 1))
        [planting] = response.data['results']
        self.assertEqual(planting, {
            'id': self.planting.pk,
            'label': 'Cherry tomato · Balcony rack, Tebet',
            'display_name': 'Cherry tomato',
            'garden_name': 'Balcony rack',
        })


class CareSettingsApiTest(CareApiTestCase):
    def test_the_first_read_writes_the_defaults(self):
        self.use_token(self.grower)
        self.assertFalse(CareSettings.objects.exists())
        response = self.client.get(SETTINGS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            (response.data['max_rain_mm'], response.data['max_temp_c'], response.data['max_wind_kmh']),
            (Decimal('2'), Decimal('32'), Decimal('15')),
        )
        # Numbers, not strings like "32.0"
        self.assertEqual(response.json()['max_temp_c'], 32)
        self.assertEqual(CareSettings.objects.count(), 1)

    def test_put_saves_the_three_limits(self):
        self.use_token(self.grower)
        body = {'max_rain_mm': 1, 'max_temp_c': '30.5', 'max_wind_kmh': 10}
        response = self.client.put(SETTINGS_URL, body, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['max_temp_c'], Decimal('30.5'))
        saved = CareSettings.for_user(self.grower)
        self.assertEqual((saved.max_rain_mm, saved.max_temp_c, saved.max_wind_kmh),
                         (Decimal('1'), Decimal('30.5'), Decimal('10')))

    def test_the_defaults_come_along_so_the_app_can_reset(self):
        self.use_token(self.grower)
        response = self.client.get(SETTINGS_URL)
        self.assertEqual(response.data['defaults'],
                         {'max_rain_mm': 2.0, 'max_temp_c': 32.0, 'max_wind_kmh': 15.0})
        # Changing the limits must not change what reset would put back
        self.client.put(SETTINGS_URL, {'max_rain_mm': '1', 'max_temp_c': '20', 'max_wind_kmh': '5'})
        self.assertEqual(self.client.get(SETTINGS_URL).data['defaults']['max_temp_c'], 32.0)

    def test_a_limit_over_the_maximum_is_refused(self):
        self.use_token(self.grower)
        body = {'max_rain_mm': 1, 'max_temp_c': 60, 'max_wind_kmh': 10}
        response = self.client.put(SETTINGS_URL, body, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['errors']['max_temp_c'], ['Ensure this value is less than or equal to 50.'])
        # The row from the first read keeps its defaults
        self.assertEqual(CareSettings.for_user(self.grower).max_temp_c, Decimal('32'))

    def test_put_needs_an_object(self):
        self.use_token(self.grower)
        response = self.client.put(SETTINGS_URL, ['2', '32', '15'], format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('__all__', response.data['errors'])


class CareWeatherApiTest(CareApiTestCase):
    """The weather endpoint with BMKG mocked, so no test ever reaches the network."""

    def setUp(self):
        super().setUp()
        cache.clear()
        patcher = patch_bmkg(bmkg_payload(slots_from_now()))
        self.remote = patcher.start()
        self.addCleanup(patcher.stop)
        self.use_token(self.grower)

    def test_todays_hours_are_marked_against_my_limits(self):
        response = self.client.get(WEATHER_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['available'])
        self.assertEqual(response.data['error'], '')
        today = response.data['today']
        self.assertTrue(all(slot['good'] for slot in today['slots']))
        self.assertEqual(today['summary'], 'No rain expected today. Every slot today is within your limits.')
        self.assertFalse(today['rain'])
        slot = today['slots'][0]
        self.assertEqual((slot['temp'], slot['rain_mm'], slot['wind_kmh']), (28, 0, 5))
        self.assertEqual(slot['description'], 'Sunny')
        self.assertTrue(slot['time'].endswith('+07:00'))   # Jakarta time, not UTC

    def test_hours_over_a_limit_are_not_good_and_give_no_best_times(self):
        self.remote.return_value.json.return_value = bmkg_payload(slots_from_now(t=40))
        response = self.client.get(WEATHER_URL)
        self.assertTrue(response.data['available'])
        self.assertFalse(any(slot['good'] for slot in response.data['today']['slots']))
        self.assertEqual(response.data['best_times'], [])
        self.assertIn('No hours meet your limits today.', response.data['today']['summary'])

    def test_best_times_are_the_windows_from_the_task_form(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.remote.return_value.json.return_value = bmkg_payload(
            [{'time': day_at(tomorrow, hour), 't': 27, 'tp': 0, 'ws': 4, 'hu': 70} for hour in (6, 9, 12)]
        )
        [window] = self.client.get(WEATHER_URL).data['best_times']
        self.assertEqual(window['label'], f'{tomorrow:%a} 06:00-15:00')
        self.assertEqual((window['date'], window['time']), (tomorrow.isoformat(), '06:00'))
        self.assertEqual((window['temp'], window['rain_mm'], window['description']), (27, 0, 'Sunny'))

    def test_the_card_knows_the_place_and_when_it_was_read(self):
        response = self.client.get(WEATHER_URL)
        self.assertTrue(response.data['location_name'])
        self.assertIsNotNone(response.data['fetched_at'])

    def test_a_silent_bmkg_still_answers_200(self):
        self.remote.side_effect = requests.ConnectionError('down')
        response = self.client.get(WEATHER_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['available'])
        self.assertEqual(response.data['error'], 'Weather is unavailable right now')
        self.assertEqual(response.data['today'], {'summary': '', 'rain': False, 'slots': []})
        self.assertEqual((response.data['later'], response.data['best_times']), ([], []))
