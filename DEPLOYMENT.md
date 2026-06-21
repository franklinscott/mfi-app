# MicroFinance Deployment

## Recommended Office Setup

Run the app from one main office computer that has SQL Server access. Other computers and phones connect to that computer over the same Wi-Fi/LAN.

Use SQL Server with `DB_SERVER=.` on the main computer.

For multiple companies, use [MASTER_TEMPLATE.md](MASTER_TEMPLATE.md). Each company should have its own database and env file.

For internet/cloud hosting where users can work even when the office laptop is off, use [CLOUD_DEPLOYMENT.md](CLOUD_DEPLOYMENT.md).

## Start Options

### Normal office/LAN use

Run:

```bat
start.bat
```

Open on the main computer:

```text
http://127.0.0.1:5000
```

Open from another computer or phone on the same network:

```text
http://MAIN-COMPUTER-IP:5000
```

### Phone camera capture

Most phone browsers block camera capture on plain HTTP when the site is opened from another device. For phone camera capture, run:

```bat
start_phone_https.bat
```

Then open:

```text
https://MAIN-COMPUTER-IP:5443
```

The browser may show a certificate warning because Flask creates a temporary local certificate. Accept it only on the trusted office network.

### Production-style office server

For daily office use without Flask debug mode, install requirements and run:

```bat
start_office_server.bat
```

This uses Waitress on HTTP. If phone camera capture is needed from other devices, use the HTTPS script instead.

## Install On Phone/Desktop

After opening the app in Chrome or Edge, use the browser menu and choose install/add to home screen. The app includes a manifest and service worker so it opens like an app.

Financial screens still require connection to the office server. The offline page is only a connection warning; transactions are not saved offline.

## Health Check

Use:

```text
http://127.0.0.1:5000/healthz
```

It should return `status: ok` when the app can reach SQL Server.

## Production Readiness Check

Before using live data, run:

```bat
production_check.bat
```

It checks the secret key, debug mode, SQL Server connection, required tables, chart of accounts, backup folder, health endpoint, and service worker.

For company databases:

```bat
production_check_company.bat companies\blissone\.env
production_check_company.bat companies\lendme\.env
```

See `GO_LIVE_CHECKLIST.md` before live operation.

## Backup And Restore Drill

Create a backup:

```bat
backup_now.bat
```

Verify that a backup can actually restore:

```bat
verify_backup.bat backups\MFI_YYYYMMDD_HHMMSS.bak
```

Do this before production and then at least weekly. A backup that has never been restored is not yet proven.

## Accounting Corrections

Do not edit or delete posted journal entries. Use **Accounts > Journal Entries > Reverse**. The system posts an opposite journal entry, links it to the original, and keeps both records visible for audit.

## Production Notes

- Use `start_office_server.bat` for daily office use.
- Use a long random `FLASK_SECRET_KEY` in `.env`.
- Keep `FLASK_DEBUG=False`.
- Restrict the server to the trusted office LAN.
- Keep Windows, SQL Server, and antivirus backups healthy.
- Test login, disbursement, collection, cash consolidation, day close, reports, and backup restore before going live.
