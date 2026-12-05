-- Idempotent performance indexes for an existing MFI database.
-- Run during a quiet period: SQL Server may briefly lock tables while it
-- builds each index. Safe to re-run; existing indexes are skipped.
--
--   sqlcmd -S <server> -d <database> -i scripts\add_performance_indexes.sql
-- or
--   apply_indexes.bat

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_members_group_status' AND object_id=OBJECT_ID('dbo.members'))
    CREATE INDEX IX_members_group_status ON dbo.members(group_id, status) INCLUDE (name, passbook_no);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_groups_officer_status' AND object_id=OBJECT_ID('dbo.groups'))
    CREATE INDEX IX_groups_officer_status ON dbo.groups(program_officer_id, status);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_accounts_member_status' AND object_id=OBJECT_ID('dbo.loan_accounts'))
    CREATE INDEX IX_loan_accounts_member_status ON dbo.loan_accounts(member_id, status);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_accounts_group_status' AND object_id=OBJECT_ID('dbo.loan_accounts'))
    CREATE INDEX IX_loan_accounts_group_status ON dbo.loan_accounts(group_id, status);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_accounts_status_disbursed' AND object_id=OBJECT_ID('dbo.loan_accounts'))
    CREATE INDEX IX_loan_accounts_status_disbursed ON dbo.loan_accounts(status, disbursed_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_schedule_loan_due' AND object_id=OBJECT_ID('dbo.loan_schedule'))
    CREATE INDEX IX_loan_schedule_loan_due ON dbo.loan_schedule(loan_id, due_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_schedule_due_status' AND object_id=OBJECT_ID('dbo.loan_schedule'))
    CREATE INDEX IX_loan_schedule_due_status ON dbo.loan_schedule(due_date, status) INCLUDE (installment_amount, paid_amount, loan_id);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_transactions_loan_date' AND object_id=OBJECT_ID('dbo.loan_transactions'))
    CREATE INDEX IX_loan_transactions_loan_date ON dbo.loan_transactions(loan_id, trans_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_loan_transactions_date' AND object_id=OBJECT_ID('dbo.loan_transactions'))
    CREATE INDEX IX_loan_transactions_date ON dbo.loan_transactions(trans_date) INCLUDE (loan_id, credit, debit);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_savings_accounts_member_status' AND object_id=OBJECT_ID('dbo.savings_accounts'))
    CREATE INDEX IX_savings_accounts_member_status ON dbo.savings_accounts(member_id, status);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_savings_transactions_account_date' AND object_id=OBJECT_ID('dbo.savings_transactions'))
    CREATE INDEX IX_savings_transactions_account_date ON dbo.savings_transactions(account_id, trans_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_savings_transactions_date' AND object_id=OBJECT_ID('dbo.savings_transactions'))
    CREATE INDEX IX_savings_transactions_date ON dbo.savings_transactions(trans_date) INCLUDE (account_id, credit, debit);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_group_fund_transactions_group_date' AND object_id=OBJECT_ID('dbo.group_fund_transactions'))
    CREATE INDEX IX_group_fund_transactions_group_date ON dbo.group_fund_transactions(group_id, trans_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_group_fund_transactions_date' AND object_id=OBJECT_ID('dbo.group_fund_transactions'))
    CREATE INDEX IX_group_fund_transactions_date ON dbo.group_fund_transactions(trans_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_journal_entries_date' AND object_id=OBJECT_ID('dbo.journal_entries'))
    CREATE INDEX IX_journal_entries_date ON dbo.journal_entries(entry_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_journal_entries_reference' AND object_id=OBJECT_ID('dbo.journal_entries'))
    CREATE INDEX IX_journal_entries_reference ON dbo.journal_entries(reference);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_journal_lines_entry' AND object_id=OBJECT_ID('dbo.journal_lines'))
    CREATE INDEX IX_journal_lines_entry ON dbo.journal_lines(entry_id);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_journal_lines_account' AND object_id=OBJECT_ID('dbo.journal_lines'))
    CREATE INDEX IX_journal_lines_account ON dbo.journal_lines(account_id);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_audit_log_created' AND object_id=OBJECT_ID('dbo.audit_log'))
    CREATE INDEX IX_audit_log_created ON dbo.audit_log(created_at);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_approval_requests_status' AND object_id=OBJECT_ID('dbo.approval_requests'))
    CREATE INDEX IX_approval_requests_status ON dbo.approval_requests(status);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_member_documents_member' AND object_id=OBJECT_ID('dbo.member_documents'))
    CREATE INDEX IX_member_documents_member ON dbo.member_documents(member_id);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_collection_batches_date' AND object_id=OBJECT_ID('dbo.collection_batches'))
    CREATE INDEX IX_collection_batches_date ON dbo.collection_batches(collection_date);

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_working_days_status' AND object_id=OBJECT_ID('dbo.working_days'))
    CREATE INDEX IX_working_days_status ON dbo.working_days(status);
