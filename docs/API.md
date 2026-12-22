# API

RetroHarbor's web app runs on a JSON API that your own apps and scripts can use too. It is a preview, so routes can change between releases. Read [the release notes](https://github.com/dvanwinkle/retroharbor/releases) before updating.

## Tokens

Create a token under **Settings → API tokens** and send it with every request:

```sh
curl -H "Authorization: Bearer $TOKEN" "https://games.example.org/api/v1/library?page=0"
```

- **Read** tokens use the GET routes below. They can see player names, requests and play time, so treat them as private.
- **Read and manage** tokens also use the POST routes. Each such call is audited.
- A token is shown once, and the server keeps only its hash. Store it in the phone's keychain or a secret store, never in source control or a URL. Revoke it in Settings and it stops working right away.
- Use the address you open RetroHarbor with. Requests for any other host are refused. Web pages on other sites cannot call the API, because the server sends no CORS headers.
- Tokens cannot manage accounts, passwords, IGDB credentials, play rules or other tokens. They cannot pair, set up, approve or revoke handhelds, or restore saves. They cannot download game files.

POST bodies are JSON unless noted. Errors return `{"detail": "..."}` with 401 for an unknown or revoked token, 403 for something the token may not do, 404 for something unknown, 409 for a conflict and 422 for invalid input. `/openapi.json` lists every route, including ones tokens cannot use. All paths below start with `/api/v1`.

## Read

| Route | Returns |
| --- | --- |
| `GET /library?page=0` | 40 games a page, with `matched`, totals, platforms, collections and the latest scan. Filter with `q`, `platform` (display name), `shelf` (collection ID) and `health` (`present`, `missing` or `copies`). `sort` is `title` or `platform`. Without `page` it returns every game. |
| `GET /games/{id}` | One game with its details, number of copies and collection IDs in `shelves` |
| `GET /covers/{id}` | A game's PNG cover, or 404 |
| `GET /collections` | Collections with their game IDs |
| `GET /wants` | The want list in `items`. Each `state` is `waiting`, `arrived` or `sent`. |
| `GET /find?q=&system=&sort=&page=0` | IGDB games for the library's systems, marked `owned` and `wanted`. `sort` is `name`, `popular` or `newest`. |
| `GET /find/systems` | Values for `system` |
| `GET /find/cover/{cover}` | The cover named by a found or wanted game |
| `GET /devices` | Handhelds, whether they are online, and their last sync |
| `GET /inbox` | Files waiting or recently filed |
| `GET /family` | Players, their handhelds and requests |
| `GET /policies` | Play rules and today's reported seconds |
| `GET /saves` | Save versions and restores, without contents |
| `GET /igdb` | Lookup status and matches to review |
| `GET /firmware` | BIOS file states |

## Manage

| Route | Body | Does |
| --- | --- | --- |
| `POST /scan` | none | Queues a library scan |
| `POST /collections` | `{"name": "Trip", "games": ["<id>"]}` | Creates a collection |
| `POST /collections/{id}` | `{"name": "...", "add": [], "remove": []}`, all optional | Edits a collection and syncs handhelds using it |
| `POST /devices/{id}/assign` | `{"collection": 1}` or `null` | Sends a collection to a handheld |
| `POST /wants` | `{"id": <IGDB ID>, "system": ""}` | Adds a game to the want list |
| `POST /wants/{id}/arrival` | `{"collection": 1}` or `null` | Chooses where it goes when it arrives |
| `POST /wants/{id}/remove` | none | Takes it off the list |
| `POST /inbox/upload?name=Game.gb` | the file's bytes | Uploads a game to the inbox |
| `POST /inbox/check` | none | Checks the inbox now |
| `POST /inbox/{id}` | `{"action": "add", "system": "gb"}` or `{"action": "remove"}` | Files a waiting game, or permanently deletes the inbox file |
| `POST /requests/{person}/{offer}/{action}` | none | `approved` or `declined` |
| `POST /fulfillment/{offer}` | `{"game": "<id>"}` | Links a library game to an approved request |
| `POST /share` | `{"people": [1], "collection": 1}` or a `title` | Shares games with players |
| `POST /policies/{person}/extend` | none | Adds 15 minutes of play time |
| `POST /platforms` | `{"source": "gb", "label": "Game Boy"}` | Renames a platform |
| `POST /igdb/match` | none | Looks up new games |
| `POST /igdb/review/{game}` | `{"match": <IGDB ID>}` or `null` | Settles an uncertain match |
