r"""
Comprehensive dummy data for testing the MFI app.

Run after the database exists:

    .\.venv\Scripts\python.exe seed.py

The script is idempotent for the named seed records. It creates enough data to
test group loans, individual loans, savings, security deposit/cash collateral,
cheques, fees, documents, messages, holidays, overdue, day close, reports, and
member reactivation.
"""

import calendar
import os
from datetime import date, datetime, timedelta

import pyodbc
from werkzeug.security import generate_password_hash

from config import Config


TODAY = date.today()


def connect(database=None, master=False):
    if database or master:
        db = "master" if master else database
        conn_str = (
            f"DRIVER={{{Config.DB_DRIVER}}};SERVER={Config.DB_SERVER};DATABASE={db};"
            "Trusted_Connection=yes;TrustServerCertificate=yes;Encrypt=no;"
        )
    else:
        conn_str = Config.DB_CONNECTION_STRING
    c = pyodbc.connect(conn_str, timeout=30)
    c.autocommit = True
    return c


def scalar(cur, sql, params=()):
    cur.execute(sql, params)
    r = cur.fetchone()
    return r[0] if r else None


def exists(cur, table, col, val):
    return scalar(cur, f"SELECT id FROM {table} WHERE {col}=?", (val,))


def ident(cur, sql, params=()):
    cur.execute(sql, params)
    cur.execute("SELECT ISNULL(CAST(SCOPE_IDENTITY() AS INT), ISNULL(CAST(@@IDENTITY AS INT), 0))")
    r = cur.fetchone()
    return int(r[0]) if r and r[0] is not None else 0


def exec_ignore(cur, sql):
    try:
        cur.execute(sql)
    except Exception as e:
        print(f"  schema skipped: {str(e)[:90]}")


def add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def next_weekday(d, meeting_day):
    delta = (meeting_day - 1) - d.weekday()
    if delta <= 0:
        delta += 7
    return d + timedelta(days=delta)


def ensure_schema(cur):
    """Small safety net for support objects used by the seed."""
    migrations = [
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('users') AND name='officer_id') ALTER TABLE users ADD officer_id INT NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('program_officers') AND name='email') ALTER TABLE program_officers ADD email NVARCHAR(100) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('program_officers') AND name='is_active') ALTER TABLE program_officers ADD is_active BIT NOT NULL DEFAULT 1",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('groups') AND name='meeting_place') ALTER TABLE groups ADD meeting_place NVARCHAR(200) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('groups') AND name='group_fund_balance') ALTER TABLE groups ADD group_fund_balance DECIMAL(18,2) NOT NULL DEFAULT 0",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('members') AND name='photo') ALTER TABLE members ADD photo NVARCHAR(100) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('members') AND name='last_reactivation_date') ALTER TABLE members ADD last_reactivation_date DATE NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('members') AND name='consent_date') ALTER TABLE members ADD consent_date DATE NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('members') AND name='consent_by') ALTER TABLE members ADD consent_by NVARCHAR(100) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('members') AND name='consent_notes') ALTER TABLE members ADD consent_notes NVARCHAR(500) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('members') AND name='dropout_reason') ALTER TABLE members ADD dropout_reason NVARCHAR(200) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('programs') AND name='insurance_rate') ALTER TABLE programs ADD insurance_rate DECIMAL(5,2) NOT NULL DEFAULT 1",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('programs') AND name='service_charge_pct') ALTER TABLE programs ADD service_charge_pct DECIMAL(5,2) NOT NULL DEFAULT 0",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('programs') AND name='max_loan_amount') ALTER TABLE programs ADD max_loan_amount DECIMAL(18,2) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='loan_type') ALTER TABLE loan_accounts ADD loan_type NVARCHAR(10) NOT NULL DEFAULT 'GROUP'",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='repayment_frequency') ALTER TABLE loan_accounts ADD repayment_frequency NVARCHAR(10) NOT NULL DEFAULT 'WEEKLY'",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='group_fund_weekly') ALTER TABLE loan_accounts ADD group_fund_weekly DECIMAL(18,2) NOT NULL DEFAULT 0",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='disbursement_method') ALTER TABLE loan_accounts ADD disbursement_method NVARCHAR(20) NOT NULL DEFAULT 'CHEQUE'",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='bank_entity_id') ALTER TABLE loan_accounts ADD bank_entity_id INT NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='cheque_number') ALTER TABLE loan_accounts ADD cheque_number NVARCHAR(50) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='write_off_date') ALTER TABLE loan_accounts ADD write_off_date DATE NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') AND name='write_off_amount') ALTER TABLE loan_accounts ADD write_off_amount DECIMAL(18,2) NULL",
        "IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('savings_accounts') AND name='minimum_deposit') ALTER TABLE savings_accounts ADD minimum_deposit DECIMAL(18,2) NOT NULL DEFAULT 0",
        """
        IF NOT EXISTS (SELECT 1 FROM sys.objects WHERE object_id=OBJECT_ID('business_entities') AND type='U')
        CREATE TABLE business_entities (
            id INT IDENTITY PRIMARY KEY, name NVARCHAR(200) NOT NULL, entity_type NVARCHAR(30) NOT NULL DEFAULT 'OTHER',
            account_number NVARCHAR(100), account_name NVARCHAR(200), branch NVARCHAR(150), swift_code NVARCHAR(20),
            contact_person NVARCHAR(200), phone NVARCHAR(50), email NVARCHAR(200), address NVARCHAR(500),
            notes NVARCHAR(1000), gl_account_id INT NULL, is_active BIT NOT NULL DEFAULT 1,
            created_by NVARCHAR(100), created_at DATETIME DEFAULT GETDATE()
        )
        """,
        """
        IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name='fee_transactions')
        CREATE TABLE fee_transactions (
            id INT IDENTITY PRIMARY KEY, member_id INT NOT NULL REFERENCES members(id),
            loan_id INT NULL REFERENCES loan_accounts(id), fee_type NVARCHAR(50) NOT NULL,
            amount DECIMAL(18,2) NOT NULL, trans_date DATE NOT NULL, created_by NVARCHAR(50),
            created_at DATETIME NOT NULL DEFAULT GETDATE()
        )
        """,
        """
        IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name='group_fund_transactions')
        CREATE TABLE group_fund_transactions (
            id INT IDENTITY PRIMARY KEY, group_id INT NOT NULL REFERENCES groups(id),
            member_id INT NOT NULL REFERENCES members(id), loan_id INT NOT NULL REFERENCES loan_accounts(id),
            trans_date DATE NOT NULL, amount DECIMAL(18,2) NOT NULL, created_by NVARCHAR(50),
            created_at DATETIME NOT NULL DEFAULT GETDATE()
        )
        """,
        """
        IF NOT EXISTS (SELECT 1 FROM sys.objects WHERE object_id=OBJECT_ID('cheque_register') AND type='U')
        CREATE TABLE cheque_register (
            id INT IDENTITY PRIMARY KEY, loan_id INT NULL REFERENCES loan_accounts(id), bank_entity_id INT NULL,
            cheque_number NVARCHAR(50) NOT NULL, cheque_date DATE NULL, amount DECIMAL(18,2) NOT NULL DEFAULT 0,
            status NVARCHAR(30) NOT NULL DEFAULT 'PREPARED', prepared_by NVARCHAR(100), approved_by NVARCHAR(100),
            issued_by NVARCHAR(100), received_by NVARCHAR(100), cancelled_by NVARCHAR(100),
            remarks NVARCHAR(500), created_at DATETIME NOT NULL DEFAULT GETDATE()
        )
        """,
        """
        IF NOT EXISTS (SELECT 1 FROM sys.objects WHERE object_id=OBJECT_ID('member_documents') AND type='U')
        CREATE TABLE member_documents (
            id INT IDENTITY PRIMARY KEY, member_id INT NOT NULL REFERENCES members(id),
            loan_id INT NULL REFERENCES loan_accounts(id), doc_type NVARCHAR(50) NOT NULL,
            file_name NVARCHAR(255) NOT NULL, original_name NVARCHAR(255), uploaded_by NVARCHAR(100),
            uploaded_at DATETIME NOT NULL DEFAULT GETDATE(), notes NVARCHAR(500)
        )
        """,
        """
        IF NOT EXISTS (SELECT 1 FROM sys.objects WHERE object_id=OBJECT_ID('message_queue') AND type='U')
        CREATE TABLE message_queue (
            id INT IDENTITY PRIMARY KEY, member_id INT NULL REFERENCES members(id), phone NVARCHAR(50),
            channel NVARCHAR(20) NOT NULL DEFAULT 'SMS', message_type NVARCHAR(50) NOT NULL,
            message NVARCHAR(1000) NOT NULL, status NVARCHAR(20) NOT NULL DEFAULT 'PENDING',
            related_ref NVARCHAR(100), created_by NVARCHAR(100), created_at DATETIME NOT NULL DEFAULT GETDATE(),
            sent_at DATETIME NULL
        )
        """,
    ]
    for sql in migrations:
        exec_ignore(cur, sql)


def upsert_user(cur, username, password, full_name, role, officer_id=None):
    uid = exists(cur, "users", "username", username)
    password_hash = generate_password_hash(password)
    if uid:
        cur.execute(
            "UPDATE users SET password_hash=?, full_name=?, role=?, is_active=1, officer_id=? WHERE id=?",
            (password_hash, full_name, role, officer_id, uid),
        )
        return uid
    return ident(
        cur,
        "INSERT INTO users(username,password_hash,full_name,role,is_active,officer_id) VALUES(?,?,?,?,1,?)",
        (username, password_hash, full_name, role, officer_id),
    )


def ensure_gl(cur, code, name, acct_type, sort_order):
    gid = scalar(cur, "SELECT id FROM gl_accounts WHERE code=?", (code,))
    if gid:
        return gid
    return ident(cur, "INSERT INTO gl_accounts(code,name,type,sort_order) VALUES(?,?,?,?)",
                 (code, name, acct_type, sort_order))


def ensure_officer(cur, name, phone, email):
    oid = exists(cur, "program_officers", "name", name)
    if oid:
        cur.execute("UPDATE program_officers SET phone=?, email=?, is_active=1 WHERE id=?", (phone, email, oid))
        return oid
    return ident(cur, "INSERT INTO program_officers(name,phone,email,is_active) VALUES(?,?,?,1)",
                 (name, phone, email))


def ensure_program(cur, name, short, ptype, rate, weeks, insurance=1.0, service=0.0, max_amt=None):
    pid = exists(cur, "programs", "name", name)
    if pid:
        cur.execute("""
            UPDATE programs SET short_name=?, type=?, interest_rate=?, duration_weeks=?,
                insurance_rate=?, service_charge_pct=?, max_loan_amount=?, is_active=1
            WHERE id=?
        """, (short, ptype, rate, weeks, insurance, service, max_amt, pid))
        return pid
    return ident(cur, """
        INSERT INTO programs(name,short_name,type,interest_rate,duration_weeks,
                             insurance_rate,service_charge_pct,max_loan_amount,is_active)
        VALUES(?,?,?,?,?,?,?,?,1)
    """, (name, short, ptype, rate, weeks, insurance, service, max_amt))


def ensure_bank(cur, name, acct_no, branch, gl_id):
    bid = exists(cur, "business_entities", "name", name)
    if bid:
        cur.execute("""
            UPDATE business_entities SET entity_type='BANK', account_number=?, account_name=?,
                branch=?, gl_account_id=?, is_active=1 WHERE id=?
        """, (acct_no, "MFI Operating Account", branch, gl_id, bid))
        return bid
    return ident(cur, """
        INSERT INTO business_entities(name,entity_type,account_number,account_name,branch,
                                      gl_account_id,is_active,created_by)
        VALUES(?,'BANK',?,?,?,?,1,'seed')
    """, (name, acct_no, "MFI Operating Account", branch, gl_id))


def ensure_group(cur, name, officer_id, meeting_day, place):
    gid = exists(cur, "groups", "name", name)
    if gid:
        cur.execute("UPDATE groups SET program_officer_id=?, meeting_day=?, meeting_place=?, status=1 WHERE id=?",
                    (officer_id, meeting_day, place, gid))
        return gid
    return ident(cur, """
        INSERT INTO groups(name,program_officer_id,meeting_day,meeting_place,formation_date,status)
        VALUES(?,?,?,?,?,1)
    """, (name, officer_id, meeting_day, place, add_months(TODAY, -12)))


def ensure_member(cur, national_id, group_id, passbook_no, name, sex="Female", status=1,
                  admission_days=180, phone=None, dropout_reason=None, last_reactivation=None):
    mid = exists(cur, "members", "national_id", national_id)
    admission = TODAY - timedelta(days=admission_days)
    if mid:
        cur.execute("""
            UPDATE members SET group_id=?, passbook_no=?, name=?, sex=?, phone=?, status=?,
                admission_date=?, dropout_reason=?, consent_date=?, consent_by=?, consent_notes=?,
                last_reactivation_date=?
            WHERE id=?
        """, (group_id, passbook_no, name, sex, phone, status, admission, dropout_reason,
              admission, "seed", "Seed consent record", last_reactivation, mid))
        return mid
    return ident(cur, """
        INSERT INTO members(group_id,passbook_no,name,father_name,national_id,date_of_birth,sex,
                            marital_status,profession,phone,address,admission_date,status,
                            dropout_reason,consent_date,consent_by,consent_notes,last_reactivation_date)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (group_id, passbook_no, name, "Seed Parent", national_id, "1988-01-15", sex,
          "Married" if sex == "Female" else "Single", "Trader", phone or "0240000000",
          "Seed Location", admission, status, dropout_reason, admission, "seed",
          "Seed consent record", last_reactivation))


def ensure_account(cur, member_id, program_id, opened_date, balance=0, minimum=0):
    aid = scalar(cur, "SELECT id FROM savings_accounts WHERE member_id=? AND program_id=?",
                 (member_id, program_id))
    if aid:
        cur.execute("UPDATE savings_accounts SET opened_date=?, balance=?, minimum_deposit=?, status=1 WHERE id=?",
                    (opened_date, balance, minimum, aid))
        return aid
    aid = ident(cur, """
        INSERT INTO savings_accounts(member_id,program_id,opened_date,balance,minimum_deposit,status)
        VALUES(?,?,?,?,?,1)
    """, (member_id, program_id, opened_date, balance, minimum))
    if balance:
        ident(cur, """
            INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by)
            VALUES(?,?,?,'Opening balance - seed','seed')
        """, (aid, opened_date, balance))
    return aid


def ensure_fee(cur, member_id, fee_type, amount, trans_date, loan_id=None):
    existing = scalar(cur, """
        SELECT id FROM fee_transactions
        WHERE member_id=? AND ISNULL(loan_id,0)=ISNULL(?,0) AND fee_type=?
    """, (member_id, loan_id, fee_type))
    if existing:
        cur.execute("UPDATE fee_transactions SET amount=?, trans_date=?, created_by='seed' WHERE id=?",
                    (amount, trans_date, existing))
        return existing
    return ident(cur, """
        INSERT INTO fee_transactions(member_id,loan_id,fee_type,amount,trans_date,created_by)
        VALUES(?,?,?,?,?,'seed')
    """, (member_id, loan_id, fee_type, amount, trans_date))


def clear_seed_loan(cur, purpose):
    for lid in [r[0] for r in cur.execute("SELECT id FROM loan_accounts WHERE purpose=?", (purpose,)).fetchall()]:
        cur.execute("DELETE FROM group_fund_transactions WHERE loan_id=?", (lid,))
        cur.execute("DELETE FROM cheque_register WHERE loan_id=?", (lid,))
        cur.execute("DELETE FROM fee_transactions WHERE loan_id=?", (lid,))
        cur.execute("DELETE FROM loan_transactions WHERE loan_id=?", (lid,))
        cur.execute("DELETE FROM loan_schedule WHERE loan_id=?", (lid,))
        cur.execute("DELETE FROM member_documents WHERE loan_id=?", (lid,))
        cur.execute("DELETE FROM loan_accounts WHERE id=?", (lid,))


def create_loan(cur, *, member_id, group_id, program_id, amount, rate, disbursed_date,
                installments, loan_type, frequency, purpose, bank_id=None, cheque_number=None,
                disbursement_method="CHEQUE", paid_count=0, partial=False, overdue_unpaid=0,
                status=1, writeoff=False):
    clear_seed_loan(cur, purpose)
    total_repay = round(amount + amount * rate / 100, 2)
    inst = round(total_repay / installments, 2)
    group_fund_weekly = round(inst * 0.05, 2) if loan_type == "GROUP" else 0
    outstanding = total_repay
    lid = ident(cur, """
        INSERT INTO loan_accounts(member_id,group_id,program_id,cycle,disbursed_amount,service_charge,
          interest_rate,disbursed_date,installment_amount,total_installments,outstanding,overdue_amount,
          status,purpose,loan_type,repayment_frequency,cheque_number,disbursement_method,bank_entity_id,
          group_fund_weekly,approval_status,recommended_by,approved_by,approved_at,approval_note)
        VALUES(?,?,?,1,?,0,?,?,?,?,?,0,?,?,?,?,?,?,?,?,'DISBURSED','seed','seed',GETDATE(),'Seed approved')
    """, (member_id, group_id, program_id, amount, rate, disbursed_date, inst, installments,
          total_repay, status, purpose, loan_type, frequency, cheque_number, disbursement_method,
          bank_id, group_fund_weekly))
    ident(cur, "INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,'Seed disbursement','seed')",
          (lid, disbursed_date, amount))

    if loan_type == "GROUP":
        first_due = next_weekday(disbursed_date, 1 if group_id else 1) + timedelta(weeks=1)
    else:
        first_due = add_months(disbursed_date, 1) if frequency == "MONTHLY" else disbursed_date + timedelta(weeks=1)

    due = first_due
    paid_total = 0.0
    overdue_amount = 0.0
    for n in range(1, installments + 1):
        amt = inst if n < installments else round(total_repay - inst * (installments - 1), 2)
        paid = 0.0
        sched_status = 0
        paid_date = None
        if n <= paid_count:
            paid = amt
            sched_status = 1
            paid_date = due
            paid_total += paid
            ident(cur, "INSERT INTO loan_transactions(loan_id,trans_date,credit,description,created_by) VALUES(?,?,?,'Seed repayment','seed')",
                  (lid, paid_date, paid))
        elif partial and n == paid_count + 1:
            paid = round(amt / 2, 2)
            sched_status = 2
            paid_date = due + timedelta(days=2)
            paid_total += paid
            ident(cur, "INSERT INTO loan_transactions(loan_id,trans_date,credit,description,created_by) VALUES(?,?,?,'Seed partial repayment','seed')",
                  (lid, paid_date, paid))
        if due < TODAY and sched_status != 1:
            overdue_amount += (amt - paid)
        ident(cur, """
            INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount,paid_amount,status,paid_date,comments)
            VALUES(?,?,?,?,?,?,?,?)
        """, (lid, n, due, amt, paid, sched_status, paid_date,
              "Seed overdue comment" if overdue_unpaid and due < TODAY else None))
        due = add_months(due, 1) if frequency == "MONTHLY" else due + timedelta(weeks=1)

    if overdue_unpaid:
        overdue_amount = max(overdue_amount, overdue_unpaid)
    outstanding = max(0.0, total_repay - paid_total)
    if writeoff:
        status = 3
        cur.execute("UPDATE loan_accounts SET write_off_date=?, write_off_amount=? WHERE id=?",
                    (TODAY - timedelta(days=10), outstanding, lid))
    elif outstanding <= 0:
        status = 2
    cur.execute("UPDATE loan_accounts SET outstanding=?, overdue_amount=?, status=? WHERE id=?",
                (outstanding, overdue_amount, status, lid))
    return lid, inst


def seed():
    con = connect()
    cur = con.cursor()
    print("Seeding comprehensive MFI dummy data...")
    ensure_schema(cur)

    cash_gl = ensure_gl(cur, "1001", "Cash on Hand", "ASSET", 100)
    bank_gl = ensure_gl(cur, "1002", "Cash at Bank - Current Account", "ASSET", 110)
    ensure_gl(cur, "1101", "Group Loans Receivable", "ASSET", 200)
    ensure_gl(cur, "1102", "Individual Loans Receivable", "ASSET", 210)
    ensure_gl(cur, "2001", "Member Voluntary Savings", "LIABILITY", 500)
    ensure_gl(cur, "2002", "Compulsory Savings (Security Deposits)", "LIABILITY", 510)
    ensure_gl(cur, "2003", "Group Fund", "LIABILITY", 520)
    ensure_gl(cur, "4001", "Interest Income - Group Loans", "INCOME", 900)
    ensure_gl(cur, "4002", "Interest Income - Individual Loans", "INCOME", 910)
    ensure_gl(cur, "4103", "Passbook Fees", "INCOME", 1020)
    ensure_gl(cur, "4104", "Admission / Registration Fees", "INCOME", 1030)
    ensure_gl(cur, "4105", "Insurance Premium Income", "INCOME", 1040)
    print("  chart of accounts ready")

    amina = ensure_officer(cur, "Amina Mensah", "0241001001", "amina@example.test")
    kwame = ensure_officer(cur, "Kwame Boateng", "0241001002", "kwame@example.test")
    upsert_user(cur, "admin", "admin123", "System Administrator", "admin")
    upsert_user(cur, "manager", "manager123", "Branch Manager", "manager")
    upsert_user(cur, "officer1", "officer123", "Amina Mensah", "officer", amina)
    upsert_user(cur, "officer2", "officer123", "Kwame Boateng", "officer", kwame)
    print("  users/officers ready")

    group_prog = ensure_program(cur, "Seed Group Loan - 6 Months", "SGL6", "LOAN", 20, 26, 1, 0, 20000)
    ind_prog = ensure_program(cur, "Seed Individual Loan", "SIL", "LOAN", 18, 26, 1, 0, 50000)
    sav_prog = ensure_program(cur, "Seed Regular Savings", "SAV", "SAVINGS", 0, 0)
    sec_prog = ensure_program(cur, "Seed Security Deposit", "SEC", "SECURITY", 0, 0)
    print("  programs ready")

    bank1 = ensure_bank(cur, "GCB Bank - Seed Branch", "0123456789", "Kumasi", bank_gl)
    bank2 = ensure_bank(cur, "ADB Bank - Seed Branch", "9876543210", "Accra", bank_gl)
    print("  banks ready")

    g1 = ensure_group(cur, "Seed Monday Market Group", amina, 1, "Central Market Shed")
    g2 = ensure_group(cur, "Seed Wednesday Traders Group", kwame, 3, "Assembly Hall")
    print("  groups ready")

    members = {
        "G001": ensure_member(cur, "SEED-G001", g1, 101, "Akosua Adjei", phone="0242000001"),
        "G002": ensure_member(cur, "SEED-G002", g1, 102, "Efua Owusu", phone="0242000002"),
        "G003": ensure_member(cur, "SEED-G003", g1, 103, "Ama Serwaa", phone="0242000003"),
        "G004": ensure_member(cur, "SEED-G004", g1, 104, "Abena Mensima", phone="0242000004", admission_days=5),
        "G005": ensure_member(cur, "SEED-G005", g1, 105, "Mansa Yeboah", phone="0242000005", status=0,
                              dropout_reason="Travelled out of area"),
        "G006": ensure_member(cur, "SEED-G006", g2, 201, "Esi Appiah", phone="0243000001"),
        "G007": ensure_member(cur, "SEED-G007", g2, 202, "Adjoa Darko", phone="0243000002"),
        "G008": ensure_member(cur, "SEED-G008", g2, 203, "Yaa Asantewaa", phone="0243000003",
                              last_reactivation=TODAY - timedelta(days=3)),
        "I001": ensure_member(cur, "SEED-I001", None, 9001, "Kofi Mensah", sex="Male", phone="0201000001"),
        "I002": ensure_member(cur, "SEED-I002", None, 9002, "Linda Osei", phone="0201000002"),
        "I003": ensure_member(cur, "SEED-I003", None, 9003, "Samuel Tetteh", sex="Male", phone="0201000003"),
    }
    cur.execute("""
        IF NOT EXISTS (SELECT 1 FROM member_status_history WHERE member_id=? AND reason='Seed reactivation test')
        INSERT INTO member_status_history(member_id,old_status,new_status,action_date,group_from,group_to,reason,created_by)
        VALUES(?,0,1,?,?,?,'Seed reactivation test','seed')
    """, (members["G008"], members["G008"], TODAY - timedelta(days=3), g2, g2))
    print("  members ready")

    opened = add_months(TODAY, -6)
    for key, mid in members.items():
        ensure_fee(cur, mid, "PASSBOOK", 20, opened)
        ensure_fee(cur, mid, "ADMISSION", 50, opened)
        ensure_account(cur, mid, sav_prog, opened, balance=200 + (mid % 5) * 75, minimum=10)
        ensure_account(cur, mid, sec_prog, opened, balance=0, minimum=0)
    print("  fees and savings ready")

    disb = TODAY - timedelta(weeks=12)
    loan1, inst1 = create_loan(
        cur, member_id=members["G001"], group_id=g1, program_id=group_prog, amount=5000, rate=20,
        disbursed_date=disb, installments=26, loan_type="GROUP", frequency="WEEKLY",
        purpose="SEED: active group cheque loan", bank_id=bank1, cheque_number="SEED-CHQ-1001",
        paid_count=8, partial=True,
    )
    loan2, inst2 = create_loan(
        cur, member_id=members["G002"], group_id=g1, program_id=group_prog, amount=4500, rate=20,
        disbursed_date=disb - timedelta(weeks=8), installments=26, loan_type="GROUP", frequency="WEEKLY",
        purpose="SEED: overdue solidarity test loan", bank_id=bank1, cheque_number="SEED-CHQ-1002",
        paid_count=3, overdue_unpaid=900,
    )
    loan3, inst3 = create_loan(
        cur, member_id=members["G006"], group_id=g2, program_id=group_prog, amount=6000, rate=20,
        disbursed_date=disb, installments=26, loan_type="GROUP", frequency="WEEKLY",
        purpose="SEED: group cash disbursement loan", disbursement_method="CASH",
        paid_count=9,
    )
    loan4, inst4 = create_loan(
        cur, member_id=members["I001"], group_id=None, program_id=ind_prog, amount=8000, rate=18,
        disbursed_date=add_months(TODAY, -4), installments=26, loan_type="INDIVIDUAL",
        frequency="WEEKLY", purpose="SEED: individual weekly loan",
        bank_id=bank2, cheque_number="SEED-CHQ-2001", paid_count=12,
    )
    loan5, inst5 = create_loan(
        cur, member_id=members["I002"], group_id=None, program_id=ind_prog, amount=9000, rate=18,
        disbursed_date=add_months(TODAY, -7), installments=6, loan_type="INDIVIDUAL",
        frequency="MONTHLY", purpose="SEED: individual monthly loan",
        disbursement_method="CASH", paid_count=6, status=2,
    )
    loan6, inst6 = create_loan(
        cur, member_id=members["I003"], group_id=None, program_id=ind_prog, amount=3000, rate=18,
        disbursed_date=add_months(TODAY, -8), installments=12, loan_type="INDIVIDUAL",
        frequency="WEEKLY", purpose="SEED: written off loan", disbursement_method="CASH",
        paid_count=2, overdue_unpaid=2500, writeoff=True,
    )
    print("  loans and schedules ready")

    for mid, loan, amount in [
        (members["G001"], loan1, 500),
        (members["G002"], loan2, 450),
        (members["G006"], loan3, 600),
        (members["I001"], loan4, 800),
    ]:
        sec_aid = scalar(cur, "SELECT id FROM savings_accounts WHERE member_id=? AND program_id=?", (mid, sec_prog))
        if sec_aid:
            cur.execute("UPDATE savings_accounts SET balance=?, minimum_deposit=0 WHERE id=?", (amount, sec_aid))
            if not scalar(cur, "SELECT id FROM savings_transactions WHERE account_id=? AND description='Seed security deposit'", (sec_aid,)):
                ident(cur, """
                    INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by)
                    VALUES(?,?,?,'Seed security deposit','seed')
                """, (sec_aid, opened, amount))
        ensure_fee(cur, mid, "LOAN_INSURANCE", round(amount * 0.01, 2), disb, loan)
    print("  security deposits and insurance fees ready")

    for loan, bank, chq, amount, status in [
        (loan1, bank1, "SEED-CHQ-1001", 5000, "ISSUED"),
        (loan2, bank1, "SEED-CHQ-1002", 4500, "APPROVED"),
        (loan4, bank2, "SEED-CHQ-2001", 8000, "PREPARED"),
    ]:
        cid = scalar(cur, "SELECT id FROM cheque_register WHERE loan_id=?", (loan,))
        if cid:
            cur.execute("UPDATE cheque_register SET status=?, remarks='Seed cheque test' WHERE id=?", (status, cid))
        else:
            ident(cur, """
                INSERT INTO cheque_register(loan_id,bank_entity_id,cheque_number,cheque_date,amount,status,
                                            prepared_by,approved_by,issued_by,remarks)
                VALUES(?,?,?,?,?,?,?,?,?,'Seed cheque test')
            """, (loan, bank, chq, disb, amount, status, "seed", "seed" if status in ("APPROVED", "ISSUED") else None,
                  "seed" if status == "ISSUED" else None))
    print("  cheque register ready")

    # Group fund contributions for collection/report testing
    for loan, mid, group, amt in [(loan1, members["G001"], g1, 30), (loan2, members["G002"], g1, 25), (loan3, members["G006"], g2, 35)]:
        if not scalar(cur, "SELECT id FROM group_fund_transactions WHERE loan_id=? AND trans_date=?", (loan, TODAY - timedelta(days=7))):
            ident(cur, """
                INSERT INTO group_fund_transactions(group_id,member_id,loan_id,trans_date,amount,created_by)
                VALUES(?,?,?,?,?,'seed')
            """, (group, mid, loan, TODAY - timedelta(days=7), amt))
    cur.execute("UPDATE groups SET group_fund_balance=(SELECT ISNULL(SUM(amount),0) FROM group_fund_transactions WHERE group_id=groups.id)")
    print("  group fund transactions ready")

    doc_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "member_documents", str(members["G001"]))
    os.makedirs(doc_dir, exist_ok=True)
    doc_file = os.path.join(doc_dir, "seed_document.txt")
    if not os.path.exists(doc_file):
        with open(doc_file, "w", encoding="utf-8") as f:
            f.write("Seed document for member document upload testing.\n")
    if not scalar(cur, "SELECT id FROM member_documents WHERE member_id=? AND original_name='seed_document.txt'", (members["G001"],)):
        ident(cur, """
            INSERT INTO member_documents(member_id,loan_id,doc_type,file_name,original_name,uploaded_by,notes)
            VALUES(?,?,?,?,?,'seed','Seed uploaded document')
        """, (members["G001"], loan1, "LOAN_APPLICATION",
              f"member_documents/{members['G001']}/seed_document.txt", "seed_document.txt"))
    print("  member document ready")

    if not scalar(cur, "SELECT id FROM message_queue WHERE member_id=? AND message LIKE 'Seed reminder%'", (members["G002"],)):
        ident(cur, """
            INSERT INTO message_queue(member_id,phone,channel,message_type,message,status,created_by)
            VALUES(?,?,?,?,?,'PENDING','seed')
        """, (members["G002"], "0242000002", "SMS", "REMINDER", "Seed reminder: meeting and repayment due."))
    if not scalar(cur, "SELECT id FROM message_queue WHERE member_id=? AND message LIKE 'Seed receipt%'", (members["G001"],)):
        ident(cur, """
            INSERT INTO message_queue(member_id,phone,channel,message_type,message,status,created_by,sent_at)
            VALUES(?,?,?,?,?,'SENT','seed',GETDATE())
        """, (members["G001"], "0242000001", "WHATSAPP", "RECEIPT", "Seed receipt: payment received."))
    print("  message queue ready")

    if not scalar(cur, "SELECT id FROM working_days WHERE date=?", (TODAY,)):
        ident(cur, "INSERT INTO working_days(date,status,opened_by,opened_at) VALUES(?,1,'seed',GETDATE())", (TODAY,))
    hday = next_weekday(TODAY, 1)
    if not scalar(cur, "SELECT id FROM holidays WHERE date=?", (hday,)):
        ident(cur, "INSERT INTO holidays(date,description,created_by) VALUES(?,?,?)",
              (hday, "Seed holiday on meeting day", "seed"))
    print("  working day and holiday ready")

    con.close()
    print("\nSeed complete.")
    print("Login accounts:")
    print("  admin    / admin123")
    print("  manager  / manager123")
    print("  officer1 / officer123")
    print("  officer2 / officer123")
    print("\nUseful test records:")
    print("  Group: Seed Monday Market Group")
    print("  Group: Seed Wednesday Traders Group")
    print("  Member PB 101: active group cheque loan")
    print("  Member PB 102: overdue solidarity test")
    print("  Member PB 104: admitted less than two weeks ago")
    print("  Member PB 9001: individual weekly loan")
    print("  Member PB 9002: closed individual monthly loan")
    print("  Member PB 9003: written-off loan history")


if __name__ == "__main__":
    seed()
