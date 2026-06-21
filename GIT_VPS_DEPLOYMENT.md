# Git To Windows VPS Deployment

Use this after the app has been pushed to a Git hosting service such as GitHub, GitLab, or Bitbucket.

## 1. On This Laptop

After creating an empty remote repository online, connect it:

```bat
cd C:\Users\USER\Desktop\mfi_app
git remote add origin YOUR_REPO_URL
git branch -M main
git push -u origin main
```

Do not push real `.env` files, admin credential files, backups, logs, or member uploads. They are ignored by `.gitignore`.

## 2. On The Windows VPS

Install:

- Git
- Python 3.12 or 3.13
- SQL Server or SQL Server Express
- Microsoft ODBC Driver 17 or 18 for SQL Server

Clone the app:

```bat
git clone YOUR_REPO_URL C:\mfi_app
cd C:\mfi_app
```

Install Python dependencies:

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\pip.exe install -r requirements.txt
```

Create cloud environment files:

```bat
copy companies\blissone\.env.cloud.example companies\blissone\.env.cloud
copy companies\lendme\.env.cloud.example companies\lendme\.env.cloud
```

Edit the `.env.cloud` files and set:

- `DB_SERVER`
- `DB_USERNAME`
- `DB_PASSWORD`
- `FLASK_SECRET_KEY`

Start the apps:

```bat
start_cloud_company.bat companies\blissone\.env.cloud
start_cloud_company.bat companies\lendme\.env.cloud
```

## 3. Updating The VPS After Future Changes

On this laptop:

```bat
git add .
git commit -m "Describe the change"
git push
```

On the VPS:

```bat
cd C:\mfi_app
git pull
.venv\Scripts\pip.exe install -r requirements.txt
```

Restart the running company apps after pulling updates.

## 4. Production Notes

- Use HTTPS before real users work through the internet.
- Keep SQL Server closed to the public internet unless access is locked to trusted IPs.
- Use separate SQL users for Bliss One and LendMe.
- Run `production_check_company.bat` before live operation.
- Set up daily SQL backups and weekly restore checks.
