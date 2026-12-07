import shutil
import tempfile
from unittest.mock import patch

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
from forum.models import Forum, ForumVote, Reply, ReplyVote
from forum.views import FORUMS_PER_PAGE

from .tests_forum_CRUD import image_file

VISITOR_FIELDS = {'id', 'title', 'topic', 'topic_label', 'is_answered', 'vote_count', 'reply_count'}
MEMBER_FIELDS = VISITOR_FIELDS | {'description', 'image', 'author', 'created_at', 'is_edited', 'user_voted'}
LIST_URL = reverse('forum_api:forum_list')
DETAIL_FIELDS = MEMBER_FIELDS | {'updated_at', 'replies'}
REPLY_FIELDS = {'id', 'body', 'author', 'created_at', 'updated_at', 'is_edited', 'vote_count', 'user_voted'}
TOPICS_URL = reverse('forum_api:forum_topics')

def make_user(username, display_name, email=''):
    user = User.objects.create_user(username, password='pass12345', email=email)
    Profile.objects.create(user=user, display_name=display_name)
    return user


def make_forum(author, **extra):
    data = {'title': 'A question', 'description': 'Some description', 'topic': Forum.Topic.PLANT_CARE}
    data.update(extra)
    return Forum.objects.create(author=author, **data)


class ForumApiTestCase(APITestCase):
    def setUp(self):
        # The auth API is rate limited and the cache outlives a test, so every test starts with a clean count
        cache.clear()
        media = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        self.addCleanup(override.disable)

        self.alice = make_user('alice', 'Alice Green', email='alice@example.com')
        self.bob = make_user('bob', 'Bob Brown', email='bob@example.com')

    def use_token(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')

    def results(self, **params):
        response = self.client.get(LIST_URL, params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data['results']


class ForumListVisitorTest(ForumApiTestCase):
    def test_visitor_sees_only_list_page_fields(self):
        forum = make_forum(self.alice, image=image_file())
        Reply.objects.create(forum=forum, author=self.bob, body='Water less')
        ForumVote.objects.create(forum=forum, user=self.bob)
        [item] = self.results()
        self.assertEqual(set(item), VISITOR_FIELDS)
        self.assertEqual(item['title'], 'A question')
        self.assertEqual(item['topic_label'], 'Plant care')
        self.assertEqual(item['reply_count'], 1)
        self.assertEqual(item['vote_count'], 1)

    def test_visitor_never_sees_author_or_description(self):
        make_forum(self.alice, description='secret-ish body text')
        content = self.client.get(LIST_URL).content.decode()
        self.assertNotIn('alice', content)
        self.assertNotIn('Alice Green', content)
        self.assertNotIn('secret-ish', content)

    def test_visitor_search_matches_titles_only(self):
        make_forum(self.alice, title='Tomato leaves', description='yellow spots')
        self.assertEqual(len(self.results(q='tomato')), 1)
        self.assertEqual(self.results(q='yellow'), [])

    def test_visitor_cannot_use_show_mine(self):
        make_forum(self.alice)
        self.assertEqual(len(self.results(show='mine')), 1)

    def test_bad_token_on_open_list_gives_401(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(self.client.get(LIST_URL).status_code, status.HTTP_401_UNAUTHORIZED)


class ForumListFilterTest(ForumApiTestCase):
    def test_topic_and_answered_filters(self):
        make_forum(self.alice, title='Wet', topic=Forum.Topic.HYDROPONICS, is_answered=True)
        make_forum(self.alice, title='Dry', topic=Forum.Topic.BALCONY)
        self.assertEqual([f['title'] for f in self.results(topic='hydroponics')], ['Wet'])
        self.assertEqual([f['title'] for f in self.results(show='answered')], ['Wet'])
        self.assertEqual([f['title'] for f in self.results(show='unanswered')], ['Dry'])

    def test_bad_filter_values_fall_back(self):
        make_forum(self.alice)
        self.assertEqual(len(self.results(topic='nope', show='nope', sort='nope')), 1)

    def test_sorts(self):
        older = make_forum(self.alice, title='Older')
        newer = make_forum(self.alice, title='Newer')
        Reply.objects.create(forum=older, author=self.bob, body='hi')
        ForumVote.objects.create(forum=older, user=self.bob)
        self.assertEqual([f['title'] for f in self.results()], ['Newer', 'Older'])
        self.assertEqual([f['title'] for f in self.results(sort='oldest')], ['Older', 'Newer'])
        self.assertEqual([f['title'] for f in self.results(sort='answers')], ['Older', 'Newer'])
        self.assertEqual([f['title'] for f in self.results(sort='asked')], ['Older', 'Newer'])
        self.assertEqual(newer.pk, self.results()[0]['id'])

    def test_pagination_and_bad_page_is_clamped(self):
        for i in range(FORUMS_PER_PAGE + 1):
            make_forum(self.alice, title=f'Q{i}')
        first = self.client.get(LIST_URL).data
        self.assertEqual((first['count'], first['page'], first['num_pages']), (FORUMS_PER_PAGE + 1, 1, 2))
        self.assertEqual(len(first['results']), FORUMS_PER_PAGE)
        last = self.client.get(LIST_URL, {'page': 99}).data
        self.assertEqual((last['page'], len(last['results'])), (2, 1))
        self.assertEqual(self.client.get(LIST_URL, {'page': 'abc'}).data['page'], 1)


class ForumListMemberTest(ForumApiTestCase):
    def test_member_sees_author_description_and_own_vote(self):
        forum = make_forum(self.alice, image=image_file())
        ForumVote.objects.create(forum=forum, user=self.bob)
        self.use_token(self.bob)
        [item] = self.results()
        self.assertEqual(set(item), MEMBER_FIELDS)
        self.assertEqual(item['author'], {'username': 'alice', 'display_name': 'Alice Green', 'initials': 'AG'})
        self.assertEqual(item['description'], 'Some description')
        self.assertTrue(item['image'].startswith('http://testserver/'))
        self.assertTrue(item['user_voted'])
        self.assertFalse(item['is_edited'])

    def test_member_never_sees_emails(self):
        make_forum(self.alice)
        self.use_token(self.bob)
        self.assertNotIn('@example.com', self.client.get(LIST_URL).content.decode())

    def test_member_search_matches_descriptions(self):
        make_forum(self.alice, title='Tomato leaves', description='yellow spots')
        self.use_token(self.bob)
        self.assertEqual(len(self.results(q='yellow')), 1)

    def test_show_mine(self):
        make_forum(self.alice, title='Mine')
        make_forum(self.bob, title='Theirs')
        self.use_token(self.alice)
        self.assertEqual([f['title'] for f in self.results(show='mine')], ['Mine'])

    def test_website_session_also_works(self):
        make_forum(self.alice)
        self.client.force_login(self.bob)
        self.assertEqual(set(self.results()[0]), MEMBER_FIELDS)

    def test_author_without_profile_falls_back_to_username(self):
        carol = User.objects.create_user('carol', password='pass12345')
        make_forum(carol)
        self.use_token(self.bob)
        self.assertEqual(self.results()[0]['author'], {'username': 'carol', 'display_name': 'carol', 'initials': 'CA'})

    def test_author_with_blank_display_name_falls_back_like_the_templates(self):
        Profile.objects.filter(user=self.alice).update(display_name='')
        make_forum(self.alice)
        self.use_token(self.bob)
        self.assertEqual(self.results()[0]['author'], {'username': 'alice', 'display_name': 'alice', 'initials': 'AL'})


class ForumDetailApiTest(ForumApiTestCase):
    def setUp(self):
        super().setUp()
        self.forum = make_forum(self.alice, description='Full text')
        self.url = reverse('forum_api:forum_detail', args=[self.forum.pk])

    def test_no_login_gives_401(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertNotIn('Full text', response.content.decode())

    def test_bad_token_gives_401(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_member_sees_post_and_replies(self):
        reply = Reply.objects.create(forum=self.forum, author=self.bob, body='Water less')
        ReplyVote.objects.create(reply=reply, user=self.alice)
        self.use_token(self.alice)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['description'], 'Full text')
        self.assertEqual(response.data['reply_count'], 1)
        self.assertIsNone(response.data['image'])
        [item] = response.data['replies']
        self.assertEqual(item['body'], 'Water less')
        self.assertEqual(item['author']['username'], 'bob')
        self.assertEqual(item['vote_count'], 1)
        self.assertTrue(item['user_voted'])
        self.assertNotIn('@example.com', response.content.decode())

    def test_reply_sorts_match_the_website(self):
        first = Reply.objects.create(forum=self.forum, author=self.bob, body='first')
        second = Reply.objects.create(forum=self.forum, author=self.bob, body='second')
        ReplyVote.objects.create(reply=second, user=self.alice)
        self.use_token(self.alice)

        def bodies(**params):
            return [r['body'] for r in self.client.get(self.url, params).data['replies']]

        self.assertEqual(bodies(), ['second', 'first'])             # best
        self.assertEqual(bodies(sort='oldest'), ['first', 'second'])
        self.assertEqual(bodies(sort='newest'), ['second', 'first'])
        self.assertEqual(bodies(sort='nope'), ['second', 'first'])
        self.assertEqual(first.pk, self.client.get(self.url, {'sort': 'oldest'}).data['replies'][0]['id'])

    def test_missing_post_gives_404(self):
        self.use_token(self.alice)
        response = self.client.get(reverse('forum_api:forum_detail', args=[self.forum.pk + 100]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class ForumTopicsApiTest(ForumApiTestCase):
    def test_visitor_gets_all_topics(self):
        response = self.client.get(TOPICS_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['topics'],
            [{'value': value, 'label': label} for value, label in Forum.Topic.choices],
        )

    def test_stale_token_is_ignored(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(self.client.get(TOPICS_URL).status_code, status.HTTP_200_OK)


class ForumWritesNeedLoginTest(ForumApiTestCase):
    def test_visitor_gets_401_on_every_post_write(self):
        forum = make_forum(self.alice)
        detail = reverse('forum_api:forum_detail', args=[forum.pk])
        calls = [
            ('post', LIST_URL),
            ('put', detail),
            ('delete', detail),
            ('post', reverse('forum_api:forum_vote', args=[forum.pk])),
            ('post', reverse('forum_api:forum_answered', args=[forum.pk])),
        ]
        for method, url in calls:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url, {}, format='json')
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertTrue(Forum.objects.filter(pk=forum.pk).exists())


class ForumCreateApiTest(ForumApiTestCase):
    def payload(self, **extra):
        return {'title': 'Yellow basil', 'description': 'Any tips?', 'topic': 'plant_care', **extra}

    def test_member_creates_post_with_json(self):
        self.use_token(self.alice)
        response = self.client.post(LIST_URL, self.payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        forum = Forum.objects.get()
        self.assertEqual(forum.author, self.alice)
        self.assertEqual(response.data['id'], forum.pk)
        self.assertEqual(set(response.data), DETAIL_FIELDS)
        self.assertEqual(response.data['replies'], [])

    def test_member_creates_post_with_image(self):
        self.use_token(self.alice)
        response = self.client.post(LIST_URL, self.payload(image=image_file()), format='multipart')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Forum.objects.get().image)
        self.assertTrue(response.data['image'].startswith('http://testserver/'))

    def test_missing_fields_give_the_website_messages(self):
        self.use_token(self.alice)
        response = self.client.post(LIST_URL, {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        errors = response.data['errors']
        self.assertEqual(errors['title'], ['Title can’t be empty'])
        self.assertEqual(errors['description'], ['Description can’t be empty'])
        self.assertEqual(errors['topic'], ['Select a topic'])
        self.assertFalse(Forum.objects.exists())

    def test_unknown_topic_is_rejected(self):
        self.use_token(self.alice)
        response = self.client.post(LIST_URL, self.payload(topic='nope'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('topic', response.data['errors'])

    def test_json_list_body_is_rejected(self):
        self.use_token(self.alice)
        response = self.client.post(LIST_URL, [1, 2], format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('__all__', response.data['errors'])

    def test_non_image_upload_is_rejected(self):
        self.use_token(self.alice)
        bad = SimpleUploadedFile('notes.txt', b'hello', content_type='text/plain')
        response = self.client.post(LIST_URL, self.payload(image=bad), format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('image', response.data['errors'])
        self.assertFalse(Forum.objects.exists())

    def test_image_over_the_size_limit_is_rejected(self):
        self.use_token(self.alice)
        with patch('forum.forms.MAX_IMAGE_BYTES', 10):
            response = self.client.post(LIST_URL, self.payload(image=image_file()), format='multipart')
        self.assertEqual(response.data['errors']['image'], ['Image must be 5 MB or smaller.'])


class ForumEditApiTest(ForumApiTestCase):
    def setUp(self):
        super().setUp()
        self.forum = make_forum(self.alice)
        self.url = reverse('forum_api:forum_detail', args=[self.forum.pk])
        self.payload = {'title': 'New title', 'description': 'New text', 'topic': 'other'}

    def test_author_edits_post(self):
        self.use_token(self.alice)
        response = self.client.put(self.url, self.payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.forum.refresh_from_db()
        self.assertEqual((self.forum.title, self.forum.topic), ('New title', 'other'))
        self.assertEqual(response.data['title'], 'New title')

    def test_other_member_gets_403_and_nothing_changes(self):
        self.use_token(self.bob)
        response = self.client.put(self.url, self.payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.forum.refresh_from_db()
        self.assertEqual(self.forum.title, 'A question')

    def test_missing_post_gives_404(self):
        self.use_token(self.alice)
        url = reverse('forum_api:forum_detail', args=[self.forum.pk + 100])
        self.assertEqual(self.client.put(url, self.payload, format='json').status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_needs_all_text_fields(self):
        self.use_token(self.alice)
        response = self.client.put(self.url, {'title': 'Only a title'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('description', response.data['errors'])
        self.assertIn('topic', response.data['errors'])

    def test_remove_image_deletes_the_file(self):
        forum = make_forum(self.alice, image=image_file())
        old_name = forum.image.name
        self.use_token(self.alice)
        url = reverse('forum_api:forum_detail', args=[forum.pk])
        response = self.client.put(url, {**self.payload, 'remove_image': True}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        forum.refresh_from_db()
        self.assertFalse(forum.image)
        self.assertFalse(default_storage.exists(old_name))

    def test_new_upload_replaces_and_deletes_the_old_file(self):
        forum = make_forum(self.alice, image=image_file())
        old_name = forum.image.name
        self.use_token(self.alice)
        url = reverse('forum_api:forum_detail', args=[forum.pk])
        response = self.client.put(url, {**self.payload, 'image': image_file()}, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        forum.refresh_from_db()
        self.assertNotEqual(forum.image.name, old_name)
        self.assertFalse(default_storage.exists(old_name))
        self.assertTrue(default_storage.exists(forum.image.name))


class ForumDeleteApiTest(ForumApiTestCase):
    def test_author_deletes_post_with_image_replies_and_votes(self):
        forum = make_forum(self.alice, image=image_file())
        image_name = forum.image.name
        reply = Reply.objects.create(forum=forum, author=self.bob, body='hi')
        ForumVote.objects.create(forum=forum, user=self.bob)
        ReplyVote.objects.create(reply=reply, user=self.alice)
        self.use_token(self.alice)
        response = self.client.delete(reverse('forum_api:forum_detail', args=[forum.pk]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Forum.objects.exists())
        self.assertFalse(Reply.objects.exists())
        self.assertFalse(ForumVote.objects.exists())
        self.assertFalse(ReplyVote.objects.exists())
        self.assertFalse(default_storage.exists(image_name))

    def test_other_member_gets_403(self):
        forum = make_forum(self.alice)
        self.use_token(self.bob)
        response = self.client.delete(reverse('forum_api:forum_detail', args=[forum.pk]))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Forum.objects.filter(pk=forum.pk).exists())

    def test_missing_post_gives_404(self):
        self.use_token(self.alice)
        response = self.client.delete(reverse('forum_api:forum_detail', args=[999]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class ForumVoteApiTest(ForumApiTestCase):
    def setUp(self):
        super().setUp()
        self.forum = make_forum(self.alice)
        self.url = reverse('forum_api:forum_vote', args=[self.forum.pk])

    def test_vote_toggles_on_and_off(self):
        self.use_token(self.bob)
        on = self.client.post(self.url)
        self.assertEqual((on.status_code, on.data), (status.HTTP_200_OK, {'voted': True, 'count': 1}))
        off = self.client.post(self.url)
        self.assertEqual(off.data, {'voted': False, 'count': 0})
        self.assertFalse(ForumVote.objects.exists())

    def test_votes_from_two_users_count_separately(self):
        for user in (self.alice, self.bob):
            self.use_token(user)
            response = self.client.post(self.url)
        self.assertEqual(response.data['count'], 2)

    def test_missing_post_gives_404(self):
        self.use_token(self.bob)
        response = self.client.post(reverse('forum_api:forum_vote', args=[999]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_vote_is_post_only(self):
        self.use_token(self.bob)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class ForumAnsweredApiTest(ForumApiTestCase):
    def setUp(self):
        super().setUp()
        self.forum = make_forum(self.alice)
        self.url = reverse('forum_api:forum_answered', args=[self.forum.pk])

    def test_author_toggles_answered(self):
        self.use_token(self.alice)
        self.assertEqual(self.client.post(self.url).data, {'is_answered': True})
        self.forum.refresh_from_db()
        self.assertTrue(self.forum.is_answered)
        self.assertEqual(self.client.post(self.url).data, {'is_answered': False})

    def test_other_member_gets_403(self):
        self.use_token(self.bob)
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.forum.refresh_from_db()
        self.assertFalse(self.forum.is_answered)

    def test_missing_post_gives_404(self):
        self.use_token(self.alice)
        response = self.client.post(reverse('forum_api:forum_answered', args=[999]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class ReplyApiTestCase(ForumApiTestCase):
    def setUp(self):
        super().setUp()
        self.forum = make_forum(self.alice)
        self.reply = Reply.objects.create(forum=self.forum, author=self.bob, body='Water less')
        self.create_url = reverse('forum_api:reply_create', args=[self.forum.pk])
        self.detail_url = reverse('forum_api:reply_detail', args=[self.reply.pk])
        self.vote_url = reverse('forum_api:reply_vote', args=[self.reply.pk])


class ReplyWritesNeedLoginTest(ReplyApiTestCase):
    def test_visitor_gets_401_on_every_reply_write(self):
        calls = [
            ('post', self.create_url),
            ('put', self.detail_url),
            ('delete', self.detail_url),
            ('post', self.vote_url),
        ]
        for method, url in calls:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url, {}, format='json')
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Reply.objects.count(), 1)


class ReplyCreateApiTest(ReplyApiTestCase):
    def test_member_creates_reply(self):
        self.use_token(self.alice)
        response = self.client.post(self.create_url, {'body': 'Try shade'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(set(response.data), REPLY_FIELDS)
        reply = Reply.objects.get(pk=response.data['id'])
        self.assertEqual((reply.author, reply.forum), (self.alice, self.forum))
        self.assertEqual(response.data['author']['username'], 'alice')
        self.assertNotIn('@example.com', str(response.data))

    def test_empty_body_gives_the_website_message(self):
        self.use_token(self.alice)
        response = self.client.post(self.create_url, {'body': '  '}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['errors']['body'], ['Answer can’t be empty'])

    def test_missing_post_gives_404(self):
        self.use_token(self.alice)
        url = reverse('forum_api:reply_create', args=[999])
        self.assertEqual(self.client.post(url, {'body': 'x'}, format='json').status_code, status.HTTP_404_NOT_FOUND)

    def test_json_list_body_is_rejected(self):
        self.use_token(self.alice)
        response = self.client.post(self.create_url, ['x'], format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ReplyEditDeleteApiTest(ReplyApiTestCase):
    def test_author_edits_reply(self):
        self.use_token(self.bob)
        response = self.client.put(self.detail_url, {'body': 'Water much less'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['body'], 'Water much less')
        self.reply.refresh_from_db()
        self.assertEqual(self.reply.body, 'Water much less')

    def test_edit_with_empty_body_gives_400(self):
        self.use_token(self.bob)
        response = self.client.put(self.detail_url, {'body': ''}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_other_member_cannot_edit_or_delete(self):
        self.use_token(self.alice)
        edit = self.client.put(self.detail_url, {'body': 'hijack'}, format='json')
        delete = self.client.delete(self.detail_url)
        self.assertEqual((edit.status_code, delete.status_code), (status.HTTP_403_FORBIDDEN, status.HTTP_403_FORBIDDEN))
        self.reply.refresh_from_db()
        self.assertEqual(self.reply.body, 'Water less')

    def test_author_deletes_reply_and_its_votes(self):
        ReplyVote.objects.create(reply=self.reply, user=self.alice)
        self.use_token(self.bob)
        response = self.client.delete(self.detail_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Reply.objects.exists())
        self.assertFalse(ReplyVote.objects.exists())
        self.assertTrue(Forum.objects.filter(pk=self.forum.pk).exists())

    def test_missing_reply_gives_404(self):
        self.use_token(self.bob)
        url = reverse('forum_api:reply_detail', args=[999])
        self.assertEqual(self.client.put(url, {'body': 'x'}, format='json').status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_404_NOT_FOUND)

    def test_reply_detail_has_no_get(self):
        self.use_token(self.bob)
        self.assertEqual(self.client.get(self.detail_url).status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class ReplyVoteApiTest(ReplyApiTestCase):
    def test_vote_toggles_on_and_off(self):
        self.use_token(self.alice)
        self.assertEqual(self.client.post(self.vote_url).data, {'voted': True, 'count': 1})
        self.assertEqual(self.client.post(self.vote_url).data, {'voted': False, 'count': 0})

    def test_vote_shows_up_in_post_detail(self):
        self.use_token(self.alice)
        self.client.post(self.vote_url)
        detail = self.client.get(reverse('forum_api:forum_detail', args=[self.forum.pk]))
        [item] = detail.data['replies']
        self.assertEqual((item['vote_count'], item['user_voted']), (1, True))

    def test_missing_reply_gives_404(self):
        self.use_token(self.alice)
        response = self.client.post(reverse('forum_api:reply_vote', args=[999]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)