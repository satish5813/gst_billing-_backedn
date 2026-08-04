# GST Billing backend deployment with Coolify

This repository contains the tenant-isolated GST Billing API. The public server is
FastAPI running on Uvicorn. Existing billing endpoints are preserved through the
FastAPI compatibility boundary while the route layer is migrated incrementally.

## Coolify resource settings

Create an **Application** from this repository with these values:

- Branch: `main`
- Build pack: `Dockerfile`
- Dockerfile: `/Dockerfile`
- Exposed port: `8000`
- Health check path: `/api/health`
- Health check port: `8000`
- Domain: `https://api.your-domain.example`

Place the application and MySQL resource in the same Coolify project/environment.
Enable **Connect to Predefined Network**, then copy the complete **MySQL URL
(internal)** into `GST_DATABASE_URL`. The internal database hostname is expected to
resolve only inside Coolify and must not be published to the internet.

## Required runtime variables

```dotenv
GST_ENV=production
GST_DATABASE_URL=mysql://USER:PASSWORD@COOLIFY_MYSQL_HOST:3306/default
GST_CREATE_DATABASE=false
GST_ALLOWED_ORIGINS=https://app.your-domain.example
GST_LICENSE_SECRET=replace-with-a-unique-random-value-of-at-least-32-characters
GST_SESSION_TTL_HOURS=10
GST_PUBLIC_APP_URL=https://app.your-domain.example
```

Do not mark secrets as build variables and never commit a real `.env` file.

Optional SMTP variables for licence delivery and reminders:

```dotenv
SMTP_HOST=smtp.hostinger.com
SMTP_PORT=465
SMTP_USERNAME=billing@your-domain.example
SMTP_PASSWORD=replace-in-coolify-only
SMTP_FROM_EMAIL=billing@your-domain.example
SMTP_FROM_NAME=GST Billing
SMTP_USE_TLS=false
SMTP_USE_SSL=true
```

## First deployment

The application user in the internal MySQL URL must have permission to create and
alter tables inside the selected database. On first start, SQLAlchemy creates the
application schema and runs the existing safe schema upgrades. `GST_CREATE_DATABASE`
stays `false` because Coolify has already created the database.

Only one API container/worker should be used for the first deployment. After the
schema exists, horizontal scaling can be introduced together with versioned Alembic
migrations.

## Verification

After Coolify reports the resource as healthy:

```text
GET https://api.your-domain.example/api/live
GET https://api.your-domain.example/api/health
```

Both return `{"status":"ok"}` when the API and MySQL connection are available.
Interactive API documentation is disabled automatically when `GST_ENV=production`.
