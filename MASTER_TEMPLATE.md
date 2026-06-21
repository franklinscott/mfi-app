# Master Template Mode

This project can be used as one master application codebase for many companies.

The recommended model is:

- One shared app folder/codebase
- One separate SQL Server database per company
- One separate env file per company under `companies/<code>/.env`
- One start script per company under `companies/<code>/`

This keeps company data separated while letting you maintain one app template.

## Create A New Company

Example:

```bat
create_company.bat "Adom Micro Credit" ADOM 5010
```

This creates:

- Database: `MFI_ADOM`
- Env file: `companies\adom\.env`
- Start script: `companies\adom\start_adom.bat`
- Admin login: `admin / admin123`

Use different ports if you want to run more than one company at the same time:

```bat
create_company.bat "Adom Micro Credit" ADOM 5010
create_company.bat "Grace Loans Ltd" GRACE 5020
create_company.bat "Unity Finance" UNITY 5030
```

## Start A Company

Run the generated script:

```bat
companies\adom\start_adom.bat
```

Then open:

```text
http://127.0.0.1:5010
```

Other computers/phones on the same Wi-Fi can use:

```text
http://MAIN-COMPUTER-IP:5010
```

## Company Branding

After login as admin:

```text
Admin > Company Profile
```

Set:

- Company name
- Short name
- License/registration number
- Address
- Phone
- Email
- Report footer

These settings are stored in that company database only.

## Important Rules

- Do not mix companies inside one database.
- Give every company a different database name.
- Give every company a different port if running side by side.
- Back up each company database separately.
- Run `production_check.bat` with the company env loaded before go-live.

## Advanced Command

You can also run the generator directly:

```bat
C:\Python313\python.exe scripts\create_company.py --name "Adom Micro Credit" --code ADOM --port 5010 --address "Accra" --phone "0240000000"
```

To recreate a test company database:

```bat
C:\Python313\python.exe scripts\create_company.py --name "Adom Micro Credit" --code ADOM --port 5010 --drop-existing
```

Use `--drop-existing` only for test/demo companies.
