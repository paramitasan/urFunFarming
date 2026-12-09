# API login for the Flutter app

The Flutter app logs in with a **token**. The website keeps its normal session login, and nothing about it changes.

## Base URL

| Where the app runs | Base URL |
| --- | --- |
| Android emulator, Django on your laptop | `http://10.0.2.2:8000` |
| iOS simulator or desktop | `http://127.0.0.1:8000` |
| Deployed (PWS) | `https://paramita-santoso-urfunfarming.pws.cs.ui.ac.id` |

Start Django with `python manage.py runserver`. Run `python manage.py migrate` once first, because it creates the token table.

## Endpoints

| Method and path | Login needed | Body | Success |
| --- | --- | --- | --- |
| `POST /api/auth/register/` | no | `display_name`, `username`, `password1`, `password2`, `is_grower`, `is_buyer` | `201`, the user fields |
| `POST /api/auth/login/` | no | `username`, `password` | `200`, `token` and the user fields |
| `POST /api/auth/logout/` | token | none | `204`, and the token stops working |
| `GET /api/auth/me/` | token | none | `200`, the user fields |
| `GET /api/forum/` | no | `?q= &topic= &show= &sort= &page=` | `200`, a page of posts |
| `GET /api/forum/<id>/` | yes | `?sort=best\|oldest\|newest` | `200`, the post with its replies |
| `GET /api/journal/` | grower | `?q= &plant= &stage= &health= &sort= &page=`. `stage` and `health` can be repeated, like `?stage=seedling&stage=flowering` | `200`, a page of my plants, each with its latest entry, plus `counts` (see below) |
| `GET /api/journal/my-plants/` | grower | none | `200`, all my plants, for the plant picker |
| `GET /api/journal/plants/<id>/` | no | none | `200`, the plant and its entries (an empty list if the journal is private and not yours), `403` if the garden is private |
| `POST /api/journal/plants/<id>/visibility/` | owner | `is_public` (`true` or `false`) | `200`, `is_public` and a `message` |
| `DELETE /api/journal/plants/<id>/entries/` | owner | none | `200`, a `message` and a `detail`. All the plant's entries and their photos are deleted, the plant and its journal setting stay |
| `POST /api/journal/entries/` | grower | the entry fields | `201`, the entry |
| `GET /api/journal/entries/<id>/` | no | none | `200`, the entry, `403` if the journal is private and not yours |
| `PUT /api/journal/entries/<id>/` | owner | the entry fields without `planting`, plus `remove_photos` | `200`, the entry |
| `DELETE /api/journal/entries/<id>/` | owner | none | `204`, no body. Its photos are deleted too |
| `GET /api/care/tasks/` | grower | `?status= &sort= &page=` | `200`, a page of my tasks with the status totals |
| `POST /api/care/tasks/` | grower | the task fields | `201`, the task |
| `GET /api/care/tasks/<id>/` | grower, owner | none | `200`, the task |
| `PUT /api/care/tasks/<id>/` | grower, owner | the task fields | `200`, the task |
| `DELETE /api/care/tasks/<id>/` | grower, owner | none | `204`, no body |
| `POST /api/care/tasks/<id>/status/` | grower, owner | `status` | `200`, the task |
| `GET /api/care/my-plantings/` | grower | none | `200`, all my plantings, for the planting picker |
| `GET /api/care/settings/` | grower | none | `200`, my three weather limits |
| `PUT /api/care/settings/` | grower | `max_rain_mm`, `max_temp_c`, `max_wind_kmh` | `200`, the limits |
| `GET /api/care/weather/` | grower | none | `200`, today's hours, the next days and the best times |

The **user fields** are `username`, `display_name`, `is_grower`, `is_buyer` and `last_login`. `last_login` is an ISO date, or `null` if the account has never logged in.

Register follows the same rules as the website's sign-up form, so at least one of `is_grower` and `is_buyer` must be true. Registering does not log you in. Call login next.

**Journal entries** use the same rules and messages as the website's entry form. The entry fields are `planting` (an id from `my-plants`), `date` (`YYYY-MM-DD`, not in the future, and with `time` it can't be before the plant's latest entry, or move past its neighbours when edited), `time` (`HH:MM`), `height_cm` (a number), `stage` (`seedling`, `vegetative`, `flowering`, `fruiting` or `harvested`), `health` (`healthy`, `attention` or `pest`), `observation` and `photo_urls`, a list of photo links. `PUT` needs every field again, and `remove_photos` is a list of photo ids to delete. Each entry comes back with `stage_label` and `health_label` (the names to show, like "Needs attention") and `photos`, a list of `{"id", "src"}` where `src` is a full address.

**Photo uploads.** To send photo files from the phone, use `multipart/form-data` instead of JSON, with one `photos` part per file (JPG, PNG or WEBP, up to 5 MB each). In multipart, send `photo_urls` and `remove_photos` the same way, one field per item with the same name repeated. An entry can have at most 5 photos in total, counting uploads, links and the photos it already has. JSON still works the same, for links only. Errors about photos, files included, are all under `photo_urls`.

**The journal list** keeps plants whose latest entry has any of the ticked stages and any of the ticked health values. A value that isn't one of the choices is ignored. `counts` is `{"stage": {"seedling": 2, "vegetative": 0, ...}, "health": {"healthy": 4, ...}}`, the number of my plants per stage and health with every choice listed, 0 included. It uses `q` and `plant` but not `stage` and `health`, so the numbers stay the same when you tick a box.

**Care tasks** use the same rules and messages as the website's task form. The task fields are `planting` (an id from `my-plantings/`), `activity` (`water`, `fertilize`, `prune`, `check_ph`, `harvest` or `other`), `title`, `target_date` (`YYYY-MM-DD`), `target_time` (`HH:MM`, or left out for a task without a time), `notes` and `status` (`todo`, `in_progress` or `completed`). A blank or missing title becomes the activity and the plant, like "Water Cherry tomato". `status` can be left out as well: a new task starts as "To do" and a `PUT` keeps the status the task already has. `PUT` needs every other field again. Each task comes back with `activity_label`, `status_label` and `planting_label`, the last one being the text the website's planting dropdown shows. `target_time` is `null` when no time is set. `notes` is `""` when it is empty, never `null`. Someone else's task is a `404`, as on the website, so the API never tells you whether it exists.

**The task list** takes `status` (`todo`, `in_progress`, `completed` or `all`, default `todo`) and `sort` (`soonest`, `latest`, `plant` or `newest`, default `soonest`). An unknown value falls back to the default. Its `totals` count all of my tasks per status, not only the ones left after filtering, so the app can label its tabs.

**The limits and the weather.** `GET /api/care/settings/` writes the row with the default limits the first time a grower reads it, the same way opening a Plant care page does. The three limits come back as numbers, so the app can compare them with its own readings, and `defaults` carries the three numbers that "Reset to defaults" puts back, read off the model so the app and the website's reset button cannot drift apart. `GET /api/care/weather/` carries `location_name`, the village from the grower's profile, and `fetched_at`, when BMKG was last read, the two the website's card names above the hours. It answers `200` even when BMKG is silent: then `available` is `false`, `error` holds the reason, `fetched_at` is `null` and `today.slots`, `later` and `best_times` are empty. Every forecast hour carries `good`, true when that hour is within all three limits, and a `kind` of `sun`, `moon`, `cloud` or `rain`, the four icons the website uses.

**Errors.** A form error comes back as `400` with the message under its field name. An error that isn't about one field, such as a wrong password or no role picked, is under `__all__`:

```json
{"errors": {"password2": ["The two password fields didn't match."]}}
{"errors": {"__all__": ["That username and password don't match. Check them and try again."]}}
```

A missing token, a wrong one, or one deleted by logging out gives `401` (`{"detail": "..."}`). When the app gets a 401, it should forget the token and show the login screen. A valid login without the right to do something gives `403`.

## The header

Every request after login sends the token in this header, with the word `Token`, one space, then the key:

```
Authorization: Token 9944b09199c62bcf9418ad846dd0e4bbdfc6ee4b
```

`Bearer` does not work. The same token stays valid until the user logs out, and logging in again before that returns the same token.

## From Flutter

This example uses the `http` package. Save the token with `shared_preferences` or `flutter_secure_storage`, so the user stays logged in after closing the app.

```dart
import 'dart:convert';
import 'package:http/http.dart' as http;

const baseUrl = 'http://10.0.2.2:8000';

Future<String> login(String username, String password) async {
  final response = await http.post(
    Uri.parse('$baseUrl/api/auth/login/'),
    headers: {'Content-Type': 'application/json'},
    body: jsonEncode({'username': username, 'password': password}),
  );
  final data = jsonDecode(response.body);
  if (response.statusCode != 200) {
    throw Exception(data['errors']['__all__']?.first ?? 'Login failed');
  }
  return data['token'];   // save this
}

Future<Map<String, dynamic>> getForumPost(String token, int id) async {
  final response = await http.get(
    Uri.parse('$baseUrl/api/forum/$id/'),
    headers: {'Authorization': 'Token $token'},
  );
  if (response.statusCode == 401) {
    // token is gone: clear it and go back to the login screen
  }
  return jsonDecode(response.body);
}

Future<void> logout(String token) async {
  await http.post(
    Uri.parse('$baseUrl/api/auth/logout/'),
    headers: {'Authorization': 'Token $token'},
  );
}
```

## Protecting your own endpoint

Follow the same layout as the course's DRF tutorial. In your app, put views in `api_views.py`, routes in `api_urls.py` and serializers in `serializers.py`, then add your routes to `uff/urls.py` under `api/<your app>/`. The forum API (`forum/api_views.py`, `forum/tests_api.py`) is a complete example to copy from.

You don't need `@authentication_classes`. The project defaults accept a token, and a website session as a fallback. Pick who may call the view with `@permission_classes`:

| Who may call it | Permission |
| --- | --- |
| Everyone, even without logging in | `AllowAny` |
| Logged-in users | `IsAuthenticated` |
| Logged-in growers (`profile.is_grower`) | `IsGrower` |
| Anyone can read, only the owner can change | `IsOwnerOrReadOnly` and `check_object_permissions` |

`IsGrower`, `IsOwnerOrReadOnly` and `check_object_permissions` come from `accounts/permissions.py`. `AllowAny` and `IsAuthenticated` come from `rest_framework.permissions`.

This example shows what a gardens API could look like. `GardenSerializer` doesn't exist yet; you would write it in `gardens/serializers.py`.

```python
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import IsGrower, IsOwnerOrReadOnly, check_object_permissions
from gardens.models import Garden
from gardens.serializers import GardenSerializer


@api_view(['GET', 'POST'])
@permission_classes([IsGrower])
def garden_list_api(request):
    if request.method == 'POST':
        serializer = GardenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(owner=request.user)   # the owner comes from the token, never from the body
        return Response(serializer.data, status=201)
    gardens = Garden.objects.filter(owner=request.user)
    return Response(GardenSerializer(gardens, many=True).data)


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticated, IsOwnerOrReadOnly])
def garden_detail_api(request, pk):
    garden = get_object_or_404(Garden, pk=pk)
    check_object_permissions(request, garden)   # 403 for PUT/DELETE by someone else
    ...
```

Three things to watch:

1. **Call `check_object_permissions(request, obj)` in a function view.** `IsOwnerOrReadOnly` checks one object, and DRF only runs that check automatically in class-based views. If you leave the call out, anyone logged in can edit anything.
2. **`IsOwnerOrReadOnly` finds the owner by itself** from a field called `owner`, `author` or `user`. If your model is owned through another object, such as a journal entry through its garden, make a subclass:

   ```python
   class IsGardenOwnerOrReadOnly(IsOwnerOrReadOnly):
       def get_owner_id(self, obj):
           return obj.garden.owner_id
   ```

3. **Match the website's rules.** If a page uses `@login_required`, the API view needs `IsAuthenticated`. If a page shows less to visitors, give visitors a smaller serializer, like `ForumVisitorSerializer` in the forum example. Never put emails, passwords or tokens in a serializer.

For tests, use `APITestCase`. Log in with `self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')`, and check for 401 without a token and 403 for the wrong user (see `forum/tests_api.py` and `accounts/tests_permissions.py`).
