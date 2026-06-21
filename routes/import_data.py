from app import (app, row, rows, scalar, execute, insert, db_transaction, _insert_c,
                 log_action, login_required, admin_required, get_db)
from flask import render_template, request, redirect, url_for, flash, jsonify, session
import csv, io, os
from datetime import date, datetime
from contextlib import contextmanager
from config import Config

DAYS_MAP = {
    'monday':1,'tuesday':2,'wednesday':3,'thursday':4,'friday':5,'saturday':6,'sunday':7,
    'mon':1,'tue':2,'wed':3,'thu':4,'fri':5,'sat':6,'sun':7,
    '1':1,'2':2,'3':3,'4':4,'5':5,'6':6,'7':7,
    'mo':1,'tu':2,'we':3,'th':4,'fr':5,'sa':6,'su':7,
}
SEX_MAP = {'m':'Male','male':'Male','f':'Female','female':'Female','1':'Male','2':'Female','0':'Female'}

IMPORT_CONN = None
AMMS_MEMBER_MAP = {}
DRY_RUN = False


def _sql_conn_str(server='.', database='MFI', master=False):
    db = 'master' if master else database
    return (f"DRIVER={{{Config.DB_DRIVER}}};"
            f"SERVER={server or '.'};DATABASE={db};Trusted_Connection=yes;"
            "TrustServerCertificate=yes;Encrypt=no;")


@contextmanager
def _import_scope():
    global IMPORT_CONN
    with db_transaction() as conn:
        prev = IMPORT_CONN
        IMPORT_CONN = conn
        try:
            yield conn
        finally:
            IMPORT_CONN = prev


def _imp_insert(sql, params=()):
    if DRY_RUN:
        return 0
    if IMPORT_CONN is not None:
        return _insert_c(IMPORT_CONN, sql, params)
    return insert(sql, params)


# â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _parse_date(v):
    if not v:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d-%m-%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(str(v).strip(), fmt).date()
        except Exception:
            pass
    return None

def _parse_float(v, default=0.0):
    try:
        return float(str(v).replace(',', ''))
    except Exception:
        return default

def _parse_int(v, default=0):
    try:
        return int(str(v).replace(',', ''))
    except Exception:
        return default

def _parse_status(v, default=1):
    text = str(v or '').strip().lower()
    if not text:
        return default
    if text in ('active', 'open', 'running', 'current', '1', 'true', 'yes'):
        return 1
    if text in ('closed', 'close', 'complete', 'completed', 'paid', '2'):
        return 2
    if text in ('writeoff', 'written_off', 'written off', 'bad', '3'):
        return 3
    return _parse_int(text, default)

def _norm(row_dict):
    """Normalise dict keys to lowercase with underscores."""
    aliases = {
        'member_id_no': 'national_id',
        'id_number': 'national_id',
        'ghana_card': 'national_id',
        'client_name': 'name',
        'member_name': 'name',
        'center': 'group_name',
        'centre': 'group_name',
        'center_name': 'group_name',
        'centre_name': 'group_name',
        'group': 'group_name',
        'loan_amount': 'disbursed_amount',
        'principal': 'disbursed_amount',
        'loan_date': 'disbursed_date',
        'disbursement_date': 'disbursed_date',
        'member_passbook_no': 'member_passbook',
        'passbook': 'passbook_no',
    }
    out = {}
    for k, v in row_dict.items():
        key = str(k or '').strip().lower().replace(' ', '_').replace('-', '_')
        key = aliases.get(key, key)
        out[key] = v
    return out

def _program_defaults(program_id):
    p = row("SELECT * FROM programs WHERE id=?", (program_id,))
    if not p:
        return 26, 0.0
    return _parse_int(p.get('duration_weeks'), 26) or 26, _parse_float(p.get('interest_rate'), 0)

def _loan_numbers(r, program_id, amount):
    duration, default_interest = _program_defaults(program_id)
    total = (_parse_int(r.get('total_installments'), 0) or
             _parse_int(r.get('installments'), 0) or
             _parse_int(r.get('duration_weeks'), 0) or duration or 26)
    interest = _parse_float(r.get('interest_rate', ''), default_interest)
    service_charge = _parse_float(r.get('service_charge', ''), 0)
    total_repay = amount + (amount * interest / 100.0)
    inst = _parse_float(r.get('installment_amount', ''), 0)
    if inst <= 0:
        inst = round(total_repay / max(1, total), 2)
    return total, interest, service_charge, inst

def _find_header_row(rows_data):
    """Find the first row that looks like real column headers (multiple non-empty cells)."""
    for i, row in enumerate(rows_data):
        non_empty = [c for c in row if c is not None and str(c).strip()]
        if len(non_empty) >= 3:
            return i
    return 0


def _read_upload(f):
    """Return list of normalised dicts from an uploaded CSV or Excel file."""
    filename = f.filename.lower()
    if filename.endswith('.csv'):
        content = f.read().decode('utf-8-sig')
        return [_norm(r) for r in csv.DictReader(io.StringIO(content))]
    elif filename.endswith('.xlsx'):
        try:
            import openpyxl
        except ModuleNotFoundError as e:
            raise ValueError(
                'Excel import requires openpyxl. Run: .\\.venv\\Scripts\\python.exe -m pip install openpyxl'
            ) from e
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        ws = wb.active
        data = list(ws.iter_rows(values_only=True))
        if not data:
            return []
        header_idx = _find_header_row(data)
        headers = [str(h).strip().lower().replace(' ', '_') if h else f'col{i}'
                   for i, h in enumerate(data[header_idx])]
        result = []
        for r in data[header_idx + 1:]:
            if any(v is not None and str(v).strip() for v in r):
                result.append({headers[i]: (str(v).strip() if v is not None else '')
                               for i, v in enumerate(r)})
        return result
    else:
        raise ValueError('Only CSV and Excel .xlsx files are supported. Save old .xls files as .xlsx first.')


# â”€â”€ File import handlers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _import_groups(data):
    inserted = skipped = 0
    errors = []
    for i, r in enumerate(data, 2):
        name = r.get('name', '').strip()
        if not name:
            errors.append(f'Row {i}: name is required')
            skipped += 1
            continue
        if scalar("SELECT COUNT(*) FROM groups WHERE name=?", (name,)):
            skipped += 1
            continue
        day_str = (r.get('meeting_day', '') or '').lower()
        meeting_day = DAYS_MAP.get(day_str, 1)
        formation_date = _parse_date(r.get('formation_date', '')) or date.today()
        officer_name = (r.get('officer_name', '') or r.get('officer', '')).strip()
        officer_id = None
        if officer_name:
            o = row("SELECT id FROM program_officers WHERE name LIKE ?", (f'%{officer_name}%',))
            if o:
                officer_id = o['id']
        if not officer_id:
            o = row("SELECT TOP 1 id FROM program_officers WHERE is_active=1 ORDER BY id")
            officer_id = o['id'] if o else None
        if not officer_id:
            errors.append(f'Row {i}: no program officer found â€” add one first')
            skipped += 1
            continue
        meeting_place = (r.get('village', '') or r.get('meeting_place', '') or r.get('location', '')).strip()
        _imp_insert("INSERT INTO groups(name,meeting_day,program_officer_id,formation_date,meeting_place,status) VALUES(?,?,?,?,?,1)",
               (name, meeting_day, officer_id, formation_date, meeting_place or None))
        inserted += 1
    return inserted, skipped, errors


def _import_members(data):
    inserted = skipped = 0
    errors = []
    for i, r in enumerate(data, 2):
        name = r.get('name', '').strip()
        if not name:
            errors.append(f'Row {i}: name is required')
            skipped += 1
            continue
        national_id = str(r.get('national_id', '') or '').strip()
        if national_id and scalar("SELECT COUNT(*) FROM members WHERE national_id=?", (national_id,)):
            skipped += 1
            continue
        group_name = (r.get('group_name', '') or r.get('group', '')).strip()
        group_id = None
        if group_name:
            g = row("SELECT id FROM groups WHERE name LIKE ?", (f'%{group_name}%',))
            if g:
                group_id = g['id']
        if not group_id:
            errors.append(f'Row {i}: group "{group_name}" not found â€” import groups first')
            skipped += 1
            continue
        admission_date = _parse_date(r.get('admission_date', '')) or date.today()
        dob = _parse_date(r.get('date_of_birth', '') or r.get('dob', ''))
        sex = SEX_MAP.get((r.get('sex', '') or '').strip().lower(), 'Female')
        pno_raw = (r.get('passbook_no', '') or r.get('passbook', '')).strip()
        try:
            pno = int(pno_raw) if pno_raw else None
        except Exception:
            pno = None
        if not pno:
            pno = scalar("SELECT ISNULL(MAX(passbook_no),0)+1 FROM members WHERE group_id=?", (group_id,))
        if not national_id:
            if scalar("SELECT COUNT(*) FROM members WHERE group_id=? AND name=?", (group_id, name)):
                skipped += 1
                continue
            national_id = f'IMPORT-{group_id}-{pno}'
        _imp_insert("""
            INSERT INTO members(group_id,passbook_no,name,father_name,national_id,
              date_of_birth,sex,marital_status,religion,education,profession,
              phone,address,admission_date,notes,status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)
        """, (group_id, pno, name,
              r.get('father_name', ''), national_id or None, dob, sex,
              r.get('marital_status', ''), r.get('religion', ''),
              r.get('education', ''), r.get('profession', ''),
              r.get('phone', ''), r.get('address', ''),
              admission_date, r.get('notes', '')))
        inserted += 1
    return inserted, skipped, errors


def _import_loans(data):
    inserted = skipped = 0
    errors = []
    def_prog = (row("SELECT TOP 1 id FROM programs WHERE is_active=1 AND type='LOAN' ORDER BY id") or
                row("SELECT TOP 1 id FROM programs ORDER BY id"))
    def_pid = def_prog['id'] if def_prog else None
    for i, r in enumerate(data, 2):
        mid = gid = None
        nid = (r.get('member_national_id', '') or '').strip()
        pbook = (r.get('member_passbook', '') or r.get('passbook_no', '')).strip()
        if nid:
            m = row("SELECT id,group_id FROM members WHERE national_id=?", (nid,))
            if m:
                mid, gid = m['id'], m['group_id']
        if not mid and pbook:
            m = row("SELECT id,group_id FROM members WHERE passbook_no=?", (pbook,))
            if m:
                mid, gid = m['id'], m['group_id']
        if not mid:
            errors.append(f'Row {i}: member not found (use national_id or passbook_no)')
            skipped += 1
            continue
        prog_name = (r.get('program_name', '') or r.get('program', '')).strip()
        pid = None
        if prog_name:
            p = row("SELECT id FROM programs WHERE name LIKE ?", (f'%{prog_name}%',))
            if p:
                pid = p['id']
        if not pid:
            pid = def_pid
        if not pid:
            errors.append(f'Row {i}: no loan program found â€” add a program first')
            skipped += 1
            continue
        disbursed_date = _parse_date(r.get('disbursed_date', ''))
        if not disbursed_date:
            errors.append(f'Row {i}: disbursed_date is required (YYYY-MM-DD)')
            skipped += 1
            continue
        amount = _parse_float(r.get('disbursed_amount', '') or r.get('amount', '') or r.get('principal', ''))
        if amount <= 0:
            errors.append(f'Row {i}: disbursed_amount must be > 0')
            skipped += 1
            continue
        cycle      = _parse_int(r.get('cycle', ''), 1)
        outstanding = _parse_float(r.get('outstanding', ''), amount)
        status     = _parse_status(r.get('status', ''), 1)
        total, interest, service_charge, inst_amount = _loan_numbers(r, pid, amount)
        loan_type = 'GROUP' if gid else 'INDIVIDUAL'
        freq = (r.get('repayment_frequency') or r.get('frequency') or 'WEEKLY').strip().upper()
        if freq not in ('WEEKLY', 'MONTHLY'):
            freq = 'WEEKLY'
        lid = _imp_insert("""
            INSERT INTO loan_accounts(member_id,group_id,program_id,cycle,
              disbursed_date,disbursed_amount,outstanding,overdue_amount,
              interest_rate,service_charge,installment_amount,total_installments,
              status,loan_type,repayment_frequency)
            VALUES(?,?,?,?,?,?,?,0,?,?,?,?,?,?,?)
        """, (mid, gid, pid, cycle, disbursed_date, amount, outstanding,
              interest, service_charge, inst_amount, total, status, loan_type, freq))
        _imp_insert("INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,'File import','import')",
               (lid, disbursed_date, amount))
        inserted += 1
    return inserted, skipped, errors


def _import_savings(data):
    inserted = skipped = 0
    errors = []
    def_prog = (row("SELECT TOP 1 id FROM programs WHERE is_active=1 AND type='SAVINGS' ORDER BY id") or
                row("SELECT TOP 1 id FROM programs ORDER BY id"))
    def_pid = def_prog['id'] if def_prog else None
    for i, r in enumerate(data, 2):
        mid = None
        nid   = (r.get('member_national_id', '') or '').strip()
        pbook = (r.get('member_passbook', '') or r.get('passbook_no', '')).strip()
        if nid:
            m = row("SELECT id FROM members WHERE national_id=?", (nid,))
            if m:
                mid = m['id']
        if not mid and pbook:
            m = row("SELECT id FROM members WHERE passbook_no=?", (pbook,))
            if m:
                mid = m['id']
        if not mid:
            errors.append(f'Row {i}: member not found')
            skipped += 1
            continue
        prog_name = (r.get('program_name', '') or r.get('program', '')).strip()
        pid = None
        if prog_name:
            p = row("SELECT id FROM programs WHERE name LIKE ?", (f'%{prog_name}%',))
            if p:
                pid = p['id']
        if not pid:
            pid = def_pid
        if not pid:
            errors.append(f'Row {i}: no savings program found')
            skipped += 1
            continue
        opened_date = _parse_date(r.get('opened_date', '')) or date.today()
        balance = _parse_float(r.get('balance', ''), 0)
        status  = _parse_int(r.get('status', ''), 1)
        acct_id = _imp_insert("INSERT INTO savings_accounts(member_id,program_id,opened_date,balance,status) VALUES(?,?,?,?,?)",
                         (mid, pid, opened_date, balance, status))
        if balance > 0:
            _imp_insert("INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by) VALUES(?,?,?,'Opening balance import','import')",
                   (acct_id, opened_date, balance))
        inserted += 1
    return inserted, skipped, errors


# â”€â”€ AMMS direct import helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _get_cols(conn, table_name):
    cur = conn.cursor()
    cur.execute(f"SELECT TOP 0 * FROM {_qident(table_name)}")
    return [col[0].lower() for col in cur.description]

def _qident(name):
    return '[' + str(name).replace(']', ']]') + ']'

def _col(cols, *candidates):
    """Return first matching column name (lowercase)."""
    for c in candidates:
        if c.lower() in cols:
            return c.lower()
    return None

def _row_dict(cols, row_data):
    return {cols[i]: row_data[i] for i in range(len(cols))}


def _amms_auto_detect(tables):
    names = {t['name'].lower(): t['name'] for t in tables}
    result = {}
    for key, candidates in [
        ('groups',    ['groups','p_group','group','grp','centerinfo','center','centre']),
        ('members',   ['members','p_member','member','clients','p_client','clientinfo','client']),
        ('loans',     ['loanaccounts','loan_accounts','p_loan','loans','loanmaster','loan']),
        ('loan_schedule', ['loanschedule','loan_schedule','p_schedule','schedule','repaymentschedule']),
        ('savings',   ['savingsaccounts','savings_accounts','p_savings','savings','savingmaster']),
    ]:
        for c in candidates:
            if c in names:
                result[key] = names[c]
                break
    return result


def _amms_import_groups(src, table_name):
    cols = _get_cols(src, table_name)
    c_name   = _col(cols, 'name','groupname','group_name','centre_name','centername','grpname')
    c_date   = _col(cols, 'formation_date','formationdate','start_date','startdate','created_date','date')
    c_day    = _col(cols, 'meeting_day','meetingday','day','meeting_day_no')
    if not c_name:
        return 'skipped â€” no name column found'
    def_officer = row("SELECT TOP 1 id FROM program_officers WHERE is_active=1 ORDER BY id")
    if not def_officer:
        return 'skipped â€” add a Program Officer first'
    oid = def_officer['id']
    cur = src.cursor()
    cur.execute(f"SELECT * FROM {_qident(table_name)}")
    ins = skp = 0
    for r in cur.fetchall():
        rd = _row_dict(cols, r)
        name = str(rd.get(c_name) or '').strip()
        if not name:
            skp += 1; continue
        if scalar("SELECT COUNT(*) FROM groups WHERE name=?", (name,)):
            skp += 1; continue
        fd  = _parse_date(rd.get(c_date)) if c_date else date.today()
        day = DAYS_MAP.get(str(rd.get(c_day) or '').lower(), 1) if c_day else 1
        _imp_insert("INSERT INTO groups(name,meeting_day,program_officer_id,formation_date,status) VALUES(?,?,?,?,1)",
               (name, day, oid, fd or date.today()))
        ins += 1
    return f'{ins} inserted, {skp} skipped'


def _amms_import_members(src, table_name):
    cols = _get_cols(src, table_name)
    c_pk    = _col(cols, 'id','member_id','memberid','client_id','clientid')
    c_name  = _col(cols, 'name','membername','member_name','fullname','full_name','clientname','client_name')
    c_nid   = _col(cols, 'national_id','nationalid','nid','id_no','idno','cnic','nic')
    c_group = _col(cols, 'group_name','groupname','group_id','groupid','centre_name','centername','center_id')
    c_phone = _col(cols, 'phone','mobile','cell','contact','phone_no')
    c_dob   = _col(cols, 'date_of_birth','dob','birth_date','birthdate')
    c_sex   = _col(cols, 'sex','gender')
    c_addr  = _col(cols, 'address','addr')
    c_adm   = _col(cols, 'admission_date','admissiondate','join_date','joindate','registration_date','regdate')
    c_pno   = _col(cols, 'passbook_no','passbookno','passbook','account_no','accountno')
    if not c_name:
        return 'skipped â€” no name column found'
    cur = src.cursor()
    cur.execute(f"SELECT * FROM {_qident(table_name)}")
    ins = skp = 0
    for r in cur.fetchall():
        rd   = _row_dict(cols, r)
        name = str(rd.get(c_name) or '').strip()
        if not name:
            skp += 1; continue
        nid = str(rd.get(c_nid) or '').strip() if c_nid else ''
        if nid and scalar("SELECT COUNT(*) FROM members WHERE national_id=?", (nid,)):
            existing = row("SELECT id FROM members WHERE national_id=?", (nid,))
            if c_pk and existing:
                AMMS_MEMBER_MAP[str(rd.get(c_pk))] = existing['id']
            skp += 1; continue
        gid = None
        if c_group:
            gval = str(rd.get(c_group) or '').strip()
            if gval.isdigit():
                g = row("SELECT id FROM groups WHERE id=?", (int(gval),))
            else:
                g = row("SELECT id FROM groups WHERE name LIKE ?", (f'%{gval}%',))
            if g:
                gid = g['id']
        if not gid:
            skp += 1; continue
        pno_raw = rd.get(c_pno) if c_pno else None
        try:
            pno = int(pno_raw) if pno_raw else None
        except Exception:
            pno = None
        if not pno:
            pno = scalar("SELECT ISNULL(MAX(passbook_no),0)+1 FROM members WHERE group_id=?", (gid,))
        if not nid:
            if scalar("SELECT COUNT(*) FROM members WHERE group_id=? AND name=?", (gid, name)):
                existing = row("SELECT id FROM members WHERE group_id=? AND name=?", (gid, name))
                if c_pk and existing:
                    AMMS_MEMBER_MAP[str(rd.get(c_pk))] = existing['id']
                skp += 1; continue
            nid = f'AMMS-{gid}-{pno}'
        dob   = _parse_date(rd.get(c_dob)) if c_dob else None
        sex   = SEX_MAP.get(str(rd.get(c_sex) or '').strip().lower(), 'Female') if c_sex else 'Female'
        adm   = _parse_date(rd.get(c_adm)) if c_adm else date.today()
        phone = str(rd.get(c_phone) or '') if c_phone else ''
        addr  = str(rd.get(c_addr)  or '') if c_addr  else ''
        new_mid = _imp_insert("""
            INSERT INTO members(group_id,passbook_no,name,national_id,date_of_birth,
              sex,phone,address,admission_date,status)
            VALUES(?,?,?,?,?,?,?,?,?,1)
        """, (gid, pno, name, nid or None, dob, sex, phone, addr, adm or date.today()))
        if c_pk and rd.get(c_pk) is not None:
            AMMS_MEMBER_MAP[str(rd.get(c_pk))] = new_mid
        ins += 1
    return f'{ins} inserted, {skp} skipped'


def _amms_import_loans(src, loan_table, sched_table):
    cols = _get_cols(src, loan_table)
    c_member  = _col(cols, 'member_id','memberid','client_id','clientid')
    c_amount  = _col(cols, 'disbursed_amount','amount','loan_amount','loanamount','principal')
    c_date    = _col(cols, 'disbursed_date','disbursedate','disbursement_date','loan_date','startdate','start_date')
    c_inter   = _col(cols, 'interest_rate','interestrate','rate','interest')
    c_cycle   = _col(cols, 'cycle','loan_cycle','loancycle')
    c_status  = _col(cols, 'status','loan_status','loanstatus')
    c_prog    = _col(cols, 'program_id','programid','product_id','program_name')
    c_outst   = _col(cols, 'outstanding','balance','remaining_balance')
    c_pk      = _col(cols, 'id','loan_id','loanid')
    if not c_member or not c_amount:
        return 'skipped â€” required columns (member, amount) not found'
    def_prog = (row("SELECT TOP 1 id FROM programs WHERE is_active=1 AND type='LOAN' ORDER BY id") or
                row("SELECT TOP 1 id FROM programs ORDER BY id"))
    def_pid = def_prog['id'] if def_prog else None
    if not def_pid:
        return 'skipped â€” add a Loan Program first'
    cur = src.cursor()
    cur.execute(f"SELECT * FROM {_qident(loan_table)}")
    ins = skp = 0
    loan_id_map = {}
    for r in cur.fetchall():
        rd  = _row_dict(cols, r)
        ref = str(rd.get(c_member) or '').strip()
        if not ref:
            skp += 1; continue
        mapped_mid = AMMS_MEMBER_MAP.get(ref)
        m = row("SELECT id,group_id FROM members WHERE id=?", (mapped_mid,)) if mapped_mid else None
        if not m:
            m = (row("SELECT id,group_id FROM members WHERE id=?", (int(ref),))
                 if ref.isdigit()
                 else row("SELECT id,group_id FROM members WHERE national_id=?", (ref,)))
        if not m:
            skp += 1; continue
        amount = _parse_float(rd.get(c_amount))
        if amount <= 0:
            skp += 1; continue
        ddate   = _parse_date(rd.get(c_date)) if c_date else date.today()
        inter   = _parse_float(rd.get(c_inter)) if c_inter else 0
        cycle   = _parse_int(rd.get(c_cycle), 1) if c_cycle else 1
        outst   = _parse_float(rd.get(c_outst), amount) if c_outst else amount
        status  = _parse_status(rd.get(c_status), 1) if c_status else 1
        pid = def_pid
        if c_prog:
            pv = str(rd.get(c_prog) or '').strip()
            p  = (row("SELECT id FROM programs WHERE id=?", (int(pv),))
                  if pv.isdigit()
                  else row("SELECT id FROM programs WHERE name LIKE ?", (f'%{pv}%',)))
            if p:
                pid = p['id']
        fake_row = {
            'total_installments': rd.get('total_installments') or rd.get('installments') or rd.get('duration_weeks'),
            'interest_rate': rd.get(c_inter) if c_inter else '',
            'installment_amount': rd.get('installment_amount') or rd.get('weekly_installment') or rd.get('monthly_installment')
        }
        total, inter, service_charge, inst_amount = _loan_numbers(fake_row, pid, amount)
        loan_type = 'GROUP' if m['group_id'] else 'INDIVIDUAL'
        new_lid = _imp_insert("""
            INSERT INTO loan_accounts(member_id,group_id,program_id,cycle,
              disbursed_date,disbursed_amount,outstanding,overdue_amount,
              interest_rate,service_charge,installment_amount,total_installments,
              status,loan_type,repayment_frequency)
            VALUES(?,?,?,?,?,?,?,0,?,?,?,?,?,?,?)
        """, (m['id'], m['group_id'], pid, cycle, ddate or date.today(),
              amount, outst, inter, service_charge, inst_amount, total,
              status, loan_type, 'WEEKLY'))
        _imp_insert("INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,'AMMS import','import')",
               (new_lid, ddate or date.today(), amount))
        if c_pk:
            src_id = rd.get(c_pk)
            if src_id is not None:
                loan_id_map[str(src_id)] = new_lid
        ins += 1

    sched_info = ''
    if sched_table and loan_id_map:
        scols  = _get_cols(src, sched_table)
        s_lid  = _col(scols, 'loan_id','loanid','loan_account_id')
        s_no   = _col(scols, 'installment_no','installmentno','no','seq','period')
        s_due  = _col(scols, 'due_date','duedate','payment_date','paymentdate')
        s_amt  = _col(scols, 'installment_amount','amount','due_amount','payment_amount','emi')
        s_paid = _col(scols, 'paid_amount','paidamount','paid')
        s_stat = _col(scols, 'status')
        if s_lid and s_due and s_amt:
            cur2 = src.cursor()
            cur2.execute(f"SELECT * FROM {_qident(sched_table)}")
            si = ss = 0
            for sr in cur2.fetchall():
                srd     = _row_dict(scols, sr)
                new_lid = loan_id_map.get(str(srd.get(s_lid) or ''))
                if not new_lid:
                    ss += 1; continue
                due = _parse_date(srd.get(s_due))
                if not due:
                    ss += 1; continue
                amt  = _parse_float(srd.get(s_amt))
                paid = _parse_float(srd.get(s_paid)) if s_paid else 0
                ino  = _parse_int(srd.get(s_no), si + 1) if s_no else si + 1
                stat = (_parse_int(srd.get(s_stat)) if s_stat
                        else (1 if paid >= amt else (2 if paid > 0 else 0)))
                _imp_insert("""
                    INSERT INTO loan_schedule(loan_id,installment_no,due_date,
                      installment_amount,paid_amount,status)
                    VALUES(?,?,?,?,?,?)
                """, (new_lid, ino, due, amt, paid, stat))
                si += 1
            sched_info = f', {si} schedule rows'
    return f'{ins} loans inserted, {skp} skipped{sched_info}'


def _amms_import_savings(src, table_name):
    cols = _get_cols(src, table_name)
    c_member  = _col(cols, 'member_id','memberid','client_id','clientid')
    c_balance = _col(cols, 'balance','current_balance','amount','savings_balance')
    c_opened  = _col(cols, 'opened_date','open_date','opendate','start_date','startdate')
    c_prog    = _col(cols, 'program_id','programid','product_id','savings_type')
    c_status  = _col(cols, 'status','is_active','isactive')
    if not c_member:
        return 'skipped â€” no member column found'
    def_prog = (row("SELECT TOP 1 id FROM programs WHERE is_active=1 AND type='SAVINGS' ORDER BY id") or
                row("SELECT TOP 1 id FROM programs ORDER BY id"))
    def_pid = def_prog['id'] if def_prog else None
    if not def_pid:
        return 'skipped â€” add a Savings Program first'
    cur = src.cursor()
    cur.execute(f"SELECT * FROM {_qident(table_name)}")
    ins = skp = 0
    for r in cur.fetchall():
        rd  = _row_dict(cols, r)
        ref = str(rd.get(c_member) or '').strip()
        if not ref:
            skp += 1; continue
        mapped_mid = AMMS_MEMBER_MAP.get(ref)
        m = row("SELECT id FROM members WHERE id=?", (mapped_mid,)) if mapped_mid else None
        if not m:
            m = (row("SELECT id FROM members WHERE id=?", (int(ref),))
                 if ref.isdigit()
                 else row("SELECT id FROM members WHERE national_id=?", (ref,)))
        if not m:
            skp += 1; continue
        bal    = _parse_float(rd.get(c_balance)) if c_balance else 0
        opened = _parse_date(rd.get(c_opened)) if c_opened else date.today()
        status = _parse_int(rd.get(c_status), 1) if c_status else 1
        pid = def_pid
        if c_prog:
            pv = str(rd.get(c_prog) or '').strip()
            if pv.isdigit():
                p = row("SELECT id FROM programs WHERE id=?", (int(pv),))
                if p:
                    pid = p['id']
        acct_id = _imp_insert("INSERT INTO savings_accounts(member_id,program_id,opened_date,balance,status) VALUES(?,?,?,?,?)",
                         (m['id'], pid, opened or date.today(), bal, status))
        if bal > 0:
            _imp_insert("INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by) VALUES(?,?,?,'AMMS import balance','import')",
                   (acct_id, opened or date.today(), bal))
        ins += 1
    return f'{ins} inserted, {skp} skipped'


# â”€â”€ Routes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.route('/admin/import')
@login_required
@admin_required
def import_data():
    return render_template('import_data.html')


@app.route('/admin/import/file', methods=['POST'])
@login_required
@admin_required
def import_file():
    global DRY_RUN
    entity = request.form.get('entity', '')
    f = request.files.get('file')
    dry_run = request.form.get('dry_run') == '1'
    if not f or not f.filename or not entity:
        flash('Select an entity type and upload a file.', 'danger')
        return redirect(url_for('import_data'))
    try:
        data = _read_upload(f)
    except ValueError as e:
        flash(str(e), 'danger')
        return redirect(url_for('import_data'))
    if not data:
        flash('The file is empty or has no data rows.', 'danger')
        return redirect(url_for('import_data'))
    handlers = {
        'groups':  _import_groups,
        'members': _import_members,
        'loans':   _import_loans,
        'savings': _import_savings,
    }
    if entity not in handlers:
        flash('Unknown entity type.', 'danger')
        return redirect(url_for('import_data'))
    try:
        DRY_RUN = dry_run
        with _import_scope():
            ins, skp, errs = handlers[entity](data)
        if dry_run:
            flash(f'Validation complete: {ins} row(s) would be inserted, {skp} skipped, {len(errs)} errors.',
                  'success' if not errs else 'warning')
        else:
            flash(f'Done: {ins} inserted, {skp} skipped, {len(errs)} errors.',
                  'success' if not errs else 'warning')
        for e in errs[:10]:
            flash(e, 'warning')
        if not dry_run:
            log_action(f'import_file_{entity}', f'{ins} rows from file')
    except Exception as e:
        flash(f'Import failed â€” all changes rolled back: {e}', 'danger')
    finally:
        DRY_RUN = False
    return redirect(url_for('import_data'))


@app.route('/admin/import/amms/test', methods=['POST'])
@login_required
@admin_required
def import_amms_test():
    server   = request.form.get('server', '.').strip() or '.'
    database = request.form.get('database', 'MMS').strip() or 'MMS'
    try:
        import pyodbc
        conn = pyodbc.connect(_sql_conn_str(server, database), timeout=5)
        cur  = conn.cursor()
        cur.execute("""
            SELECT t.name, p.rows
            FROM sys.tables t
            JOIN sys.partitions p ON p.object_id=t.object_id AND p.index_id IN (0,1)
            ORDER BY t.name
        """)
        tables = [{'name': r[0], 'rows': r[1]} for r in cur.fetchall()]
        conn.close()
        return jsonify({'ok': True, 'tables': tables, 'auto': _amms_auto_detect(tables)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)})


@app.route('/admin/import/amms/run', methods=['POST'])
@login_required
@admin_required
def import_amms_run():
    global AMMS_MEMBER_MAP
    AMMS_MEMBER_MAP = {}
    server       = request.form.get('server', '.').strip() or '.'
    database     = request.form.get('database', 'MMS').strip() or 'MMS'
    tbl_groups   = request.form.get('tbl_groups', '').strip()
    tbl_members  = request.form.get('tbl_members', '').strip()
    tbl_loans    = request.form.get('tbl_loans', '').strip()
    tbl_schedule = request.form.get('tbl_schedule', '').strip()
    tbl_savings  = request.form.get('tbl_savings', '').strip()
    try:
        import pyodbc
        src = pyodbc.connect(_sql_conn_str(server, database), timeout=10)
        results = {}
        with _import_scope():
            # Import in dependency order
            if tbl_groups:
                results['Groups']  = _amms_import_groups(src, tbl_groups)
            if tbl_members:
                results['Members'] = _amms_import_members(src, tbl_members)
            if tbl_loans:
                results['Loans']   = _amms_import_loans(src, tbl_loans, tbl_schedule)
            if tbl_savings:
                results['Savings'] = _amms_import_savings(src, tbl_savings)
        src.close()
        log_action('amms_import', f'server={server} db={database}')
        for entity, result in results.items():
            flash(f'{entity}: {result}', 'success')
        if not results:
            flash('Nothing selected to import.', 'warning')
    except Exception as e:
        flash(f'AMMS import failed: {e}', 'danger')
    return redirect(url_for('import_data'))


# â”€â”€ AMMS Backup (.001) Import â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _backup_drop_temp(temp_db):
    """Drop a temporary database if it exists."""
    try:
        import pyodbc
        c = pyodbc.connect(_sql_conn_str('.', master=True), autocommit=True, timeout=30)
        c.execute(f"""
            IF DB_ID(N'{temp_db}') IS NOT NULL
            BEGIN
                ALTER DATABASE [{temp_db}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
                DROP DATABASE [{temp_db}]
            END
        """)
        c.close()
    except Exception:
        pass


@app.route('/admin/import/backup/discover', methods=['POST'])
@login_required
@admin_required
def import_backup_discover():
    """Extract .001 archive â†’ restore to temp DB â†’ return table list as JSON."""
    filepath    = request.form.get('filepath', '').strip()
    password    = request.form.get('password', '').strip() or None
    extract_dir = request.form.get('extract_dir', r'D:\backup\extracted').strip()
    temp_db     = (request.form.get('temp_db', '') or 'MFI_temp_import').strip()

    if not filepath:
        return jsonify({'ok': False, 'error': 'File path is required.'})
    if not os.path.isfile(filepath):
        return jsonify({'ok': False, 'error': f'File not found: {filepath}'})

    try:
        import py7zr, pyodbc

        # â”€â”€ Extract archive â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        os.makedirs(extract_dir, exist_ok=True)
        kw = {'password': password} if password else {}
        try:
            with py7zr.SevenZipFile(filepath, 'r', **kw) as z:
                z.extractall(extract_dir)
        except py7zr.exceptions.PasswordRequired:
            return jsonify({'ok': False, 'error': 'Archive password is required or incorrect.'})

        candidates = [f for f in os.listdir(extract_dir)
                      if os.path.isfile(os.path.join(extract_dir, f))
                      and os.path.getsize(os.path.join(extract_dir, f)) > 1024]
        if not candidates:
            return jsonify({'ok': False, 'error': 'Extraction produced no usable files.'})

        bak_path = os.path.join(extract_dir, sorted(candidates)[-1])

        # â”€â”€ Restore to temp DB â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        _backup_drop_temp(temp_db)

        master = pyodbc.connect(_sql_conn_str('.', master=True), autocommit=True, timeout=600)
        cur = master.cursor()

        # Get default data/log paths from SQL Server
        cur.execute("SELECT SERVERPROPERTY('InstanceDefaultDataPath'), SERVERPROPERTY('InstanceDefaultLogPath')")
        r = cur.fetchone()
        data_dir = str(r[0]).rstrip('\\/')
        log_dir  = str(r[1]).rstrip('\\/')

        # Get logical file list from backup
        cur.execute("RESTORE FILELISTONLY FROM DISK=?", bak_path)
        file_list = cur.fetchall()

        moves = []
        for f in file_list:
            logical = f[0]
            ftype   = str(f[2]).upper()
            ext     = '.ldf' if ftype == 'L' else '.mdf'
            dest    = f'{log_dir if ftype == "L" else data_dir}\\{temp_db}_{logical}{ext}'
            moves.append(f"MOVE N'{logical}' TO N'{dest}'")

        move_sql = ', '.join(moves)
        cur.execute(f"RESTORE DATABASE [{temp_db}] FROM DISK=N'{bak_path}' WITH {move_sql}, REPLACE, RECOVERY")
        master.close()

        # â”€â”€ Discover tables â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        src = pyodbc.connect(_sql_conn_str('.', temp_db), autocommit=True, timeout=30)
        cur2 = src.cursor()
        cur2.execute("""
            SELECT t.name, p.rows
            FROM sys.tables t
            JOIN sys.partitions p ON p.object_id=t.object_id AND p.index_id IN (0,1)
            ORDER BY t.name
        """)
        tables = [{'name': r[0], 'rows': r[1]} for r in cur2.fetchall()]
        src.close()

        return jsonify({
            'ok': True,
            'temp_db': temp_db,
            'bak_file': os.path.basename(bak_path),
            'tables': tables,
            'auto': _amms_auto_detect(tables)
        })

    except Exception as e:
        _backup_drop_temp(temp_db)
        return jsonify({'ok': False, 'error': str(e)})


@app.route('/admin/import/backup/run', methods=['POST'])
@login_required
@admin_required
def import_backup_run():
    """Import from an already-restored temp DB then drop it."""
    global AMMS_MEMBER_MAP
    AMMS_MEMBER_MAP = {}
    temp_db      = (request.form.get('temp_db', '') or 'MFI_temp_import').strip()
    tbl_groups   = request.form.get('tbl_groups', '').strip()
    tbl_members  = request.form.get('tbl_members', '').strip()
    tbl_loans    = request.form.get('tbl_loans', '').strip()
    tbl_schedule = request.form.get('tbl_schedule', '').strip()
    tbl_savings  = request.form.get('tbl_savings', '').strip()

    try:
        import pyodbc
        src = pyodbc.connect(_sql_conn_str('.', temp_db), autocommit=True, timeout=60)

        results = {}
        with _import_scope():
            if tbl_groups:   results['Groups']  = _amms_import_groups(src, tbl_groups)
            if tbl_members:  results['Members'] = _amms_import_members(src, tbl_members)
            if tbl_loans:    results['Loans']   = _amms_import_loans(src, tbl_loans, tbl_schedule)
            if tbl_savings:  results['Savings'] = _amms_import_savings(src, tbl_savings)
        src.close()

        log_action('backup_import', f'temp_db={temp_db}')
        for entity, result in results.items():
            flash(f'{entity}: {result}', 'success')
        if not results:
            flash('Nothing selected to import.', 'warning')

    except Exception as e:
        flash(f'Import from backup failed: {e}', 'danger')
    finally:
        _backup_drop_temp(temp_db)

    return redirect(url_for('import_data'))

