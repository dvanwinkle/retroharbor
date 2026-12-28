# API

This is the full brief for building an app on RetroHarbor: how to sign in, every route an app can use, the exact response shapes, and behavior that is easy to get wrong.

RetroHarbor's web app runs on a JSON API that your own apps and scripts can use too. It is a preview, so routes can change between releases. Read [the release notes](https://github.com/dvanwinkle/retroharbor/releases) before updating.

## Sign in

An app for the household signs people in with their own username and password:

```sh
curl -X POST "https://games.example.org/api/v1/auth/token" \
  -H "Content-Type: application/json" \
  -d '{"name": "ann", "password": "...", "app": "Ann’s iPhone"}'
```

```json
{ "token": "rh_…", "role": "standard", "person": 1, "name": "Ann" }
```

- Send the token as `Authorization: Bearer rh_…` with every request. It acts as that account. Discard the password.
- `role` is `admin`, `standard` or `child`. `person` is null for the administrator. Show or hide controls by role, but expect a 403 anyway.
- `app` is the name shown under **Settings → API tokens**, where the administrator can end the sign-in. It is optional, up to 60 characters.
- Do not send an `Origin` header here either. No cookie or web header is needed.
- 401 is a wrong name or password. 429 means too many wrong attempts across the household: wait a minute.
- `POST /logout` ends this sign-in. It also ends when the account is disabled or the app goes unused for 90 days. Any later 401 means sign in again.
- `POST /password` with `{"current": "...", "password": "..."}` changes a user's own password, at least 12 characters, and signs them out everywhere else. A wrong current password is a 401 here too, so do not treat that one as a lost sign-in. The administrator changes theirs in the web app (403).
- `GET /session` returns `{"setup", "signed", "role", "person": {"id", "name"}, "theme"}`, with `person` null for the administrator. It answers 200 even when signed out, so check `signed`.
- `setup: true` means the server has no accounts yet. The administrator creates the other accounts in the web app under **Family**.

## Who can do what

| | Administrator | Standard user | Child |
| --- | --- | --- | --- |
| See the library and global collections | yes | yes, within their play rules | yes, within their play rules |
| Change global collections | yes | no (403) | no (403) |
| Have their own collections | no, theirs are the global ones | yes | yes |
| Choose games for handhelds | all of them | their own | their own, each game needs approval |
| Find games and use the want list | yes | yes | no (403) |
| `/player`, their own requests and play time | no (403) | yes | yes |
| Everything under **Administrator only** below | yes | no (403) | no (403) |

An administrator signed in through an app can use only the routes in this guide, like a manage token.

## Tokens for scripts

Create a token under **Settings → API tokens** and send it with every request:

```sh
curl -H "Authorization: Bearer $TOKEN" "https://games.example.org/api/v1/library?page=0"
```

- **Read** tokens use the GET routes below. They can see player names, requests and play time, so treat them as private.
- **Read and manage** tokens also use the POST routes. Each such call is audited.
- A token is shown once, and the server keeps only its hash. Store it in the phone's keychain or a secret store, never in source control or a URL. Revoke it in Settings and it stops working right away.
- Use the address you open RetroHarbor with. Requests for any other host are refused. Web pages on other sites cannot call the API, because the server sends no CORS headers.
- Tokens cannot manage accounts, passwords, IGDB credentials, play rules or other tokens. They cannot pair, set up, approve or revoke handhelds, or restore saves. They cannot change an IGDB match, read the activity list, remove missing games or download game files.

POST bodies are JSON unless noted. Errors return `{"detail": "..."}` with 401 for an unknown or revoked token, 403 for something the token may not do, 404 for something unknown, 409 for a conflict and 422 for invalid input. `/openapi.json` lists every route, including ones tokens cannot use. All paths below start with `/api/v1`.

## Read

Any signed-in user can call these. They return only what that user may see.

| Route | Returns |
| --- | --- |
| `GET /library?page=0` | 40 games a page, with `matched`, totals, platforms, collections and the latest scan. Filter with `q` (part of the title; case and accents don't matter), `platform` (display name), `shelf` (collection ID, including the games it follows) and `health` (`present`, `missing` or `copies`). `sort` is `title` or `platform`. Without `page` it returns every game. |
| `GET /games/{id}` | One game with its details, number of copies and collection IDs in `shelves` |
| `GET /games/{id}/screenshots/{image}` | A JPEG named in the game's `screenshots` |
| `GET /covers/{id}` | A game's PNG cover, or 404 |
| `GET /collections` | Global collections, the user’s own, and one for each of their handhelds |
| `GET /collections/{id}` | One collection with every game in it, where each comes from and, for a handheld, what became of it |
| `GET /wants` | The want list in `items`. Each `state` is `waiting`, `arrived` or `sent`. |
| `GET /find?q=&system=&sort=&original=false&page=0` | IGDB games for the library's systems, marked `owned` and `wanted`. `sort` is `name`, `popular` or `newest`. `original=true` keeps only games from a system's own time. |
| `GET /find/systems` | Values for `system` |
| `GET /find/cover/{cover}` | The cover named by a found or wanted game. 404 means there is none. After 502 or 503, show a placeholder and try again later. |
| `GET /devices` | The user’s handhelds (all of them for the administrator), whether they are online, and their last sync |

### Administrator only

| Route | Returns |
| --- | --- |
| `GET /inbox` | Files waiting or recently filed |
| `GET /family` | Players, their handhelds and requests |
| `GET /policies` | Play rules and today's reported seconds |
| `GET /saves` | Save versions and restores, without contents |
| `GET /igdb` | Lookup status and matches to review |
| `GET /igdb/games/{id}?q=` | A library game's current match, and IGDB games on its system to pick from. Without `q` it searches for the file's title. |
| `GET /firmware` | BIOS file states |

## Manage

| Route | Body | Does |
| --- | --- | --- |
| `POST /collections` | `{"name": "Trip", "games": ["<id>"], "follow": [2]}`; only `name` is required | Creates a global collection for the administrator, and a personal one for anyone else |
| `POST /collections/{id}` | `{"name": "...", "add": [], "remove": [], "follow": [], "unfollow": []}`, all optional | Edits a collection and syncs the handhelds that get games from it |
| `POST /collections/{id}/remove` | none | Deletes a collection. Its games stay in the library. |
| `POST /devices/{id}/sync` | none | Sends a handheld its collection again |
| `POST /devices/{id}/free` | `{"removed": <bytes>}` from `GET /devices` | Has the handheld delete the games it already removed. 409 if the size changed. Not for tokens made in Settings. |
| `POST /devices/{id}/assign` | `{"collection": 1}` or `null` | Makes the handheld follow just this collection, or none. Games added to it singly stay. |
| `POST /wants` | `{"id": <IGDB ID>, "system": "", "collection": 5}`; only `id` is required | Wants a game for the household |
| `POST /wants/{id}/arrival` | `{"collection": 1}` or `null` | Chooses where it goes when it arrives |
| `POST /wants/{id}/remove` | none | Takes it off the list |
| `POST /logout` | none | Ends an app’s sign-in |

### Administrator only

| Route | Body | Does |
| --- | --- | --- |
| `POST /devices/{id}/owner` | `{"person": 1}` or `null` | Gives a handheld to a user, or takes it back. A user can have several. |
| `POST /scan` | none | Queues a library scan |
| `POST /inbox/upload?name=Game.gb` | the file's bytes | Uploads one game to the inbox, up to 4 GB. A name already in the inbox is a 409, and so is storage that can’t add a file safely. |
| `POST /inbox/check` | none | Starts an inbox check, including files that couldn’t be read or filed before, and answers without waiting for it |
| `POST /inbox/{id}` | `{"action": "add", "system": "gb"}` or `{"action": "remove"}` | Files a waiting game, or permanently deletes the inbox file |
| `POST /requests/{person}/{offer}/{action}` | `{"was": "pending", "device": "d1"}`, both optional | Decides a request, or changes a decision. `action` is `approved` or `declined`. `device` puts an approved game on that handheld. |
| `POST /fulfillment/{offer}` | `{"game": "<id>"}` | Links a library game to an approved title and sends it to the handhelds chosen for it |
| `POST /share` | `{"people": [1], "collection": 1}` or a `title` | Shares games with players |
| `POST /policies/{person}/extend` | none | Allows play for the next 15 minutes. Saving rules does not end it |
| `POST /platforms` | `{"source": "...", "label": "Game Boy"}` | Renames a platform. `source` is a key of `mappings` in `/library`. |
| `POST /igdb/match` | none | Looks up new games |
| `POST /igdb/review/{game}` | `{"match": <IGDB ID>}` or `null` | Settles an uncertain match |

## Building an app

- Ask for the server address, username and password on first run. Check the address with `GET /session`. 403 with `Invalid origin` means the address is not the one the server is set up for. An HTML page or a redirect means a proxy's sign-in is in the way.
- Require HTTPS, keep the token in the platform's secure storage, and send it only to that address. Do not follow redirects to another host with it.
- Do not send an `Origin` header. Native HTTP clients do not, but a web view or browser fetch does, and POST is then refused.
- Send `Content-Type: application/json` with a JSON body. Routes marked "none" need no body.
- Use `editable` on collections and wants to decide which controls to show.
- `detail` is written for people, so show it as it is. Do not match on its text beyond the cases above.
- Nothing is pushed. Refresh when the screen opens or is pulled down. While a scan, inbox check or sync is running, poll every few seconds and stop when it settles.
- Covers and screenshots carry an `ETag` and `Cache-Control: private, no-cache`. Keep them, and send the tag back in `If-None-Match` before each use: 304 means the kept copy is current, 401 or 404 means stop showing it. Everything else is sent with `no-store`.
- Load covers and screenshots with the Authorization header. A plain image URL gets 401.
- Accept unknown fields and unknown state values, since both may be added.

## Response shapes

Times are Unix seconds in UTC. A game ID is 64 lowercase hex characters, and handheld, save version and restore IDs are strings. Every other ID is an integer. IGDB IDs, in wants and Find games, are not library game IDs.

### Game

From `/games/{id}`, and `games` in `/library`:

```json
{
  "id": "ef584403f19a277feb01d3cdccf2395bde6c575f4cab8d683733cc10ebdd1133",
  "title": "Star Quest",
  "description": "Synthetic.",
  "genre": "Puzzle",
  "year": 1994,
  "developer": "Example",
  "publisher": "Example",
  "players": 2,
  "rating": "E",
  "cover": 0,
  "platform": "Game Boy",
  "copies": 1,
  "shelves": [1],
  "screenshots": ["sc1abc"]
}
```

Everything from `description` to `rating` can be null. `cover` is 0 or 1; ask `/covers/{id}` only when it is 1. `screenshots` lists up to 10 image names in order, and is empty when there are none. `copies` is 0 when the file is missing.

### Library page

`GET /library?page=0`:

```json
{
  "total": 1,
  "missing": 0,
  "duplicates": 0,
  "matched": 1,
  "games": [],
  "platforms": { "Game Boy": 1 },
  "mappings": { "Game Boy": "Game Boy" },
  "collections": [{ "id": 1, "name": "Trip", "kind": "global", "games": [] }],
  "job": { "id": 1, "state": "complete", "attempts": 1, "message": "1 files indexed, 4 skipped", "started": 1798016279, "skipped": { "total": 1, "files": [{ "path": "psx/Set.m3u", "reason": "Disc 2.chd is missing or can't be used." }], "unsupported": { "total": 3, "extensions": [{ "extension": ".xyz", "count": 2 }, { "extension": "", "count": 1 }] } } },
  "endpoint": "https://games.example.org",
  "firmware": []
}
```

`matched` counts games that fit the filters, so the last page is `ceil(matched / 40) - 1`. `total`, `missing`, `duplicates` and `platforms` ignore the filters. With `page` set, `games` inside `collections` is always empty: use `GET /collections`. `job` is null before the first scan, and its `state` is `queued`, `running`, `complete` or `failed`. A complete scan can have skipped files that need fixing: `skipped.total` counts them all, and `skipped.files` names the first 100 by path. `skipped.unsupported` counts files that did not become games because their format is not known or no sheet lists them as a track: `total` counts them all, and `extensions` has the 20 most common, in lowercase with the dot. An empty `extension` stands for files without a usual one. The two totals do not overlap, and `message` has their sum. Only the administrator gets names and extensions; for others `files` and `extensions` are empty. Bytes in a name that are not UTF-8 are written like `\xff`.

### Collections

`GET /collections`:

```json
[
  {
    "id": 5,
    "name": "Ann’s handheld",
    "kind": "device",
    "person": 1,
    "device": "d1",
    "editable": true,
    "games": ["ef58…1133"],
    "follows": [{ "id": 1, "name": "Trip", "kind": "global" }],
    "total": 12
  }
]
```

- `kind` is `global`, `personal` or `device`. Every approved handheld has exactly one `device` collection, with the handheld's ID in `device` and its name. It cannot be renamed or deleted (409).
- `games` holds only the games added to it directly. `total` also counts the ones it gets by following.
- A personal collection can follow global ones. A handheld's can follow global ones and its owner's personal ones. Anything else is refused with 404 or 409. Following is live: when the followed collection changes, so does this one.
- To leave out one game of a followed collection, unfollow it and add the others singly. There is no per-game exception.
- Personal collections are private. The administrator sees only the names of ones that a handheld follows.
- Names are unique among global collections, and among each user's own.
- Creating or editing returns `{"id": 5}`.

`GET /collections/{id}` returns the same fields and `contents`:

```json
{
  "contents": [
    {
      "id": "ef584403f19a277feb01d3cdccf2395bde6c575f4cab8d683733cc10ebdd1133",
      "title": "Star Quest",
      "platform": "Game Boy",
      "cover": 1,
      "own": false,
      "from": [1],
      "state": "queued"
    }
  ]
}
```

`own` means it was added directly, and can be removed. `from` lists the followed collections it comes through, which can be ones this collection does not follow itself. `state` is only there for a handheld's collection:

| `state` | Meaning |
| --- | --- |
| `installed` | The handheld confirmed it, even if a newer sync is waiting |
| `queued` | It downloads at the next sync |
| `skipped` | The handheld left it alone at its last finished sync. `reason` says why, as text to show. |
| `waiting` | Not sent yet: sync the handheld |
| `missing` | The library's file is gone |
| `blocked` | The owner's play rules do not allow it |
| `approval` | A child's game that needs approval |

A game that cannot be sent never holds up the others. A child adding a game to their handheld asks for it, and it is sent once approved under Requests. For a game that is only followed, add it to ask. The administrator adding it approves it, for all of that child's handhelds that list it. A game in the `approval` state also has `request`: the status of the child's request for it, or null if they have not asked. After `declined`, adding the game again asks again.

### Want list

`GET /wants`:

```json
{
  "items": [
    {
      "id": 7,
      "name": "Moon",
      "year": 1995,
      "cover": "co1abc",
      "systems": ["Game Boy"],
      "collection": 1,
      "state": "waiting",
      "file": "",
      "detail": "It isn’t in your archive.",
      "by": "Ann",
      "editable": true
    }
  ],
  "collections": [{ "id": 1, "name": "Trip", "kind": "global", "devices": ["Handheld"] }]
}
```

The list is shared by the household. Wanting a game looks for it in the owner's own archive folder, and if it is there, adds it to the library for everyone. This takes seconds to a few minutes, so poll while anything is `importing`. Nothing is ever downloaded from the internet. A game that is not in the archive waits until its file is added some other way.

`id` is the IGDB ID. `state` is `waiting` for a file, `importing` while it is being added, `arrived` in the library, or `sent` to the chosen collection. `by` is who wanted it, or null for the administrator. Only that person and the administrator can change or remove it (403), which `editable` tells you. `collection` is null when the game should only stay in the library. `file` is the library file name once it arrives. `detail` says what is holding it up, and is empty otherwise. `year` and `cover` can be null. `collections` lists the collections this user may choose for `/wants/{id}/arrival` and the handhelds each one reaches. Choose a handheld's own collection to install the game on it. A sent game's destination can no longer change (404).

### Find games

`GET /find?q=moon`:

```json
{
  "games": [
    {
      "id": 7,
      "name": "Moon",
      "summary": "A synthetic adventure.",
      "year": 1995,
      "genres": [],
      "developer": "",
      "systems": ["Game Boy"],
      "cover": "co1abc",
      "wanted": true,
      "owned": []
    }
  ],
  "more": false
}
```

There is no total: load the next page while `more` is true. `owned` names the systems it is already in the library for. A text search ignores `sort`. Wait about 350 ms after typing before searching, because the server makes at most four IGDB requests a second for everyone. Without IGDB credentials this returns 409, 502 when IGDB fails, and 503 with `Retry-After` when too many requests are already waiting for it.

`GET /find/systems` returns `{"configured": true, "systems": [{"folder": "gb", "name": "Game Boy", "until": 2003}]}`. Use `folder` as `system` in `/find` and `POST /wants`.

`until` is the last year a system still got commercial releases, or null when RetroHarbor has none for it. With `original=true`, a game must have been first released by the end of that year, on any system, and not be a mod or fork. Systems whose `until` is null are not filtered, so disable the choice when only those are shown. It works with a text search too. A server without this filter ignores `original` and leaves out `until`.

### Handhelds

`GET /devices`:

```json
[
  {
    "id": "d1",
    "person": 1,
    "name": "Handheld",
    "state": "approved",
    "collection": 5,
    "seen": 1798016279,
    "version": "v0.1.0",
    "free": 1000000000,
    "total": 32000000000,
    "removed": 0,
    "freeing": 0,
    "cleanup_error": "",
    "revision": 2,
    "applied": 1,
    "report": "queued",
    "report_detail": "",
    "online": 1,
    "skipped": 0,
    "kept": 0
  }
]
```

`person` is the user it belongs to, or null for the administrator. `collection` is its own collection, where its games are chosen. `state` is `pending`, `approved` or `revoked`. `online` is 0 or 1, and `free` is in bytes. `person`, `seen`, `version` and `free` can be null. `report` is empty, `queued`, `downloading`, `deferred`, `applied` or `failed`, with the reason in `report_detail`. The handheld is up to date when `applied` equals `revision` and `skipped` is 0. `skipped` counts games in its collection that it left alone at its last finished sync; the collection has the reasons. `kept` counts removed games that are still on it, because their files were changed or their system's folder is missing. It tries them again at the next sync, which `/sync` can start.

Editing its collection queues a sync by itself. `/sync` and `/assign` return `{"revision": 2}` and queue one even if nothing changed. A handheld fetches it when it is next on, so say "queued", not "synced". Taking a game out of its collection makes the handheld remove that game, so confirm large changes first.

### Inbox

`GET /inbox` and `POST /inbox/check`:

```json
{
  "writable": true,
  "checking": false,
  "igdb": true,
  "folders": ["gb"],
  "dats": [{ "system": "gb", "games": 1200 }],
  "archive": { "systems": [{ "system": "gb", "games": 900 }], "unknown": ["Misc"] },
  "items": [
    {
      "id": 1,
      "name": "disc.iso",
      "size": 4,
      "state": "held",
      "system": "",
      "source": "",
      "dump": "unchecked",
      "target": "",
      "detail": "Choose which system this game is for.",
      "game": null,
      "title": null,
      "details": "",
      "changed": 1798016280
    }
  ]
}
```

- `checking` is true from `POST /inbox/check` until that check is over. Poll `GET /inbox` for what it found. Servers before this field finished the check before answering.
- `state`: `ready` is being processed, `held` waits for the reason in `detail`, which is a decision to make or something to fix, such as a file the server can’t read or full storage, `duplicate` is already in the library as `target`, `ignored` is not a usable game file, and `filed` is done.
- `system` and `target` are library folders and paths. Offer `folders` as choices when `system` is empty.
- `dump`: `good` matches a DAT, `unknown` does not, and `unchecked` means there is no DAT for the system. It can be empty.
- `game` and `title` appear after the scan that follows filing.
- `details`: `matched`, `review`, `none`, `sidecar` for the owner's own metadata, or empty while pending.

Hide uploads when `writable` is false. Send the raw file as the body, not a multipart form, and URL-encode `name`. A proxy in front of the server may allow far less than 4 GB, so show its 413 as "too large to upload here".

### Players and requests

`GET /family`:

```json
{
  "people": [{ "id": 1, "name": "junior", "role": "child" }],
  "disabled": [{ "id": 2, "name": "robin", "role": "standard" }],
  "devices": [{ "id": "d1", "name": "Handheld", "person": 1, "revision": 0 }],
  "requests": [
    { "person": 1, "offer": 1, "name": "junior", "title": "Future", "status": "pending", "game": null, "handhelds": [] }
  ],
  "waiting": [{ "id": 1, "title": "Future" }],
  "games": 120,
  "unrated": 14
}
```

`role` is `child` or `standard`. `disabled` lists accounts that are turned off, which appear nowhere else in this answer. Only the administrator's web app can enable one again. `name` in a request is the player's name, and `status` is `pending`, `approved`, `declined` or `cancelled`. The latest activity comes first. Decide one with its `person` and `offer`. Send the `status` you showed as `was`, for example `{"was": "approved"}` to take back an approval; without it, only a `pending` request can be decided. If the status is no longer that one, because someone else decided or the player asked again or cancelled, nothing changes and the answer is a 409: load the list again. Taking back an approval syncs a child's handhelds without the game. A player asking again after a no makes the same request `pending` again. `games` and `unrated` count the library and its games without an age rating. A null `game` means the library has no file for it yet, and `waiting` lists approved titles that need one.

Approving does not put a game on a handheld by itself. Send `device`, the ID of one of the player's handhelds from `devices`, to approve the game and add it to that handheld's collection in one step. A handheld that is not approved or not theirs is a 409 and nothing changes; `device` with `declined` is a 422. A game the player's play rules block cannot be approved (403). For a title without a file, the choice is kept until `POST /fulfillment/{offer}` links one. It is dropped if the approval is taken back, and not used while the handheld is revoked or someone else's.

`handhelds` in a request lists the player's handhelds that have the game in their collection, as `{"id": "d1", "name": "Handheld", "state": "queued"}` with the same [states](#collections) as a collection, and `reason` when it is `skipped`. For an approved title without a file, it has the chosen handheld as `missing`. An approved request with an empty list is not on a handheld yet. The approval's answer is `{"status": "approved", "handhelds": […]}`. Linking a file answers `{"available": true, "requests": […]}` with every approved request for the title in the form above. Show the states instead of assuming the game was sent: its rating is only known once it is linked, so play rules can still block it.

`GET /policies`:

```json
[
  {
    "person": 1,
    "rules": {
      "daily": 60,
      "weekly": 420,
      "start": 7,
      "school": 20,
      "weekend": 21,
      "zone": "America/New_York",
      "esrb": "E",
      "pegi": "3",
      "unknown": false,
      "allow": [],
      "deny": []
    },
    "revision": 1,
    "extension": 0,
    "devices": [{ "name": "Handheld", "policy_received": 0, "today": 0 }]
  }
]
```

`daily` and `weekly` are minutes. `start`, `school` and `weekend` are hours in `zone`, an IANA time zone name. Send `zone` back when saving rules: without it the hours are read as UTC. `today` and the budgets count UTC days. `extension` is when the extra time ends. `today` is seconds. RetroHarbor does not enforce these limits on real handhelds yet, so an app must not present them as working parental controls.

### Other reads

- `GET /saves`: `{"versions": [{"id", "person", "game", "name", "sha", "created", "size", "title", "device"}], "restores": [{"id", "version", "state", "device"}]}`
- `GET /igdb`: `{"configured", "running", "error", "screenshots_waiting", "counts", "review": [{"game", "title", "platform", "candidates": [{"id", "name", "year"}]}]}`. `counts` maps `matched`, `review` and `none` to numbers and leaves out zeros.
- `GET /igdb/games/{id}`: `{"state", "match", "own": {"details", "cover"}, "search", "games": [{"id", "name", "year", "cover"}]}`. `state` is `matched`, `review`, `none`, or empty when the game was never looked up. `own` says which of the owner's own files win over IGDB. `search` is the text that was searched. `cover` works with `/find/cover/{cover}`.

Changing a match is for the administrator's web sign-in only, because it can change an age rating. There, `POST /igdb/games/{id}` answers `{"state": "matched"}` or `{"state": "none"}` once title, details, cover, rating and screenshots have changed together. It fetches everything first, so allow it up to a minute. It returns 400 when IGDB does not list the game for the library game's system, 409 without IGDB credentials, 502 when IGDB fails and 503 with `Retry-After` when too many requests are waiting. After any of these the old match is unchanged. `null` needs neither credentials nor IGDB. A game's cover can change this way, so fetch it again after a change.
- `GET /firmware`: `[{"platform", "name", "sha", "state"}]`

## Suggested first version

1. Sign in with address, username and password, and keep only the token.
2. Library with search, platform filter, paging, covers and a game page.
3. Find games with a Want button, and the want list with its progress.
4. Collections: global ones to look at, the user's own to make and edit, and following.
5. Handhelds: open one to its collection, choose what it follows, add single games and see each game's state.
6. For the administrator: edit global collections, and approve or decline requests.

Build against a local server with made-up games, as the [README](../README.md) describes, not the owner's live library. Never put a real address or token in source control, logs or test fixtures.
