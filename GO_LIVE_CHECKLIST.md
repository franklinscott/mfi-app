# Go-Live Checklist

Run this for each company before live use.

## 1. Start The Company App

Bliss One FNGO:

```bat
companies\blissone\start_blissone.bat
```

LendMe Micro-credit:

```bat
companies\lendme\start_lendme.bat
```

## 2. Login

Use the generated credentials:

- `companies\blissone\ADMIN_CREDENTIALS.txt`
- `companies\lendme\ADMIN_CREDENTIALS.txt`

Change the admin password after first login.

## 3. Run Production Check

```bat
production_check_company.bat companies\blissone\.env
production_check_company.bat companies\lendme\.env
```

Both must pass.

## 4. Open Firewall Ports

Run as Administrator:

```bat
allow_firewall_ports.bat
```

Bliss One FNGO uses port `5010`.

LendMe Micro-credit uses port `5020`.

## 5. Optional Auto-Start On Boot

Run as Administrator:

```bat
install_company_startup_task.bat blissone
install_company_startup_task.bat lendme
```

## 6. Backup Drill

```bat
backup_company.bat companies\blissone\.env
backup_company.bat companies\lendme\.env
```

Then verify the generated `.bak` files:

```bat
verify_backup.bat backups\YOUR_BACKUP_FILE.bak
```

## 7. User Setup

Create named users. Do not share the admin account.

Minimum roles:

- Admin
- Manager
- Accountant
- Cashier
- Loan Officer

## 8. Dummy Working Day Test

Before live data:

1. Open working day.
2. Register a test member.
3. Open savings/security account.
4. Disburse a small cheque loan.
5. Post collection.
6. Post cash consolidation.
7. Check GL Posting Control.
8. Check Daily Profit.
9. Close day.
10. Backup and verify restore.

## 9. Live Use Rule

If a posted accounting entry is wrong, use journal reversal. Do not delete or silently edit posted records.
