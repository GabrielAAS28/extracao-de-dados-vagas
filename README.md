# DataScraper Pro

Production-grade asynchronous scraping pipeline for the **Diário Oficial da União** (https://www.in.gov.br). The project demonstrates a clean, fully-containerized architecture: an async scraper, a worker with an in-memory task queue, a PostgreSQL store, and a FastAPI service.

## Architecture

```
                  +------------------+
                  |   FastAPI API    |  GET /data, POST /scrape
                  |  (uvicorn :8000) |
                  +---------+--------+
                            |
                  enqueue ScrapeTask
                            v
            +------------------------------+
            |   Embedded ScrapingWorker    |
            |  scheduler -> InMemoryQueue  |
            |          -> consumers (N)    |
            +---------------+--------------+
                            |
                            v
              +-----------------------------+
              |     ScrapingPipeline        |
              |  scrape -> dedupe -> persist|
              +---------------+-------------+
                              |
              +---------------+---------------+
              v                               v
   +--------------------+          +-----------------------+
   | DiarioOficialScraper|         |  PostgreSQL (async)   |
   |  aiohttp + bs4     |          |   SQLAlchemy 2.0 ORM  |
   +--------------------+          +-----------------------+
```

The same worker code runs in two places:

- **Inside the API container** for development convenience (single `docker-compose up` brings everything up).
- **As a dedicated `worker` service** in `docker-compose.yml`, which is how you would scale it horizontally in production.

### Pipeline + Workers

`ScrapingWorker` runs two cooperating coroutines:

- A scheduler that enqueues a fresh `ScrapeTask` once per `WORKER_INTERVAL_SECONDS`.
- `WORKER_CONCURRENCY` consumers that pull tasks off the queue and call `ScrapingPipeline.run()`.

`ScrapingPipeline` orchestrates a single job in three steps: scrape, validate/dedupe, persist. The DB layer adds defense-in-depth via a `UNIQUE` constraint on `link` and `INSERT ... ON CONFLICT DO NOTHING`.

The queue interface lives in `app/workers/queue.py`. Swapping the in-memory queue for Redis (arq, taskiq, RQ, Celery, …) only requires implementing the `TaskQueue` ABC — no other module needs to change.

### Scraping strategy

The scraper targets `https://www.in.gov.br/leiturajornal?data=YYYY-MM-DD&secao=doX`. It uses `aiohttp` for non-blocking I/O and `BeautifulSoup` (`lxml` parser) for HTML parsing.

Resilience features:

- Custom `User-Agent` and `Accept-Language` headers.
- Per-request timeout via `aiohttp.ClientTimeout`.
- Exponential backoff with up to `SCRAPER_MAX_RETRIES` attempts (`tenacity`).
- Multiple selector strategies so small HTML changes do not break extraction:
  1. Anchors whose `href` contains `/web/dou/-/`.
  2. Block-level wrappers (`div.resultado`, `article`, …).
- Date parsing tolerates both `dd/mm/yyyy` and `yyyy-mm-dd`, with the request date as the fallback.
- Per-item error handling — one malformed entry never aborts a full run.

### Database

A single `publications` table:

| column     | type          | notes                                |
|------------|---------------|--------------------------------------|
| id         | bigserial PK  |                                      |
| title      | text          | not null                             |
| link       | varchar(2048) | **unique**, indexed (deduplication)  |
| date       | date          | indexed                              |
| section    | varchar(16)   | indexed                              |
| source     | varchar(64)   | default `diario_oficial`             |
| created_at | timestamptz   | server default `now()`               |

Tables are created on startup via `Base.metadata.create_all`. Replace with Alembic migrations for production deployments.

## Project layout

```
datascraper-pro/
├── app/
│   ├── api/
│   │   ├── main.py            # FastAPI app + lifespan + embedded worker
│   │   └── schemas.py
│   ├── core/
│   │   ├── config.py          # pydantic-settings
│   │   └── logging.py         # structlog
│   ├── db/
│   │   ├── database.py        # async engine, sessions, init_db
│   │   └── models.py          # ORM models
│   ├── scrapers/
│   │   ├── base_scraper.py    # async base + retry/timeout/UA
│   │   └── diario_oficial_scraper.py
│   ├── services/
│   │   └── pipeline.py        # ScrapingPipeline (clean architecture)
│   └── workers/
│       ├── queue.py           # TaskQueue ABC + in-memory impl
│       └── worker.py          # ScrapingWorker (scheduler + consumers)
├── tests/
│   ├── fixtures/sample_listing.html
│   └── test_scraper.py
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

## Setup

Requirements: Docker + Docker Compose. Local Python is only needed if you want to run tests outside Docker.

```bash
# 1. Clone, then copy the example env file
cp .env.example .env

# 2. Build and start everything (api + worker + postgres)
docker-compose up --build
```

The API will be live on http://localhost:8000.

## Running

- **API** — http://localhost:8000
  - Interactive docs: http://localhost:8000/docs
  - OpenAPI schema: http://localhost:8000/openapi.json
- **Worker** — runs continuously in its own container (`datascraper-worker`).
- **Postgres** — exposed on `localhost:5432` for inspection.

Logs follow the structured-logging convention (key/value pairs in dev, JSON in non-dev).

### Running the tests

```bash
# Inside the api container
docker-compose run --rm api pytest -q

# Locally (requires Python 3.11+ and the requirements installed)
pip install -r requirements.txt
pytest -q
```

## Example API usage

```bash
# Health check
curl http://localhost:8000/health

# Manually enqueue a scrape for a specific date
curl -X POST http://localhost:8000/scrape \
     -H "Content-Type: application/json" \
     -d '{"target_date": "2024-01-01", "section": "do1"}'

# List the last 10 publications
curl "http://localhost:8000/data?limit=10"

# Filter by section + date range
curl "http://localhost:8000/data?section=do1&from=2024-01-01&to=2024-12-31&limit=50"
```

Sample response from `GET /data`:

```json
{
  "items": [
    {
      "id": 1,
      "title": "DECRETO Nº 11.999, DE 1 DE JANEIRO DE 2024",
      "link": "https://www.in.gov.br/web/dou/-/decreto-n-11.999-de-1-de-janeiro-de-2024-441222222",
      "date": "2024-01-01",
      "section": "do1",
      "source": "diario_oficial",
      "created_at": "2026-05-06T12:00:00+00:00"
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

## Configuration

All settings are environment variables, listed in `.env.example`. Key knobs:

| variable                    | default              | meaning                                   |
|-----------------------------|----------------------|-------------------------------------------|
| `POSTGRES_*`                | see `.env.example`   | Database credentials                      |
| `SCRAPER_TIMEOUT_SECONDS`   | `30`                 | aiohttp total timeout                     |
| `SCRAPER_MAX_RETRIES`       | `3`                  | tenacity attempts per fetch               |
| `SCRAPER_BACKOFF_SECONDS`   | `2`                  | exponential backoff base                  |
| `WORKER_INTERVAL_SECONDS`   | `300`                | scheduler tick interval                   |
| `WORKER_CONCURRENCY`        | `2`                  | concurrent consumers                      |
| `LOG_LEVEL`                 | `INFO`               | applies to both stdlib logging & structlog|
| `APP_ENV`                   | `development`        | `production` switches logs to JSON        |

## Extending to Redis

`app/workers/queue.py` defines a `TaskQueue` ABC. To swap in Redis (arq / taskiq / Celery, etc.):

1. Implement `TaskQueue` against your client of choice.
2. Inject it into `ScrapingWorker(queue=MyRedisQueue())` in `worker.py` / `api/main.py`.

No other module needs changes — `ScrapingPipeline`, `ScrapingWorker`, and the API consume the queue strictly through the ABC.
