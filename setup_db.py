"""Run once to create the MFI database and seed default data."""
import pyodbc
from werkzeug.security import generate_password_hash

MASTER = "Driver={ODBC Driver 17 for SQL Server};Server=.;Database=master;Trusted_Connection=yes;TrustServerCertificate=yes;Encrypt=no;"
MFI    = "Driver={ODBC Driver 17 for SQL Server};Server=.;Database=MFI;Trusted_Connection=yes;TrustServerCertificate=yes;Encrypt=no;"

DDL = """
CREATE TABLE companies (
    id INT IDENTITY PRIMARY KEY,
    company_code NVARCHAR(50) NOT NULL UNIQUE,
    company_name NVARCHAR(150) NOT NULL,
    database_name NVARCHAR(128),
    is_active BIT NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE users (
    id INT IDENTITY PRIMARY KEY,
    username NVARCHAR(50) NOT NULL UNIQUE,
    password_hash NVARCHAR(200) NOT NULL,
    full_name NVARCHAR(100),
    role NVARCHAR(20) NOT NULL DEFAULT 'staff',
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    is_active BIT NOT NULL DEFAULT 1,
    force_password_change BIT NOT NULL DEFAULT 0,
    password_changed_at DATETIME NULL,
    failed_login_count INT NOT NULL DEFAULT 0,
    locked_until DATETIME NULL,
    last_login_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE company_settings (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    company_name NVARCHAR(150) NOT NULL DEFAULT 'MicroFinance',
    short_name NVARCHAR(50) NOT NULL DEFAULT 'MFI',
    license_no NVARCHAR(80),
    address NVARCHAR(300),
    phone NVARCHAR(50),
    email NVARCHAR(100),
    logo_file NVARCHAR(200),
    report_footer NVARCHAR(300),
    created_at DATETIME NOT NULL DEFAULT GETDATE(),
    updated_at DATETIME NULL
);

CREATE TABLE program_officers (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    name NVARCHAR(100) NOT NULL,
    code INT NOT NULL UNIQUE,
    phone NVARCHAR(20),
    status INT NOT NULL DEFAULT 1
);

CREATE TABLE groups (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    name NVARCHAR(100) NOT NULL,
    meeting_day INT NOT NULL DEFAULT 1,
    meeting_time NVARCHAR(20),
    meeting_place NVARCHAR(200),
    min_members INT NOT NULL DEFAULT 10,
    program_officer_id INT NOT NULL REFERENCES program_officers(id),
    formation_date DATE NOT NULL DEFAULT GETDATE(),
    status INT NOT NULL DEFAULT 1
);

CREATE TABLE members (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    group_id INT NULL REFERENCES groups(id),
    passbook_no INT NOT NULL,
    name NVARCHAR(100) NOT NULL,
    father_name NVARCHAR(100),
    national_id NVARCHAR(50) NOT NULL,
    date_of_birth DATE,
    sex NVARCHAR(10) NOT NULL DEFAULT 'Female',
    marital_status NVARCHAR(20),
    religion NVARCHAR(30),
    education NVARCHAR(100),
    profession NVARCHAR(100),
    phone NVARCHAR(20),
    address NVARCHAR(300),
    admission_date DATE NOT NULL DEFAULT GETDATE(),
    last_reactivation_date DATE,
    status INT NOT NULL DEFAULT 1,
    closing_date DATE,
    dropout_reason NVARCHAR(200),
    notes NVARCHAR(500),
    consent_date DATE,
    consent_by NVARCHAR(100),
    consent_notes NVARCHAR(500)
);

CREATE TABLE member_status_history (
    id INT IDENTITY PRIMARY KEY,
    member_id INT NOT NULL REFERENCES members(id),
    old_status INT NULL,
    new_status INT NOT NULL,
    action_date DATE NOT NULL,
    group_from INT NULL,
    group_to INT NULL,
    reason NVARCHAR(200),
    created_by NVARCHAR(100),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE programs (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    name NVARCHAR(100) NOT NULL,
    short_name NVARCHAR(30) NOT NULL,
    type NVARCHAR(20) NOT NULL DEFAULT 'LOAN',
    interest_rate DECIMAL(10,4) NOT NULL DEFAULT 0,
    duration_weeks INT NOT NULL DEFAULT 24,
    is_active BIT NOT NULL DEFAULT 1
);

CREATE TABLE loan_accounts (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    member_id INT NOT NULL REFERENCES members(id),
    group_id INT NULL REFERENCES groups(id),
    program_id INT NOT NULL REFERENCES programs(id),
    cycle INT NOT NULL DEFAULT 1,
    disbursed_amount DECIMAL(18,2) NOT NULL,
    service_charge DECIMAL(18,2) NOT NULL DEFAULT 0,
    interest_rate DECIMAL(10,4) NOT NULL,
    disbursed_date DATE NOT NULL,
    installment_amount DECIMAL(18,2) NOT NULL,
    total_installments INT NOT NULL,
    outstanding DECIMAL(18,2) NOT NULL DEFAULT 0,
    overdue_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    status INT NOT NULL DEFAULT 1,
    purpose NVARCHAR(200),
    disbursement_method NVARCHAR(20) NOT NULL DEFAULT 'CHEQUE',
    bank_entity_id INT NULL,
    cheque_number NVARCHAR(50) NULL,
    approval_status NVARCHAR(30) NOT NULL DEFAULT 'DISBURSED',
    recommended_by NVARCHAR(100),
    approved_by NVARCHAR(100),
    approved_at DATETIME,
    approval_note NVARCHAR(500),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE loan_schedule (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    loan_id INT NOT NULL REFERENCES loan_accounts(id),
    installment_no INT NOT NULL,
    due_date DATE NOT NULL,
    installment_amount DECIMAL(18,2) NOT NULL,
    paid_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    status INT NOT NULL DEFAULT 0,
    comments NVARCHAR(500),
    paid_date DATE
);

CREATE TABLE loan_transactions (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    loan_id INT NOT NULL REFERENCES loan_accounts(id),
    trans_date DATE NOT NULL DEFAULT GETDATE(),
    debit DECIMAL(18,2) NOT NULL DEFAULT 0,
    credit DECIMAL(18,2) NOT NULL DEFAULT 0,
    description NVARCHAR(200),
    created_by NVARCHAR(50),
    collection_batch_id INT NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE cheque_register (
    id INT IDENTITY PRIMARY KEY,
    loan_id INT NOT NULL REFERENCES loan_accounts(id),
    bank_entity_id INT NULL,
    cheque_number NVARCHAR(50) NOT NULL,
    cheque_date DATE NOT NULL,
    amount DECIMAL(18,2) NOT NULL,
    status NVARCHAR(20) NOT NULL DEFAULT 'PREPARED',
    prepared_by NVARCHAR(100),
    approved_by NVARCHAR(100),
    issued_by NVARCHAR(100),
    cancelled_by NVARCHAR(100),
    remarks NVARCHAR(500),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE member_documents (
    id INT IDENTITY PRIMARY KEY,
    member_id INT NOT NULL REFERENCES members(id),
    loan_id INT NULL REFERENCES loan_accounts(id),
    doc_type NVARCHAR(50) NOT NULL,
    file_name NVARCHAR(300) NOT NULL,
    original_name NVARCHAR(300),
    uploaded_by NVARCHAR(100),
    notes NVARCHAR(500),
    uploaded_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE message_queue (
    id INT IDENTITY PRIMARY KEY,
    member_id INT NULL REFERENCES members(id),
    phone NVARCHAR(30),
    channel NVARCHAR(20) NOT NULL DEFAULT 'SMS',
    message_type NVARCHAR(30) NOT NULL DEFAULT 'NOTICE',
    message NVARCHAR(1000) NOT NULL,
    status NVARCHAR(20) NOT NULL DEFAULT 'PENDING',
    provider_ref NVARCHAR(100),
    error_message NVARCHAR(500),
    created_by NVARCHAR(100),
    created_at DATETIME NOT NULL DEFAULT GETDATE(),
    sent_at DATETIME NULL
);

CREATE TABLE savings_accounts (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    member_id INT NOT NULL REFERENCES members(id),
    program_id INT NOT NULL REFERENCES programs(id),
    opened_date DATE NOT NULL DEFAULT GETDATE(),
    status INT NOT NULL DEFAULT 1,
    balance DECIMAL(18,2) NOT NULL DEFAULT 0,
    minimum_deposit DECIMAL(18,2) NOT NULL DEFAULT 0
);

CREATE TABLE savings_transactions (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    account_id INT NOT NULL REFERENCES savings_accounts(id),
    trans_date DATE NOT NULL DEFAULT GETDATE(),
    debit DECIMAL(18,2) NOT NULL DEFAULT 0,
    credit DECIMAL(18,2) NOT NULL DEFAULT 0,
    description NVARCHAR(200),
    created_by NVARCHAR(50),
    collection_batch_id INT NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE collection_batches (
    id INT IDENTITY PRIMARY KEY,
    batch_no NVARCHAR(50) NOT NULL UNIQUE,
    group_id INT NOT NULL REFERENCES groups(id),
    collection_date DATE NOT NULL,
    or_number NVARCHAR(50),
    loan_total DECIMAL(18,2) NOT NULL DEFAULT 0,
    savings_total DECIMAL(18,2) NOT NULL DEFAULT 0,
    security_total DECIMAL(18,2) NOT NULL DEFAULT 0,
    group_fund_total DECIMAL(18,2) NOT NULL DEFAULT 0,
    total_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    status NVARCHAR(20) NOT NULL DEFAULT 'POSTED',
    created_by NVARCHAR(100),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE collection_batch_lines (
    id INT IDENTITY PRIMARY KEY,
    batch_id INT NOT NULL REFERENCES collection_batches(id),
    member_id INT NOT NULL REFERENCES members(id),
    loan_id INT NULL REFERENCES loan_accounts(id),
    savings_account_id INT NULL REFERENCES savings_accounts(id),
    line_type NVARCHAR(20) NOT NULL,
    amount DECIMAL(18,2) NOT NULL,
    status NVARCHAR(20) NOT NULL DEFAULT 'POSTED',
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE group_fund_transactions (
    id INT IDENTITY PRIMARY KEY,
    group_id INT NOT NULL REFERENCES groups(id),
    member_id INT NOT NULL REFERENCES members(id),
    loan_id INT NOT NULL REFERENCES loan_accounts(id),
    trans_date DATE NOT NULL,
    amount DECIMAL(18,2) NOT NULL,
    description NVARCHAR(200),
    created_by NVARCHAR(50),
    collection_batch_id INT NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE cash_consolidations (
    id INT IDENTITY PRIMARY KEY,
    consolidation_no NVARCHAR(50) NOT NULL UNIQUE,
    trans_date DATE NOT NULL,
    expected_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    counted_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    variance_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    bank_entity_id INT NULL,
    deposit_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    deposit_slip_no NVARCHAR(80),
    status NVARCHAR(20) NOT NULL DEFAULT 'POSTED',
    notes NVARCHAR(500),
    created_by NVARCHAR(100),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE working_days (
    id INT IDENTITY PRIMARY KEY,
    date DATE NOT NULL UNIQUE,
    status INT NOT NULL DEFAULT 1,
    opened_by NVARCHAR(50),
    closed_by NVARCHAR(50),
    opened_at DATETIME,
    closed_at DATETIME
);

CREATE TABLE holidays (
    id INT IDENTITY PRIMARY KEY,
    date DATE NOT NULL UNIQUE,
    description NVARCHAR(200),
    created_by NVARCHAR(50),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE gl_accounts (
    id INT IDENTITY PRIMARY KEY,
    code NVARCHAR(20) NOT NULL UNIQUE,
    name NVARCHAR(100) NOT NULL,
    type NVARCHAR(20) NOT NULL,
    parent_code NVARCHAR(20),
    is_active BIT NOT NULL DEFAULT 1,
    sort_order INT NOT NULL DEFAULT 0
);

CREATE TABLE journal_entries (
    id INT IDENTITY PRIMARY KEY,
    entry_date DATE NOT NULL,
    reference NVARCHAR(50),
    description NVARCHAR(300),
    created_by NVARCHAR(50),
    reversed_by_entry_id INT NULL,
    reversal_of_entry_id INT NULL,
    reversal_reason NVARCHAR(300) NULL,
    reversed_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE journal_lines (
    id INT IDENTITY PRIMARY KEY,
    entry_id INT NOT NULL REFERENCES journal_entries(id),
    account_id INT NOT NULL REFERENCES gl_accounts(id),
    debit DECIMAL(18,2) NOT NULL DEFAULT 0,
    credit DECIMAL(18,2) NOT NULL DEFAULT 0,
    memo NVARCHAR(200)
);

CREATE TABLE approval_requests (
    id INT IDENTITY PRIMARY KEY,
    action_type NVARCHAR(80) NOT NULL,
    target_type NVARCHAR(50) NULL,
    target_id INT NULL,
    summary NVARCHAR(500) NOT NULL,
    payload_hash NVARCHAR(64) NOT NULL,
    payload NVARCHAR(MAX) NULL,
    status NVARCHAR(20) NOT NULL DEFAULT 'PENDING',
    requested_by NVARCHAR(100) NOT NULL,
    requested_at DATETIME NOT NULL DEFAULT GETDATE(),
    reviewed_by NVARCHAR(100) NULL,
    reviewed_at DATETIME NULL,
    review_note NVARCHAR(500) NULL,
    used_at DATETIME NULL
);

CREATE TABLE accounting_periods (
    id INT IDENTITY PRIMARY KEY,
    period_name NVARCHAR(80) NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    status NVARCHAR(20) NOT NULL DEFAULT 'OPEN',
    locked_by NVARCHAR(100) NULL,
    locked_at DATETIME NULL,
    notes NVARCHAR(500) NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE import_batches (
    id INT IDENTITY PRIMARY KEY,
    source NVARCHAR(50) NOT NULL,
    entity NVARCHAR(50) NOT NULL,
    filename NVARCHAR(260) NULL,
    dry_run BIT NOT NULL DEFAULT 0,
    total_rows INT NOT NULL DEFAULT 0,
    inserted_rows INT NOT NULL DEFAULT 0,
    skipped_rows INT NOT NULL DEFAULT 0,
    error_count INT NOT NULL DEFAULT 0,
    status NVARCHAR(20) NOT NULL DEFAULT 'COMPLETED',
    notes NVARCHAR(MAX) NULL,
    created_by NVARCHAR(100) NULL,
    created_at DATETIME NOT NULL DEFAULT GETDATE(),
    rolled_back_by NVARCHAR(100) NULL,
    rolled_back_at DATETIME NULL,
    rollback_note NVARCHAR(500) NULL
);

ALTER TABLE program_officers ADD source_import_batch_id INT NULL;
ALTER TABLE groups ADD source_import_batch_id INT NULL;
ALTER TABLE members ADD source_import_batch_id INT NULL;
ALTER TABLE loan_accounts ADD source_import_batch_id INT NULL;
ALTER TABLE loan_schedule ADD source_import_batch_id INT NULL;
ALTER TABLE loan_transactions ADD source_import_batch_id INT NULL;
ALTER TABLE savings_accounts ADD source_import_batch_id INT NULL;
ALTER TABLE savings_transactions ADD source_import_batch_id INT NULL;
ALTER TABLE group_fund_transactions ADD source_import_batch_id INT NULL;

CREATE TABLE audit_log (
    id INT IDENTITY PRIMARY KEY,
    company_id INT NOT NULL DEFAULT 1 REFERENCES companies(id),
    username NVARCHAR(50),
    action NVARCHAR(100),
    details NVARCHAR(500),
    created_at DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TRIGGER trg_audit_log_immutable ON audit_log
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    RAISERROR('Audit log is append-only.', 16, 1);
    ROLLBACK TRANSACTION;
END;

CREATE INDEX IX_members_group_status ON members(group_id, status) INCLUDE (name, passbook_no);

CREATE INDEX IX_groups_officer_status ON groups(program_officer_id, status);

CREATE INDEX IX_loan_accounts_member_status ON loan_accounts(member_id, status);

CREATE INDEX IX_loan_accounts_group_status ON loan_accounts(group_id, status);

CREATE INDEX IX_loan_accounts_status_disbursed ON loan_accounts(status, disbursed_date);

CREATE INDEX IX_loan_schedule_loan_due ON loan_schedule(loan_id, due_date);

CREATE INDEX IX_loan_schedule_due_status ON loan_schedule(due_date, status) INCLUDE (installment_amount, paid_amount, loan_id);

CREATE INDEX IX_loan_transactions_loan_date ON loan_transactions(loan_id, trans_date);

CREATE INDEX IX_loan_transactions_date ON loan_transactions(trans_date) INCLUDE (loan_id, credit, debit);

CREATE INDEX IX_savings_accounts_member_status ON savings_accounts(member_id, status);

CREATE INDEX IX_savings_transactions_account_date ON savings_transactions(account_id, trans_date);

CREATE INDEX IX_savings_transactions_date ON savings_transactions(trans_date) INCLUDE (account_id, credit, debit);

CREATE INDEX IX_group_fund_transactions_group_date ON group_fund_transactions(group_id, trans_date);

CREATE INDEX IX_group_fund_transactions_date ON group_fund_transactions(trans_date);

CREATE INDEX IX_journal_entries_date ON journal_entries(entry_date);

CREATE INDEX IX_journal_entries_reference ON journal_entries(reference);

CREATE INDEX IX_journal_lines_entry ON journal_lines(entry_id);

CREATE INDEX IX_journal_lines_account ON journal_lines(account_id);

CREATE INDEX IX_audit_log_created ON audit_log(created_at);

CREATE INDEX IX_approval_requests_status ON approval_requests(status);

CREATE INDEX IX_member_documents_member ON member_documents(member_id);

CREATE INDEX IX_collection_batches_date ON collection_batches(collection_date);

CREATE INDEX IX_working_days_status ON working_days(status);
"""

SEED = [
    ("INSERT INTO gl_accounts(code,name,type,sort_order) VALUES(?,?,?,?)", [
        ('101','Cash at Hand','ASSET',10),
        ('102','Cash at Bank','ASSET',20),
        ('201','Loan Portfolio','ASSET',30),
        ('301','Member Savings','LIABILITY',40),
        ('401','Loan Fund','EQUITY',50),
        ('501','Interest Income','INCOME',60),
        ('601','Operating Expenses','EXPENSE',70),
    ]),
    ("INSERT INTO programs(name,short_name,type,interest_rate,duration_weeks) VALUES(?,?,?,?,?)", [
        ('Small Loan','SL','LOAN',20.00,24),
        ('Small Business Loan','SBL','LOAN',20.00,24),
        ('Member Savings','MS','SAVINGS',0,0),
        ('Security Deposit','SD','SECURITY',0,0),
    ]),
]


def run():
    # Create database
    conn = pyodbc.connect(MASTER, autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sys.databases WHERE name='MFI'")
    if cur.fetchone():
        print("Database MFI already exists — dropping and recreating.")
        cur.execute("ALTER DATABASE MFI SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
        cur.execute("DROP DATABASE MFI")
    cur.execute("CREATE DATABASE MFI")
    conn.close()
    print("Database MFI created.")

    conn = pyodbc.connect(MFI, autocommit=True)
    cur = conn.cursor()

    # Create tables
    for stmt in DDL.strip().split(';\n\n'):
        stmt = stmt.strip()
        if stmt:
            cur.execute(stmt)
    print("Tables created.")

    cur.execute("INSERT INTO companies(company_code,company_name,database_name) VALUES('default','MicroFinance','MFI')")

    # Seed data
    for sql, rows in SEED:
        for row in rows:
            cur.execute(sql, row)
    print("Seed data inserted.")

    # Create admin user
    pw = generate_password_hash('admin123')
    cur.execute(
        "INSERT INTO users(username,password_hash,full_name,role) VALUES(?,?,?,?)",
        ('admin', pw, 'Administrator', 'admin')
    )
    print("Admin user created: admin / admin123")

    conn.close()
    print("\nSetup complete. Run 'python app.py' to start the server.")

if __name__ == '__main__':
    run()
