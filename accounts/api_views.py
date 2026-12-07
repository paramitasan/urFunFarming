from django.contrib.auth.signals import user_logged_in
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.decorators import (
    api_view, authentication_classes, permission_classes, throttle_classes, throttle_scope,
)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from accounts.forms import DeleteAccountForm, LoginForm, PasswordForm, ProfileForm, RegisterForm
from accounts.locations import village_choices
from accounts.models import Profile
from accounts.serializers import UserSerializer
from accounts.views import delete_user_and_files, form_errors

NOT_AN_OBJECT = {'errors': {'__all__': ['Send the fields as a JSON object or form data.']}}


# Register and login take no credentials, so a stale token or a browser session
# never blocks them, and session CSRF checks do not apply.
# Both are limited to 10 tries a minute per client (the 'auth' rate), so passwords can't be guessed endlessly.
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])
@throttle_scope('auth')
def register_api(request):
    # A JSON list or string has no fields for the form to read
    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)

    # Same rules and messages as the website's sign-up form
    form = RegisterForm(data=request.data)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    user = form.save()
    return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])
@throttle_scope('auth')
def login_api(request):
    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)

    # LoginForm checks the password and rejects inactive accounts
    form = LoginForm(request, data=request.data)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)

    user = form.get_user()
    # Updates user.last_login, as a website login does
    user_logged_in.send(sender=user.__class__, request=request, user=user)
    token, _ = Token.objects.get_or_create(user=user)
    return Response({'token': token.key, **UserSerializer(user).data})


# Logout and me accept only a token, so a missing or bad one gives 401
@api_view(['POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def logout_api(request):
    request.auth.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def me_api(request):
    return Response(UserSerializer(request.user).data)


# The app's versions of the profile page: token only, always request.user, never a user id from the request.
# They reuse the website's forms, so the rules and error messages are the same.

LOCATION_RESULTS = 20


def profile_data(user, profile):
    return {
        'username': user.username,
        'display_name': profile.display_name,
        'bio': profile.bio,
        'phone': profile.phone,
        'contact_email': profile.contact_email,
        'is_grower': profile.is_grower,
        'is_buyer': profile.is_buyer,
        'location': profile.adm4_code,
        'area': profile.area,
        'city': profile.city,
    }


@api_view(['GET', 'POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def profile_api(request):
    # Created the same way the profile page does, for users made before profiles existed
    profile, _ = Profile.objects.get_or_create(user=request.user, defaults={'display_name': request.user.username})
    if request.method == 'GET':
        return Response(profile_data(request.user, profile))

    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)
    data = request.data.copy()
    # The website's form clears the area when none is picked; the app may leave the field out, so keep it then
    if 'location' not in data:
        data['location'] = profile.adm4_code
    form = ProfileForm(data, instance=profile)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)
    profile = form.save()
    return Response(profile_data(request.user, profile))


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def locations_api(request):
    # The area picker: villages whose "Village, District, City" label contains the search text
    query = request.query_params.get('q', '').strip().lower()
    if not query:
        return Response([])
    results = []
    for group, villages in village_choices()[1:]:
        for code, name in villages:
            label = f'{name}, {group}'
            if query in label.lower():
                results.append({'code': code, 'label': label})
                if len(results) == LOCATION_RESULTS:
                    return Response(results)
    return Response(results)


@api_view(['POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([ScopedRateThrottle])
@throttle_scope('auth')
def password_api(request):
    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)
    form = PasswordForm(request.user, request.data)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)
    # The token is not tied to the password, so it stays valid, as the website keeps its session
    form.save()
    return Response({'message': 'Password updated.'})


@api_view(['POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
@throttle_classes([ScopedRateThrottle])
@throttle_scope('auth')
def delete_api(request):
    if not isinstance(request.data, dict):
        return Response(NOT_AN_OBJECT, status=status.HTTP_400_BAD_REQUEST)
    # Same checks as the website: the current password, and the last superuser can't leave
    form = DeleteAccountForm(request.user, request.data)
    if not form.is_valid():
        return Response({'errors': form_errors(form)}, status=status.HTTP_400_BAD_REQUEST)
    # Removes the user, their token and everything they own, then their uploaded files once committed
    delete_user_and_files(request.user)
    return Response(status=status.HTTP_204_NO_CONTENT)
