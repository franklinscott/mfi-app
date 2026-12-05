# GL additions (2026-10-30)

These changes use the app's existing chart of accounts. No account has been renumbered or renamed. The previous files are in `backups/pre_gl_additions_20261030/`.

## 1. New accounts (added automatically at startup)

| Code | Name | Type |
|---|---|---|
| 2901 | Suspense - Unallocated Receipts | Liability |
| 2902 | Loan Overpayments / Refunds Due | Liability |
| 4202 | Recoveries on Written-off Loans | Income |

The app does not post to these accounts automatically yet. Use a manual journal for them (for example, cash received for a written-off loan: Dr 1001 / Cr 4202).

## 2. Loan / savings / member tags on journal lines

* `journal_lines` gets three new columns: `loan_id`, `savings_account_id` and `member_id`, each with an index.
* `_auto_post` fills them from the reference: `LN12…`/`WO12` → loan 12, `SAV7…` → savings account 7, `MEM3` → member 3. A caller can also pass them explicitly.
* At startup, existing lines in **open** periods are tagged using the same rule. Lines in locked periods are left untagged. Amounts and accounts are never changed.
* Reversals copy the tags from the lines they reverse.
* Manual journals and loan repayments offset from savings are tagged to the loan only, or not at all.
* Until the migration has run, postings go in without tags. They never fail because of this change.

## 3. Year-End Close (Finance › Year-End Close)

* Posts one entry, `YECLOSE-<year>`, dated 31 December. It brings every income and expense account for the year to zero, with the net amount going to **3003 Retained Earnings**.
* Rules: the year must have ended, earlier years must already be closed, and December must not be locked. A second manager or admin must approve it through the existing maker-checker flow.
* To undo a close, reverse the entry under Journal Entries. You can then close the year again.

## 4. Ledger Health (Finance › Ledger Health)

This page shows:

* the trial balance difference
* unbalanced entries
* entries with no lines
* postings on inactive accounts
* the suspense balance
* the overpayments balance
* ended years that have not been closed
* control-account lines with no tag

## 5. Report fixes (these change figures)

* **Date filters were being ignored.** The Trial Balance "as at", Income Statement "from/to", Balance Sheet, the reconciliation GL balances, the financial summary report and ALM all summed every journal line ever posted. Each date filter was on a LEFT JOIN, so lines outside the range were still counted. They now respect the dates.
* **Balance Sheet net income.** It looked for account type `REVENUE`, but income accounts are typed `INCOME`. So income was never counted and expenses were added as if they were profit. It now shows income less expenses that have not yet been closed to Retained Earnings.
* **Year-end closing entries are left out** of the Income Statement, financial summary and Daily Profit, so a closed year still shows its real figures.

Expect the Income Statement and Balance Sheet to show different (correct) numbers after the restart. Re-check any figures you have already sent out from those screens.

## Deploy

1. Back up both databases (`backup_company.bat`).
2. Restart both company instances. The migrations run on startup.
3. Open Finance › Ledger Health for each company and follow up anything shown in red.
4. Check that the Balance Sheet shows "Balanced".
5. Tests: `pytest tests/test_gl_additions.py` (22 tests; they don't need SQL Server).
