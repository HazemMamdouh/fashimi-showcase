# API

The interactive reference is at `/docs`, and the OpenAPI document is at `/openapi.json`. Route names follow the contract of the mobile app.

Sign in with `POST /token` (OAuth2 password form) and send `Authorization: Bearer <token>`. Admin routes use a separate token from `POST /admin/token`.

## Example

```bash
API=http://localhost:8000
TOKEN=$(curl -s $API/token -d "username=you@example.com" --data-urlencode "password=$PASSWORD" | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
AUTH="Authorization: Bearer $TOKEN"

# One photo in, several described garments out. Their pictures follow in the background.
curl -s $API/closet/scan_item -H "$AUTH" -F file=@outfit.jpg

# Three outfits for one request, best first, with the score of every signal.
curl -s $API/persona/recommendations/options -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"occasion": "Work / Office", "temperature_c": 17}'

# Wear one in a pose. The answer is immediate; poll the look, then fetch the picture.
curl -s $API/avatar/try_on -H "$AUTH" -H 'Content-Type: application/json' -d '{"item_ids": [1, 2, 3], "pose": "walking"}'
curl -s $API/avatar/check_try_on_status/2 -H "$AUTH"
curl -s $API/avatar/get_try_on_avatar/2 -H "$AUTH" -o look.png
```

## Errors

Errors are `{"detail": "..."}` with a message that can be shown to the user.

| Status | Meaning |
|---|---|
| 401, 403 | Not signed in, or not allowed |
| 404 | Not found, or it belongs to someone else |
| 409 | Not possible in the current state, such as a try-on before the avatar exists |
| 422 | The input is not valid, such as an outfit without a bottom |
| 429 | The monthly quota is spent, or too many sign-in attempts |
| 502 | The language model did not answer. No quota is charged |
| 503 | No model is connected for this: the message names the missing setting |

## Users

| Method | Path | |
|---|---|---|
| POST | `/create-user` | Create User |
| GET | `/auth/verify` | Verify Email |
| POST | `/auth/resend-verification` | Resend Verification |
| POST | `/token` | Sign In |
| POST | `/user/change-password` | Change Password |
| POST | `/user/forgot-password` | Forgot Password |
| GET | `/user/reset-password` | Reset Password Form |
| POST | `/user/reset-password` | Reset Password |
| POST | `/user/change-username` | Change Username |
| POST | `/user/change-email/request` | Request Email Change |
| GET | `/auth/confirm-email-change` | Confirm Email Change |
| GET | `/deletion-reasons` | Deletion Reasons |
| POST | `/user/delete-account/request` | Request Deletion |
| GET | `/auth/recover-account` | Recover Form |
| POST | `/auth/recover-account` | Recover Account |
| GET | `/user/user_details` | User Details |
| GET | `/user/personal-info` | Get Personal Info |
| POST | `/user/personal-info` | Set Personal Info |
| GET | `/user/size-options` | Size Options |
| GET | `/user/measurements` | Measurements |
| POST | `/user/upload-image` | Upload Image |
| GET | `/user/image` | Get User Image |

## Closet

| Method | Path | |
|---|---|---|
| POST | `/closet/scan_item` | Scan Item |
| POST | `/closet/fetch_closet` | Fetch Closet |
| POST | `/closet/fetch_archive_closet` | Fetch Archive |
| GET | `/closet/get_user_categories` | Categories |
| PATCH | `/closet/modify_item/{item_id}` | Modify Item |
| GET | `/closet/get_item_image/{item_id}` | Item Image |
| POST | `/closet/{item_id}/archive` | Archive Item |
| POST | `/closet/{item_id}/restore` | Restore Item |
| GET | `/closet/{item_id}/similar` | Similar Items |
| POST | `/closet/event_schedule` | Schedule Event |
| GET | `/closet/events` | Upcoming Events |

## Avatar

| Method | Path | |
|---|---|---|
| POST | `/avatar/generate` | Generate Avatar |
| POST | `/avatar/try_on` | Try On |
| GET | `/avatar/poses` | List Poses |
| POST | `/avatar/ai_generate_outfit` | Generate Outfit |
| GET | `/avatar/current` | Current Look |
| GET | `/avatar/check_try_on_status/{try_on_id}` | Look Status |
| GET | `/avatar/get_try_on_avatar/{try_on_id}` | Look Image |
| POST | `/avatar/try_ons/search` | Search Looks |
| POST | `/avatar/archive_try_ons/search` | Search Archive |
| POST | `/avatar/try_ons/{try_on_id}/activate` | Activate |
| POST | `/avatar/try_ons/{try_on_id}/toggle_favorite` | Toggle Favorite |
| PATCH | `/avatar/try_ons/{try_on_id}` | Modify Look |
| POST | `/avatar/try_ons/{try_on_id}/archive` | Archive Look |
| GET | `/avatar/jobs` | Recent Jobs |

## Persona

| Method | Path | |
|---|---|---|
| POST | `/persona/chat/session/start` | Start Session |
| GET | `/persona/chat/session/list` | List Sessions |
| GET | `/persona/chat/history` | History |
| POST | `/persona/chat` | Chat |
| POST | `/persona/recommendations/options` | Outfit Options |
| POST | `/persona/recommendations/event_trigger` | Recommend For Event |
| GET | `/persona/recommendations/fetch` | Latest Recommendations |
| GET | `/persona/recommendations/{recommendation_id}` | Get Recommendation |
| GET | `/persona/get_persona` | Get Persona |
| GET | `/persona/trends/fetch` | Trends |

## Admin

| Method | Path | |
|---|---|---|
| POST | `/admin/token` | Sign In |
| GET | `/admin/users` | List Users |
| POST | `/admin/users/{user_id}/limits` | Update Limits |
| GET | `/admin/roles` | Roles |
| PUT | `/admin/roles/{name}/permissions` | Set Permissions |
| GET | `/admin/analytics` | Analytics |

## System

| Method | Path | |
|---|---|---|
| GET | `/health-check` | Health |
| GET | `/dev/mailbox` | Mailbox |
