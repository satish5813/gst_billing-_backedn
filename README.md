# GST Billing SaaS Backend

Production API services for an Indian GST billing SaaS product. The backend provides tenant-isolated billing, licensing, ledgers, GST and non-GST invoices, reports, reminders, PDF documents, and Excel exports.

The public deployment entry point is FastAPI on Uvicorn. See [BACKEND_DEPLOYMENT.md](BACKEND_DEPLOYMENT.md) for the exact Coolify configuration.

The original Windows desktop application uses the same tested domain services.

## What is included

- Encrypted MySQL connection profile (Windows DPAPI)
- Admin/Staff login with bcrypt password hashing
- Multi-company setup and per-financial-year numbering
- Customer, item/service, and vendor masters
- Quotation, proforma, tax invoice, and purchase entry
- Intra-state CGST/SGST and inter-state IGST calculation
- Per-line and overall discounts, Indian amount formatting and words
- Partial customer payments and outstanding tracking
- Sales, purchase, and monthly GST reports
- Professional A4 PDF invoices and PDF/Excel report exports
- Audit-safe void fields: invoices and purchases are never hard-deleted
- PyInstaller configuration for a Windows executable

## Local setup

1. Ensure MySQL 8 is running.
2. Open PowerShell in this folder.
3. Create the virtual environment and install dependencies:

   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

4. Configure the database. The password is encrypted for the current Windows user:

   ```powershell
   .\.venv\Scripts\python.exe configure_database.py --host 127.0.0.1 --database gst_accounts --username root --password "YOUR_PASSWORD"
   ```

5. Start the application:

   ```powershell
   .\.venv\Scripts\python.exe main.py
   ```

On first launch, create the first administrator account. Then add a company before creating customers, items, or documents.

The supplied local setup uses MySQL user `root`, database `gst_accounts`, and port `3306`. For a VPS, use a dedicated least-privileged MySQL user and provide `--ssl-ca C:\path\to\ca.pem`.

## Database

SQLAlchemy creates or upgrades the initial tables when the app starts. [schema.sql](schema.sql) is also provided for manual provisioning:

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p < schema.sql
```

Money is stored as `DECIMAL(14,2)`, line quantities use `DECIMAL(12,3)`, and foreign keys/indexes are defined for reporting and audit integrity.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The automated tests cover intra-state and inter-state GST, discounts, rounding, Indian digit grouping, and amount-in-words conversion.

## Windows executable

```powershell
.\build.ps1
```

The executable is created at `dist\GSTAccounts.exe`. The encrypted database profile is user-specific and is intentionally not bundled into the executable.

## Production recommendations

- Do not use the MySQL `root` account for remote access.
- Restrict port 3306 to the office IP and require TLS.
- Give Staff accounts only the access needed inside the application.
- Run a daily encrypted `mysqldump` backup with a tested restore procedure.
- Keep the application and database server clocks synchronized.
## Production SaaS deployment

The web API supports environment-only production configuration. Copy the supplied
environment example into your hosting secret manager and set real values there; the
application does not load or commit a secret environment file automatically.

Required production values:

- GST_DATABASE_URL: dedicated least-privileged MySQL account and public/internal server hostname
- GST_LICENSE_SECRET: unique random secret of at least 32 characters
- GST_ALLOWED_ORIGINS: exact HTTPS URL of the React application
- GST_CREATE_DATABASE=false: recommended after initial database provisioning
- VITE_API_URL: public HTTPS API URL used when building the React application

The API stores only hashed login session tokens, generates one-time tenant licence keys,
enforces subscription and device limits, supports device activation verification, and
lets Super Admin inspect or revoke tenant devices. Licence keys are shown once when a
paid workspace is created and are never stored in plaintext.

Production traffic must terminate at an HTTPS reverse proxy such as Nginx or Caddy.
Keep MySQL port 3306 private to the API server, run daily encrypted backups, and use a
migration tool before future schema changes. Never place the MySQL URL or licence secret
inside the React bundle or Windows executable.

Licence endpoints:

- POST /api/license/activate
- POST /api/license/verify
- GET /api/superadmin/tenants/{tenant_id}/license
- POST /api/superadmin/tenants/{tenant_id}/devices/{device_id}/revoke
## Purchase fulfilment and first-time activation

When Super Admin creates a paid workspace, the API generates a tenant licence key and
temporary owner password. If SMTP is configured, both secrets are sent once to the
registered customer email and are not displayed in the portal. If delivery fails, the
account remains created and the portal shows the one-time secrets for secure manual
delivery.

A licensed tenant must activate the first device before login. The API verifies the
licence status, subscription expiry, device limit, activation revocation and tenant
ownership. Existing accounts created before licensing remain available through the
existing-account sign-in path until a licence is issued.

Configure GST_PUBLIC_APP_URL and the SMTP_* environment values from the environment
example. Use an application-specific SMTP password rather than a personal mailbox
password.

Sales documents support explicit GST and NON_GST tax modes. NON_GST invoices force all
line tax rates and CGST, SGST and IGST values to zero, are excluded from GST output
summaries, and print as INVOICE with a GST NOT CHARGED notice.
