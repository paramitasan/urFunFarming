import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Profile
from gardens.models import Garden


class LandingPageTest(TestCase):
    def setUp(self):
        self.client = Client()

    def test_landing_page_url_exists(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)

    def test_landing_page_uses_main_template(self):
        response = self.client.get(reverse('main:show_main'))
        self.assertTemplateUsed(response, 'landing.html')

    def test_landing_sky_follows_jakarta_time(self):
        jakarta = ZoneInfo('Asia/Jakarta')
        for hour, period in [(8, 'morning'), (13, 'afternoon'), (17, 'evening'), (22, 'night')]:
            fake_now = datetime.datetime(2026, 10, 23, hour, 0, tzinfo=jakarta)
            with self.subTest(hour=hour), patch('main.views.timezone.localtime', return_value=fake_now):
                response = self.client.get(reverse('main:show_main'))
                self.assertContains(response, f'class="hero" data-period="{period}"')
                if period == 'night':
                    self.assertContains(response, 'class="moon"')
                else:
                    self.assertNotContains(response, 'class="moon"')

    def test_landing_uses_only_public_garden_cards(self):
        owner = User.objects.create_user('landing_grower', password='test-password')
        Profile.objects.create(user=owner, display_name='Landing Grower', is_grower=True)
        Garden.objects.create(
            owner=owner,
            name='Public balcony',
            location='Tebet',
            growing_method='Container pots',
            public_summary='Herbs grown in morning sun.',
            private_notes='Do not expose these notes.',
            is_public=True,
        )
        Garden.objects.create(
            owner=owner,
            name='Private rooftop',
            location='Depok',
            growing_method='Raised beds',
            is_public=False,
        )

        response = self.client.get(reverse('main:show_main'))

        self.assertContains(response, 'Public balcony')
        self.assertNotContains(response, 'css/gardens.css')
        self.assertContains(response, reverse('gardens:public_detail', args=[1]))
        self.assertContains(response, 'Landing Grower')
        self.assertNotContains(response, 'Private rooftop')
        self.assertNotContains(response, 'Do not expose these notes.')
        self.assertEqual(len(response.context['gardens']), 1)

class HomePageTest(TestCase):
    def make_user(self, username, is_grower=False, is_buyer=False):
        user = User.objects.create_user(username, password='tomato-Balcony-42')
        Profile.objects.create(user=user, display_name='Idris', is_grower=is_grower, is_buyer=is_buyer, area='Tebet', city='Jakarta')
        return user

    def setUp(self):
        self.grower = self.make_user('grower', is_grower=True)
        self.buyer = self.make_user('buyer', is_buyer=True)
        self.both = self.make_user('both', is_grower=True, is_buyer=True)

    def home_as(self, user):
        self.client.force_login(user)
        return self.client.get(reverse('main:home'))

    def test_home_requires_login(self):
        response = self.client.get(reverse('main:home'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('/login'))

    def test_landing_redirects_members_to_home(self):
        self.client.force_login(self.buyer)
        self.assertRedirects(self.client.get(reverse('main:show_main')), reverse('main:home'))

    def test_login_redirect_setting(self):
        self.assertEqual(settings.LOGIN_REDIRECT_URL, '/home/')

    def test_greeting_follows_jakarta_time(self):
        jakarta = ZoneInfo('Asia/Jakarta')
        cases = [(6, 'morning'), (10, 'morning'), (11, 'afternoon'), (14, 'afternoon'),
                 (15, 'evening'), (18, 'evening'), (19, 'night'), (23, 'night')]
        self.client.force_login(self.grower)
        for hour, greeting in cases:
            fake_now = datetime.datetime(2026, 10, 23, hour, 30, tzinfo=jakarta)
            with self.subTest(hour=hour), patch('main.views.timezone.localtime', return_value=fake_now):
                response = self.client.get(reverse('main:home'))
                self.assertContains(response, f'Good {greeting},')
                self.assertContains(response, 'Idris.')
                self.assertContains(response, 'Friday, 23 October')
                self.assertContains(response, f'data-period="{greeting}"')
                if greeting == 'night':
                    self.assertContains(response, 'class="moon"')
                else:
                    self.assertNotContains(response, 'class="moon"')

    def test_one_sun_picked_by_period(self):
        jakarta = ZoneInfo('Asia/Jakarta')
        self.client.force_login(self.grower)
        for hour, sun in [(8, 'img/sun.svg'), (13, 'img/sun.svg'), (17, 'img/sun-evening.svg')]:
            fake_now = datetime.datetime(2026, 10, 23, hour, 0, tzinfo=jakarta)
            with self.subTest(hour=hour), patch('main.views.timezone.localtime', return_value=fake_now):
                response = self.client.get(reverse('main:home'))
                self.assertContains(response, 'class="sun"', count=1)
                self.assertContains(response, sun)

        self.client.logout()
        midday = datetime.datetime(2026, 10, 23, 13, 0, tzinfo=jakarta)
        with patch('main.views.timezone.localtime', return_value=midday):
            landing = self.client.get(reverse('main:show_main'))
        self.assertContains(landing, 'class="sun"', count=1)
        self.assertNotContains(landing, 'sun-evening.svg')

    def test_hero_shows_last_login_roles_and_area(self):
        self.client.force_login(self.both)
        self.client.cookies['last_login'] = '2026-10-23 08:12:45.123456'
        response = self.client.get(reverse('main:home'))
        self.assertContains(response, 'Last login 23 Oct, 08:12')
        self.assertContains(response, 'Grower and buyer · Tebet, Jakarta')
        self.assertContains(response, reverse('accounts:profile'))

    def test_grower_tiles_only_for_growers(self):
        grower_page = self.home_as(self.grower)
        self.assertContains(grower_page, 'Your growing tools')
        self.assertContains(grower_page, 'Around the neighborhood')
        self.assertContains(grower_page, 'class="launch-tile"', count=6)
        self.assertNotContains(grower_page, 'MODULE')

        buyer_page = self.home_as(self.buyer)
        self.assertNotContains(buyer_page, 'Your growing tools')
        self.assertContains(buyer_page, 'Around the neighborhood')
        self.assertContains(buyer_page, 'class="launch-tile"', count=3)

        both_page = self.home_as(self.both)
        self.assertContains(both_page, 'Your growing tools')
        self.assertContains(both_page, 'Around the neighborhood')
        self.assertContains(both_page, 'class="launch-tile"', count=6)
        self.assertNotContains(both_page, 'Where to?')

    def test_subnav_only_for_growers_on_home(self):
        self.assertContains(self.home_as(self.grower), 'class="subnav"')
        self.assertContains(self.home_as(self.both), 'class="subnav"')
        self.assertNotContains(self.home_as(self.buyer), 'class="subnav"')

        self.client.force_login(self.grower)
        self.assertNotContains(self.client.get(reverse('accounts:profile')), 'class="subnav"')

    def test_home_link_only_when_logged_in(self):
        visitor_page = self.client.get(reverse('main:show_main'))
        self.assertNotContains(visitor_page, 'data-label="Home"')
        self.assertContains(visitor_page, 'class="logo" href="/"')

        member_page = self.home_as(self.buyer)
        self.assertContains(member_page, 'data-label="Home" aria-current="page"')
        self.assertContains(member_page, 'class="logo" href="/home/"')

    def test_explore_gardens_replaces_gardens(self):
        for response in (self.client.get(reverse('main:show_main')), self.home_as(self.grower)):
            self.assertContains(response, 'data-label="Explore gardens"')
            self.assertNotContains(response, 'data-label="Gardens"')

        self.client.logout()
        visitor_page = self.client.get(reverse('main:show_main'))
        self.assertContains(visitor_page, f'href="{reverse("gardens:explore")}" data-label="Explore gardens"')
        self.assertContains(visitor_page, f'href="{reverse("accounts:register")}"')
        grower_page = self.home_as(self.grower)
        self.assertContains(grower_page, f'href="{reverse("gardens:mine")}" data-tone="gardens"')
        self.assertContains(grower_page, f'href="{reverse("gardens:explore")}" data-tone="explore"')

    def test_role_band_and_chips(self):
        grower_page = self.home_as(self.grower)
        self.assertContains(grower_page, 'Add buying any time.')
        self.assertContains(grower_page, '+ Add buyer')


        buyer_page = self.home_as(self.buyer)
        self.assertContains(buyer_page, 'Add growing any time.')
        self.assertContains(buyer_page, '+ Add grower')

        both_page = self.home_as(self.both)
        self.assertNotContains(both_page, 'class="role-band"')
        self.assertNotContains(both_page, '+ Add')

    def test_home_loads_the_shared_hero_animation(self):
        response = self.home_as(self.grower)
        self.assertContains(response, 'js/hero-motion.js')
        self.assertContains(response, 'js/home-motion.js')
        self.client.logout()
        self.assertContains(self.client.get(reverse('main:show_main')), 'js/hero-motion.js')

    def test_market_tile_links_to_marketplace_with_live_count(self):
        from marketplace.models import HarvestListing
        from marketplace.dates import jakarta_today

        response = self.home_as(self.buyer)
        self.assertContains(response, f'href="{reverse("marketplace:index")}" data-tone="market"')
        self.assertContains(response, 'Browse harvests near you and arrange a pickup.')

        HarvestListing.objects.create(
            owner=self.grower, title='Fresh basil', description='Basil from the balcony.', category='herbs',
            quantity=6, unit='bunch', price=12000, price_quantity=2, area='Tebet', city='Jakarta',
            available_from=jakarta_today(), available_until=jakarta_today() + datetime.timedelta(days=3),
        )
        self.assertContains(self.home_as(self.buyer), '1 harvest near you right now.')

    def test_user_without_profile_gets_one(self):
        admin = User.objects.create_user('admin_k', password='tomato-Balcony-42')
        response = self.home_as(admin)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Profile.objects.filter(user=admin).exists())


class LandingListingsEmptyTest(TestCase):
    """The market row says so when there is nothing to show, instead of an empty row."""

    EMPTY = 'No listings yet. Growers post here when they harvest.'
    SCROLL_HINT = 'Hover the row and scroll to walk past the stalls.'

    def add_listing(self, **extra):
        from marketplace.dates import jakarta_today
        from marketplace.models import HarvestListing

        grower = User.objects.create_user('ranu', password='tomato-Balcony-42')
        Profile.objects.create(user=grower, display_name='Ranu', is_grower=True)
        return HarvestListing.objects.create(**{
            'owner': grower, 'title': 'Fresh basil', 'description': 'Basil from the balcony.', 'category': 'herbs',
            'quantity': 6, 'unit': 'bunch', 'price': 12000, 'area': 'Tebet', 'available_from': jakarta_today(), **extra,
        })

    def test_no_listings_shows_the_message_and_hides_the_scroll_hint(self):
        response = self.client.get(reverse('main:show_main'))
        self.assertContains(response, 'Fresh from nearby rooftops')
        self.assertContains(response, self.EMPTY)
        self.assertNotContains(response, self.SCROLL_HINT)
        # The title, the link and the chips stay
        self.assertContains(response, 'See all listings')
        self.assertContains(response, 'id="chips"')

    def test_one_listing_shows_it_and_not_the_message(self):
        self.add_listing()
        response = self.client.get(reverse('main:show_main'))
        self.assertContains(response, 'Fresh basil')
        self.assertContains(response, self.SCROLL_HINT)
        self.assertNotContains(response, 'No listings yet.')

    def test_chip_with_no_listings_shows_the_message(self):
        self.add_listing(category='herbs')
        response = self.client.get(reverse('main:filter_listings'), {'category': 'fruits'})
        self.assertContains(response, self.EMPTY)
        self.assertNotContains(response, 'Fresh basil')
        response = self.client.get(reverse('main:filter_listings'), {'category': 'herbs'})
        self.assertContains(response, 'Fresh basil')
        self.assertNotContains(response, 'No listings yet.')
