# USN Organizer

## USN Competition API integration

The backend connects to the competition service at
`https://devcompetition.usnexpert.com/api`. It uses server-side HTTP Basic
authentication; credentials are never sent to or bundled with the frontend.
The backend adapts competitions, games, voter time slots, applications, and
participant profiles to the existing organizer UI.

Configure these values in the root `.env` used by Docker Compose:

```env
USN_DATA_SOURCE=usn_api
USN_API_BASE_URL=https://devcompetition.usnexpert.com/api
USN_API_USERNAME=<service-account-username>
USN_API_PASSWORD=<service-account-password>
```

Use credentials that can access the Swagger-protected participant endpoints.
Do not put real credentials in Git, frontend environment variables, or chat.
Set the values on the VM and restart the backend after changes:

```bash
docker compose up -d --force-recreate backend
docker compose logs --tail=100 backend
```

The integration uses `GET /competitions/`, `GET /competitions/{id}/`,
`GET /competitions/{id}/games/`, `GET /time-slots/`,
`GET /applications/list/`, `POST /users/`,
`GET /users/by-email/{email}/`, `PUT /users/{user_id}/`, and
`POST /applications/`. On registration, the backend looks up a participant by
email, creates or updates the profile, then submits the application and any
selected voter time slots.

For a working local fallback without USN API credentials, set
`USN_DATA_SOURCE=spreadsheet`. Tournament schedules and existing judge
availability are loaded from the legacy workbook; new registrations and
organizer decisions are stored in the VM's PostgreSQL database and are not
synchronized to the USN API. Switch back to `usn_api` only after credentials
are configured.

The current Swagger does not provide `GET /users/{user_id}/` or include user
profiles in application-list responses. Organizer pages therefore show
application and participant IDs, status, and submitted availability unless
the configured source provides profile fields. The deterministic allocation
uses submitted availability, prevents overlapping assignments, respects known
club conflicts, and prioritizes ratings for the required collegium when
spreadsheet ratings are configured. Spreadsheet-mode invitation candidates
without an application are ordered by available rating criteria; their
availability and conflict status may be unknown and must be verified by the
organizer. Optional names and Telegram handles are used only to prepare the
organizer's invitation message. IDs, ratings, names, clubs, and contacts are
not sent to the LLM. Organizer decisions and invitation statuses are stored
as local PostgreSQL drafts and are not sent to the external
judge-assignment endpoint. Staffing defaults are five judges plus one reserve
for express competitions, and nine judges plus one reserve for other formats.

## Run with Docker Compose

Create a root `.env` file and keep it out of version control:

```env
POSTGRES_PASSWORD=<URL-safe-database-password>
USN_DATA_SOURCE=usn_api
USN_API_BASE_URL=https://devcompetition.usnexpert.com/api
USN_API_USERNAME=<service-account-username>
USN_API_PASSWORD=<service-account-password>
USN_SPREADSHEET_ID=
YANDEX_API_KEY=
YANDEX_FOLDER_ID=
```

For spreadsheet fallback, set `USN_SPREADSHEET_ID` (and optionally
`USN_EXTRA_SPREADSHEET_IDS`) only in the private root `.env`. Do not add the
customer workbook ID or workbook contents to this repository.

Then start the stack:

```bash
docker compose up -d --build
```

Compose applies database migrations before starting the API. The frontend
proxies `/api/` requests internally to FastAPI; PostgreSQL and FastAPI ports
are not published to the host. Open the frontend at `http://localhost`.
Adminer, if needed, is available at `http://localhost:8080` from the Docker
host only. Set the Yandex variables in the root `.env` to enable LLM
explanations; deterministic proposals do not require LLM credentials.

PostgreSQL stores organizer drafts and, in spreadsheet fallback mode, local
registration profiles and availability. In `usn_api` mode, registration
profiles and applications are stored by the external USN API.

## AI tools and allocation

The judge allocation itself is deterministic backend logic: it uses the
available application data, slot requirements, collegium ratings, and known
club conflicts. Yandex AI Studio (YandexGPT) is optional and is used only to
write a short explanation of the already-calculated result for organizers.
The LLM does not assign judges, select invitees, send invitations, or modify
tournament data. Its request contains aggregate slot counts and reasons only;
judge IDs, names, ratings, clubs, and contact details are excluded.
Invitation statuses (proposed, sent, accepted, declined) are stored in
PostgreSQL. Organizers copy and send invitation text themselves; the service
never sends messages automatically.

GitHub Copilot was used as an AI coding assistant during implementation. Code
changes are validated with the project's backend tests and frontend lint/build
commands.

### Deploy to a Yandex Cloud VM

Create an Ubuntu Compute Cloud VM with a public IP and install Docker Engine
with the Compose plugin. In the VM security group, allow TCP 22 only from your
own IP and TCP 80/443 from intended web clients. Do not expose ports 5432,
8000, or 8080 publicly.

On the VM:

```bash
git clone https://github.com/EgorchikLive/USN_DeepseekBigPuk.git
cd USN_DeepseekBigPuk
```

Create the root `.env` on the VM. Use a URL-safe database password and enter
USN API credentials directly on the VM:

```env
POSTGRES_PASSWORD=<long-url-safe-password>
USN_API_BASE_URL=https://devcompetition.usnexpert.com/api
USN_API_USERNAME=<service-account-username>
USN_API_PASSWORD=<service-account-password>
YANDEX_API_KEY=<Yandex-AI-Studio-key>
YANDEX_FOLDER_ID=<Yandex-Cloud-folder-id>
```

Start and verify the application:

```bash
docker compose up -d --build
docker compose ps
docker compose logs --tail=100 backend
curl http://localhost/health
```

The site will be available at `http://<VM-public-IP>`. The frontend uses the
same-origin `/api/v1` URL and Nginx proxies API calls to the private backend
container, so no public API URL or CORS origin is required. For HTTPS, attach
a domain and place a TLS reverse proxy in front of this HTTP service before
opening it to public users. Back up the `postgres_data` Docker volume
regularly.

## Local development

Install backend dependencies from `backend/requirements.txt`, then provide
`USN_API_USERNAME` and `USN_API_PASSWORD` in `backend/.env` (or the process
environment). Run the backend and frontend in separate terminals:

```bash
cd backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

The frontend defaults to `http://127.0.0.1:8000/api/v1`; set
`VITE_API_BASE_URL` only when the backend is hosted elsewhere.
