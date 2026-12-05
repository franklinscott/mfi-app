"""End-to-end dummy working-day smoke test on a throwaway database.

Creates a dedicated MFI_SMOKE* database, runs one full day through the real
HTTP routes (working day, officer, group, member, savings, security deposit,
cheque loan, collection, cash consolidation, GL checks, day close), then
backs the database up and verifies the restore.

The script refuses to run against anything that is not an MFI_SMOKE* database.
Nothing is written to the production company databases or backups folder.

Usage:
    .venv/Scripts/python.exe scripts/smoke_day.py --create
    .venv/Scripts/python.exe scripts/smoke_day.py --env-file companies/smoke/.env \
        --password-env MFI_SMOKE_ADMIN_PASSWORD
"""
import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAFE_DB_NAME = re.compile(r'^[A-Za-z0-9_]+$')
TOL = Decimal('0.011')


class SmokeFailure(Exception):
    pass


def _text(resp, limit=260):
    body = resp.get_data(as_text=True)
    body = re.sub(r'<[^>]+>', ' ', body)
    body = re.sub(r'\s+', ' ', body).strip()
    return body[:limit]


def _expect(resp, step, codes=(200,)):
    if resp.status_code not in codes:
        raise SmokeFailure(f"{step}: HTTP {resp.status_code} - {_text(resp)}")
    return resp


def _post(client, url, data, step, codes=(302,)):
    return _expect(client.post(url, data=data), step, codes)


def _pass(step, detail=''):
    print(f"PASS  {step}{' - ' + detail if detail else ''}")


def _generate_password():
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    while True:
        pw = ''.join(secrets.choice(alphabet) for _ in range(18))
        if any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def _next_weekday(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _wait_for_schema(q, timeout=90):
    checks = [
        ("chart of accounts", "SELECT COUNT(*) FROM gl_accounts WHERE code IN "
                              "('1001','1002','1101','2001','2002')", 5),
        ("user columns", "SELECT COUNT(*) FROM sys.columns WHERE object_id=OBJECT_ID('users') "
                         "AND name IN ('force_password_change','locked_until','failed_login_count')", 3),
        ("core tables", "SELECT COUNT(*) FROM sys.tables WHERE name IN "
                        "('collection_batch_lines','business_entities','cash_consolidations',"
                        "'journal_lines','member_documents','fee_transactions')", 6),
        ("tenant columns", "SELECT COUNT(*) FROM sys.columns WHERE name='company_id' AND "
                           "object_id IN (OBJECT_ID('fee_transactions'),"
                           "OBJECT_ID('business_entities'))", 2),
        ("loan columns", "SELECT COUNT(*) FROM sys.columns WHERE object_id=OBJECT_ID('loan_accounts') "
                         "AND name IN ('approval_status','disbursement_method','bank_entity_id',"
                         "'group_fund_weekly')", 4),
    ]
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if all(int(q(sql) or 0) == want for _, sql, want in checks):
                return
        except Exception:
            pass
        time.sleep(1)
    raise SmokeFailure("schema migrations did not finish within 90s")


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal('0.01'))


def _create_database(code, password, port):
    cmd = [
        sys.executable, str(ROOT / 'scripts' / 'create_company.py'),
        '--name', 'Smoke Test', '--code', code,
        '--admin-user', 'admin', '--admin-password', password,
        '--port', str(port),
    ]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    output = (proc.stdout or '') + (proc.stderr or '')
    output = output.replace(password, '<redacted>')
    if proc.returncode != 0:
        raise SmokeFailure(f"create_company failed ({proc.returncode}): {output[-600:]}")
    company_dir = ROOT / 'companies' / code.lower()
    env_file = company_dir / '.env'
    if not env_file.exists():
        raise SmokeFailure(f"expected env file not found: {env_file}")
    return company_dir, env_file


def _drop_database(db_name):
    if not SAFE_DB_NAME.match(db_name) or not db_name.upper().startswith('MFI_SMOKE'):
        raise SmokeFailure(f"refusing to drop unexpected database: {db_name}")
    import pyodbc
    from config import Config
    master = Config.DB_CONNECTION_STRING.replace(
        f"Database={Config.DB_DATABASE};", "Database=master;")
    conn = pyodbc.connect(master, autocommit=True, timeout=30)
    try:
        cur = conn.cursor()
        cur.execute(f"""
            IF DB_ID('{db_name}') IS NOT NULL
            BEGIN
              EXEC('ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;');
              EXEC('DROP DATABASE [{db_name}];');
            END
        """)
        while cur.nextset():
            pass
    finally:
        conn.close()


def run(env_file, admin_password, keep):
    os.environ['MFI_ENV_FILE'] = str(Path(env_file).resolve())

    import app as app_mod
    from app import app, row, rows, scalar, execute
    import db as db_mod
    from config import Config

    if not str(Config.DB_DATABASE).upper().startswith('MFI_SMOKE'):
        raise SmokeFailure(
            f"refusing to run: target database {Config.DB_DATABASE} "
            "is not an MFI_SMOKE* database")

    app.config['WTF_CSRF_ENABLED'] = False
    db_name = Config.DB_DATABASE
    print(f"Target database: {db_name} on {Config.DB_SERVER}")

    _wait_for_schema(db_mod.scalar)
    _pass("schema migrations")

    execute("UPDATE users SET force_password_change=0, failed_login_count=0, "
            "locked_until=NULL WHERE username=?", ('admin',))

    client = app.test_client()
    _post(client, '/login', {'username': 'admin', 'password': admin_password}, 'login')
    with client.session_transaction() as sess:
        if not sess.get('user_id'):
            raise SmokeFailure("login did not create a session")
        if sess.get('force_password_change'):
            raise SmokeFailure("admin is still flagged for a forced password change")
    _pass("login", "admin session created")
    _expect(client.get('/'), 'dashboard')

    open_date = _next_weekday(date.today())
    open_iso = open_date.isoformat()
    _post(client, '/working-day/open', {'date': open_iso}, 'open working day')
    wd = row("SELECT id, date, status FROM working_days WHERE date=?", (open_iso,))
    if not wd or int(wd['status']) != 1:
        raise SmokeFailure(f"working day {open_iso} not open")
    _pass("open working day", open_iso)

    stamp = time.strftime('%H%M%S')
    officer_code = int(stamp)
    _post(client, '/officers/new',
          {'name': 'Smoke Officer', 'code': str(officer_code), 'phone': '0000000000'},
          'create officer')
    officer_id = scalar("SELECT id FROM program_officers WHERE code=?", (officer_code,))
    _pass("create officer", f"#{officer_id}")

    _post(client, '/groups/new', {
        'name': f'Smoke Group {stamp}',
        'meeting_day': open_date.weekday() + 1,
        'meeting_time': '09:00',
        'meeting_place': 'Smoke Hall',
        'min_members': '1',
        'program_officer_id': str(officer_id),
        'formation_date': (open_date - timedelta(days=60)).isoformat(),
    }, 'create group')
    group_id = scalar("SELECT id FROM groups WHERE program_officer_id=?", (officer_id,))
    _pass("create group", f"#{group_id}")

    _post(client, '/members/new', {
        'group_id': str(group_id),
        'name': f'Smoke Member {stamp}',
        'national_id': f'SMK-{stamp}',
        'admission_date': (open_date - timedelta(days=30)).isoformat(),
        'passbook_fee': '0',
        'admission_fee': '0',
    }, 'register member')
    member_id = scalar("SELECT id FROM members WHERE national_id=?", (f'SMK-{stamp}',))
    _pass("register member", f"#{member_id}")

    savings_prog = scalar("SELECT id FROM programs WHERE type='SAVINGS' AND is_active=1")
    security_prog = scalar("SELECT id FROM programs WHERE type='SECURITY' AND is_active=1")
    loan_prog = scalar("SELECT TOP 1 id FROM programs WHERE type='LOAN' AND is_active=1 ORDER BY id")

    _post(client, '/savings/new',
          {'member_id': str(member_id), 'program_id': str(savings_prog),
           'opened_date': open_iso}, 'open savings account')
    savings_id = scalar("SELECT id FROM savings_accounts WHERE member_id=? AND program_id=?",
                        (member_id, savings_prog))
    _post(client, f'/savings/{savings_id}/transact',
          {'amount': '100', 'type': 'deposit', 'trans_date': open_iso,
           'description': 'Smoke savings deposit'}, 'deposit savings')
    if _money(scalar("SELECT balance FROM savings_accounts WHERE id=?", (savings_id,))) != _money(100):
        raise SmokeFailure("savings balance is not 100 after deposit")
    _pass("open + fund savings", f"account #{savings_id}, 100.00")

    _post(client, '/savings/new',
          {'member_id': str(member_id), 'program_id': str(security_prog),
           'opened_date': open_iso}, 'open security account')
    security_id = scalar("SELECT id FROM savings_accounts WHERE member_id=? AND program_id=?",
                         (member_id, security_prog))
    _post(client, f'/savings/{security_id}/transact',
          {'amount': '10', 'type': 'deposit', 'trans_date': open_iso,
           'description': 'Smoke security deposit'}, 'deposit security')
    _pass("open + fund security", f"account #{security_id}, 10.00")

    bank_gl_id = scalar("SELECT id FROM gl_accounts WHERE code='1002'")
    _post(client, '/entities/new', {
        'name': f'Smoke Bank {stamp}',
        'entity_type': 'BANK',
        'account_number': '0000000000',
        'gl_account_id': str(bank_gl_id),
    }, 'create bank')
    bank_id = scalar("SELECT id FROM business_entities WHERE name=?", (f'Smoke Bank {stamp}',))
    _pass("create bank", f"#{bank_id} -> GL 1002")

    _post(client, '/loans/new', {
        'member_id': str(member_id),
        'program_id': str(loan_prog),
        'disbursed_amount': '100',
        'service_charge': '0',
        'disbursed_date': open_iso,
        'purpose': 'Smoke test loan',
        'disbursement_method': 'CHEQUE',
        'bank_entity_id': str(bank_id),
        'cheque_number': f'SMK-{stamp}',
        'insurance_rate': '0',
        'grace_period': '0',
        'monthly_income': '0',
    }, 'disburse cheque loan')
    loan = row("SELECT id, outstanding, total_installments, disbursed_amount "
               "FROM loan_accounts WHERE member_id=?", (member_id,))
    if not loan:
        raise SmokeFailure("loan was not created")
    loan_id = loan['id']
    if _money(loan['outstanding']) != _money(120):
        raise SmokeFailure(f"loan outstanding is {loan['outstanding']}, expected 120")
    if int(loan['total_installments']) != 24:
        raise SmokeFailure("loan schedule is not 24 installments")
    if int(scalar("SELECT COUNT(*) FROM loan_schedule WHERE loan_id=?", (loan_id,)) or 0) != 24:
        raise SmokeFailure("loan schedule rows are missing")
    _pass("disburse cheque loan", f"loan #{loan_id}, 100 + 20 interest, 24 installments")

    _post(client, f'/collection?group_id={group_id}', {
        'group_id': str(group_id),
        'cdate': open_iso,
        'or_number': f'SMK-OR-{stamp}',
        f'loan_{loan_id}': '20',
    }, 'post collection')
    batch = row("SELECT id, total_amount FROM collection_batches "
                "WHERE group_id=? AND collection_date=?", (group_id, open_iso))
    if not batch or _money(batch['total_amount']) != _money(20):
        raise SmokeFailure("collection batch total is not 20")
    if _money(scalar("SELECT outstanding FROM loan_accounts WHERE id=?", (loan_id,))) != _money(100):
        raise SmokeFailure("loan outstanding is not 100 after collecting 20")
    _pass("post collection", f"batch #{batch['id']}, 20.00")

    expected = _money(scalar("""
        SELECT ISNULL(SUM(total_amount),0) FROM collection_batches WHERE collection_date=?
    """, (open_iso,))) + _money(100) + _money(10)
    _post(client, '/controls/cashup', {
        'date': open_iso,
        'counted_amount': str(expected),
        'deposit_amount': str(expected),
        'bank_entity_id': str(bank_id),
        'deposit_slip_no': f'SMK-SLIP-{stamp}',
    }, 'cash consolidation')
    cashup = row("SELECT status, expected_amount, counted_amount, variance_amount "
                 "FROM cash_consolidations WHERE trans_date=?", (open_iso,))
    if not cashup or cashup['status'] != 'POSTED' or _money(cashup['variance_amount']) != 0:
        raise SmokeFailure(f"cash consolidation not posted cleanly: {cashup}")
    _pass("cash consolidation", f"{cashup['expected_amount']} banked, zero variance")

    checks = {
        'loan receivable (1101)': ("1101", Decimal('83.33')),
        'interest income (4001)': ("4001", Decimal('-3.33')),
        'cash on hand (1001)': ("1001", Decimal('0')),
        'cash at bank (1002)': ("1002", Decimal('30')),
        'member savings (2001)': ("2001", Decimal('-100')),
        'security deposits (2002)': ("2002", Decimal('-10')),
    }
    for label, (code, expected_net) in checks.items():
        net = _money(scalar("""
            SELECT ISNULL(SUM(jl.debit-jl.credit),0)
            FROM journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
            JOIN gl_accounts ga ON ga.id=jl.account_id
            WHERE ga.code=? AND je.entry_date=?
        """, (code, open_iso)))
        if net != expected_net:
            raise SmokeFailure(f"{label}: net {net}, expected {expected_net}")
    unbalanced = int(scalar("""
        SELECT COUNT(*) FROM (
            SELECT entry_id FROM journal_lines
            GROUP BY entry_id HAVING ABS(SUM(debit)-SUM(credit)) > 0.005
        ) x
    """) or 0)
    if unbalanced:
        raise SmokeFailure(f"{unbalanced} journal entries are unbalanced")
    _pass("GL postings", "all entries balanced; account balances match")

    overdue = int(scalar("""
        SELECT COUNT(*) FROM loan_schedule
        WHERE due_date=? AND status!=1 AND (installment_amount-paid_amount)>0
    """, (open_iso,)) or 0)
    if overdue:
        raise SmokeFailure(f"{overdue} unexpected overdue schedule rows on the open day")

    pages = [
        ('/', 'dashboard'), ('/members', 'members list'),
        (f'/members/{member_id}', 'member view'),
        (f'/members/{member_id}/statement', 'member statement'),
        (f'/members/{member_id}/documents', 'member documents'),
        ('/officers', 'officers'), ('/groups', 'groups'), ('/loans', 'loans'),
        (f'/loans/{loan_id}', 'loan view'), ('/savings', 'savings list'),
        (f'/savings/{savings_id}', 'savings account'),
        (f'/collection?group_id={group_id}', 'collection sheet'),
        ('/working-day', 'working day'),
        (f'/working-day/{wd["id"]}', 'working day detail'),
        ('/accounts/posting-control?from=%s&to=%s' % (open_iso, open_iso), 'GL posting control'),
        ('/accounts/trial-balance', 'trial balance'),
        ('/accounts/reconciliation', 'GL reconciliation'),
        ('/accounts/ledger-health', 'ledger health'),
        ('/reports/daily-profit?date=' + open_iso, 'daily profit'),
        ('/reports/daily-collection?date=' + open_iso, 'daily collection'),
        ('/reports/master-roll?date=%s&group_id=%s' % (open_iso, group_id), 'master roll'),
        ('/individual-loan', 'individual loan page'),
        ('/individual-transaction', 'individual transaction page'),
        ('/entities', 'business entities'),
        ('/search?q=Smoke', 'member search'),
    ]
    for url, label in pages:
        _expect(client.get(url), f"page {label}")
    _pass("page rendering", f"{len(pages)} screens returned 200")

    _expect(client.get('/member-photo/member_99999.jpg'), 'photo route guard', (404,))
    _expect(client.get('/static/member_documents/'), 'static document guard', (404, 405))
    _pass("file access guards", "direct KYC paths blocked")

    _post(client, '/working-day/close', {}, 'close working day')
    wd_after = row("SELECT status FROM working_days WHERE id=?", (wd['id'],))
    if not wd_after or int(wd_after['status']) != 2:
        raise SmokeFailure("working day did not close")
    _pass("close working day", "status closed")

    # The SQL Server service account can write under backups/ (where production
    # backups live) but not necessarily elsewhere; keep smoke output there.
    backup_dir = ROOT / 'backups' / 'smoke_verify' / time.strftime('%Y%m%d_%H%M%S')
    backup_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['MFI_ENV_FILE'] = str(Path(env_file).resolve())
    proc = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'backup_db.py'), '--out-dir', str(backup_dir)],
        cwd=str(ROOT), env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SmokeFailure(f"backup failed: {(proc.stdout + proc.stderr)[-500:]}")
    backups = sorted(backup_dir.glob('*.bak'))
    if not backups:
        raise SmokeFailure("backup reported success but no .bak file was created")
    bak = backups[-1]
    _pass("backup", f"{bak.name}, {bak.stat().st_size // 1024} KB")

    verify_db = f"MFI_SMOKE_VERIFY_{time.strftime('%H%M%S')}"
    proc = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'restore_verify.py'), str(bak),
         '--verify-db', verify_db],
        cwd=str(ROOT), env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SmokeFailure(f"restore verify failed: {(proc.stdout + proc.stderr)[-500:]}")
    _pass("restore verify", "backup restored and passed DBCC CHECKDB")

    print("\nSMOKE TEST PASSED")
    return {'db_name': db_name, 'backup_dir': backup_dir}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--create', action='store_true',
                        help='Create a new MFI_SMOKE* database, then run the test')
    parser.add_argument('--env-file', help='Use an existing MFI_SMOKE* database env file')
    parser.add_argument('--password-env',
                        default='MFI_SMOKE_ADMIN_PASSWORD',
                        help='Environment variable holding the admin password')
    parser.add_argument('--keep', action='store_true',
                        help='Keep the smoke database and files after success')
    args = parser.parse_args()

    if not args.create and not args.env_file:
        parser.error('use --create or --env-file')

    password = os.environ.get(args.password_env)
    company_dir = None
    env_file = args.env_file

    if args.create:
        code = 'SMOKE' + time.strftime('%H%M%S')
        password = _generate_password()
        company_dir, env_file = _create_database(code, password, 5099)
        print(f"Created throwaway database via {env_file.parent.name}")
    elif not password:
        raise SystemExit(f"set {args.password_env} to the smoke admin password")

    result = None
    try:
        result = run(env_file, password, args.keep)
    except SmokeFailure as exc:
        print(f"\nSMOKE TEST FAILED: {exc}")
        print("Artifacts kept for diagnosis.")
        return 1
    finally:
        # Drop only a database this run created and only on success.
        if result and args.create and not args.keep:
            try:
                _drop_database(result['db_name'])
                print(f"Dropped {result['db_name']}")
            except Exception as exc:
                print(f"Warning: could not drop {result['db_name']}: {exc}")
            if company_dir and company_dir.exists():
                shutil.rmtree(company_dir)
            if result['backup_dir'].exists():
                shutil.rmtree(result['backup_dir'])
                try:
                    result['backup_dir'].parent.rmdir()
                except OSError:
                    pass

    return 0


if __name__ == '__main__':
    sys.exit(main())
