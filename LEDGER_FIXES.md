# Ledger integrity fixes

This release keeps member balances (savings, security deposits, loans) and the general ledger in step. It also adds a read-only reconciliation diagnostic.

## Run the diagnostic first (before applying the code changes)

Only `scripts/ledger_reconcile.py` and `reconcile_company.bat` are needed for this step. Neither one writes to the database.

```bat
reconcile_company.bat companies\blissone\.env
reconcile_company.bat companies\lendme\.env
```

Each run prints a summary and writes CSVs to `reports\reconcile_<DB>_<timestamp>\`:

| File | What it shows |
|---|---|
| 0_required_gl_accounts | GL codes the app posts to that are missing or inactive |
| 1_control_totals | Sub-ledger total vs control account (2001, 2002, 1101, 1102, 2003) |
| 2_unbalanced_journals | Journal entries where debits ≠ credits |
| 3_savings_internal | Stored balance ≠ sum of its transactions, or a negative balance |
| 4_loan_internal | Active loan `outstanding` ≠ unpaid schedule |
| 5_loan_gl_principal | Per loan: principal the GL carries vs principal still owed |
| 6_writeoff_overstatement | Unearned interest that was charged to Bad Debts (5202) |
| 7_savings_missing_gl_postings | Account/day where savings moved but the GL did not (candidates) |

Exit code 0 means everything agrees. Send any differences to the accountant, who should decide on correcting journals (use journal reversal/adjustment, never edit posted rows).

## What changed in the app

1. **One transaction per action** (`db.py`, `app.py`). Every POST (except login/logout, backup and the import module) now runs as a single database transaction. It commits once at the end, or rolls back entirely if any write or GL posting failed. That includes failures a route caught and turned into a message. When that happens the user sees "Nothing was saved…".
2. **`_auto_post` is strict by default.** A missing or inactive GL account, or any posting error, now stops the action instead of being logged and skipped.
3. **No more silent duplicate-dropping.** The content-based duplicate check (same reference/description/date/amount) is now off by default. Individual savings postings use a unique `SAV<id>-T<txn>` reference.
4. **Repayments use `Decimal` throughout.** The one routine (`_apply_loan_repayment`) is now also used by group collection. It locks schedule rows, refuses zero, negative or over-payments, and splits principal and interest on the loan's contract (`disbursed + service_charge`), the same basis as Accounts › Reconciliation.
5. **Write-off posts only the unpaid principal** to 5202. Unpaid interest was never income, so nothing is reversed for it. The reported outstanding (`write_off_amount`) is unchanged.
6. **Foreclosure clears principal first.** Any shortfall below the principal still owed is written off to 5202, so a closed loan no longer leaves a balance in 1101/1102. *Accounting policy change: have the accountant confirm.*
7. **Withdrawals and offsets use a single guarded update** (`balance = balance - x WHERE balance >= x`). Two cashiers can no longer overdraw an account or overwrite each other's posting.
8. **Approval consumption is atomic**, so one approval can't be used twice.
9. **Overdue "save all"** now requires a cash-operations role and an open working day. It is all-or-nothing.
10. Removed three blocks of unreachable legacy code in `routes/loans.py`. These were the old non-atomic loan creation and collection paths that ran after a `return`.

## Behaviour your staff will notice

- If a GL account the app needs is missing or inactive, the action is refused with a message instead of saving half. Fix any rows in `0_required_gl_accounts.csv` **before** deploying.
- Overpayments are refused, and so is a group collection line above the loan's unpaid schedule. The message names the loan. `4_loan_internal.csv` lists loans where `outstanding` and the schedule already disagree.
- If a request fails, its audit-log line is rolled back too.

## Recommended SQL Server setting

To avoid readers waiting on in-flight transactions, run this once per database, out of hours:

```sql
ALTER DATABASE [YourDb] SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;
```

## Deploy checklist

1. Back up both databases (`backup_company.bat`).
2. Run the diagnostic on both companies and keep the reports.
3. Apply the code (`git apply ledger_integrity.patch`, or copy the files).
4. `pytest tests/test_ledger_integrity.py tests/test_money_logic.py`
5. Do the GO_LIVE_CHECKLIST dummy working day on a test copy. Include a repayment, an overpayment attempt, a savings withdrawal, a foreclosure below principal and a write-off.
6. Re-run the diagnostic. New activity should add no new differences.

# Access control: officer portfolio scope (added 2026-09-26)

Program officers can now only open, edit or post against groups, members, loans and savings accounts in **their own groups**. Before this, any logged-in officer could open any loan or member by changing the number in the address bar.

* `app.py` adds `can_access()` and the `@scoped(kind)` route decorator. A blocked attempt returns the 403 page and writes an `ACCESS_DENIED` line to the audit log.
* Scoped routes: loan detail/print/repay, individual transaction, collection (and every line in a collection must belong to that group), group view/qualify, member new/view/statement/edit/move/photo, and savings detail/transact.
* The savings list, member search and member-move target list now only show the officer's own portfolio.
* The overdue "save all" form rejects any loan outside the officer's portfolio.
* Admin and manager are unrestricted. Users not linked to a program officer (cashier, accountant) keep company-wide access, as before.
* A user with role *officer* who is **not linked** to a program officer now sees nothing (before, they saw everything).
* Individual clients (no group) belong to no officer, so officers can still serve them. Set `OFFICER_SEES_UNASSIGNED_CLIENTS = False` in `app.py` to hide them.
* Not yet scoped: the reports pages still show company-wide figures to anyone logged in.
* Tests: `tests/test_access_control.py`. Previous route files: `backups/pre_access_control_20260926/`.
