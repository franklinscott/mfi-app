# Cloud Deployment Guide

This setup makes the app accessible even when the office laptop is off or the local network changes.

## Recommended Production Architecture

Use a Windows VPS/cloud server because the app uses SQL Server and `pyodbc`.

- Windows Server VPS
- SQL Server Express, Standard, or managed SQL Server
- Python 3.12 or 3.13
- ODBC Driver 17 or 18 for SQL Server
- Waitress as the Python app server
- IIS, Caddy, or Nginx as the HTTPS reverse proxy
- One database per company

Company instances:

- Bliss One FNGO: `MFI_BLISSONE`, app port `5010`
- LendMe Micro-credit: `MFI_LENDME`, app port `5020`

## Server Setup

1. Copy the full `mfi_app` folder to the cloud server.
2. Install Python and SQL Server ODBC Driver.
3. Create a virtual environment:

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\pip.exe install -r requirements.txt
```

4. Restore the company databases to SQL Server:

```text
MFI_BLISSONE
MFI_LENDME
```

5. Create SQL Server logins for the app. Do not use the SQL Server `sa` account.

Minimum database permissions for each company app user:

```sql
USE [MFI_BLISSONE];
CREATE USER [mfi_blissone_app] FOR LOGIN [mfi_blissone_app];
ALTER ROLE db_datareader ADD MEMBER [mfi_blissone_app];
ALTER ROLE db_datawriter ADD MEMBER [mfi_blissone_app];
ALTER ROLE db_ddladmin ADD MEMBER [mfi_blissone_app];
```

Repeat for `MFI_LENDME` with a separate login.

## Company Environment Files

Copy the examples:

```bat
copy companies\blissone\.env.cloud.example companies\blissone\.env.cloud
copy companies\lendme\.env.cloud.example companies\lendme\.env.cloud
```

Edit each `.env.cloud` file:

- `DB_SERVER`
- `DB_USERNAME`
- `DB_PASSWORD`
- `FLASK_SECRET_KEY`

For cloud SQL, use:

```text
DB_TRUSTED_CONNECTION=False
DB_ENCRYPT=yes
DB_TRUST_SERVER_CERTIFICATE=no
FLASK_ENV=production
SESSION_COOKIE_SECURE=True
USE_WAITRESS=True
```

If HTTPS is terminated by IIS/Caddy/Nginx, keep:

```text
APP_HTTPS=False
```

## Start Each Company

Bliss One:

```bat
start_cloud_company.bat companies\blissone\.env.cloud
```

LendMe:

```bat
start_cloud_company.bat companies\lendme\.env.cloud
```

Check:

```text
http://SERVER-IP:5010/healthz
http://SERVER-IP:5020/healthz
```

## Domain And HTTPS

Use a domain or subdomains:

```text
https://blissone.yourdomain.com
https://lendme.yourdomain.com
```

Configure the reverse proxy:

- `blissone.yourdomain.com` -> `127.0.0.1:5010`
- `lendme.yourdomain.com` -> `127.0.0.1:5020`

Do not expose SQL Server port `1433` publicly unless the cloud firewall is locked down to trusted IP addresses.

## Backups

Schedule daily SQL backups and copy them away from the server.

Recommended:

- Daily full database backup
- Weekly restore verification
- Keep at least 30 days of backups
- Store a copy outside the VPS provider

## Go-Live Checks

Before users start live work:

```bat
production_check_company.bat companies\blissone\.env.cloud
production_check_company.bat companies\lendme\.env.cloud
```

Then test:

- Login
- Member registration
- Camera/upload photo
- Loan approval and disbursement
- Cheque/bank selection
- Group collection
- Individual transaction
- Savings deposit/withdrawal
- Security deposit offset/loan adjustment
- Cash consolidation
- GL posting
- Day close
- Audit log
- Backup and restore

## Important Rule

The laptop setup and the cloud setup should not both accept live transactions into different databases. Once cloud is live, staff should use only the cloud URL.
