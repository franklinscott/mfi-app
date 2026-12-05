from app import (app, row, rows, scalar, execute, insert, db_transaction, _insert_c, _execute_c,
                 log_action, login_required, admin_required, get_db, request_or_consume_approval)
from flask import render_template, request, redirect, url_for, flash, jsonify, session
import csv, io, os, re, calendar
from datetime import date, datetime, timedelta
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
CURRENT_IMPORT_BATCH_ID = None
IMPORT_TRACK_TABLES = {
    'program_officers', 'groups', 'members', 'loan_accounts', 'loan_schedule',
    'loan_transactions', 'savings_accounts', 'savings_transactions', 'group_fund_transactions'
}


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


DRY_RUN_ID = -1


def _extract_insert_table(sql):
    m = re.search(r'INSERT\s+INTO\s+([\[\]A-Za-z0-9_\.]+)', str(sql), re.I)
    if not m:
        return None
    return m.group(1).replace('[', '').replace(']', '').split('.')[-1].lower()


def _stamp_import_row(table, new_id):
    if not CURRENT_IMPORT_BATCH_ID or not table or table not in IMPORT_TRACK_TABLES or not new_id or int(new_id) <= 0:
        return
    try:
        _imp_execute(f"UPDATE {table} SET source_import_batch_id=? WHERE id=?", (CURRENT_IMPORT_BATCH_ID, new_id))
    except Exception:
        pass


def _imp_insert(sql, params=()):
    global DRY_RUN_ID
    table = _extract_insert_table(sql)
    if DRY_RUN:
        value = DRY_RUN_ID
        DRY_RUN_ID -= 1
        return value
    if IMPORT_CONN is not None:
        new_id = _insert_c(IMPORT_CONN, sql, params)
    else:
        new_id = insert(sql, params)
    _stamp_import_row(table, new_id)
    return new_id


def _imp_execute(sql, params=()):
    if DRY_RUN:
        return 0
    if IMPORT_CONN is not None:
        return _execute_c(IMPORT_CONN, sql, params)
    return execute(sql, params)


def _conn_rows(sql, params=()):
    if IMPORT_CONN is None:
        return rows(sql, params)
    cur = IMPORT_CONN.cursor()
    cur.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, rec)) for rec in cur.fetchall()]


def _conn_row(sql, params=()):
    data = _conn_rows(sql, params)
    return data[0] if data else None


def _conn_scalar(sql, params=()):
    if IMPORT_CONN is None:
        return scalar(sql, params)
    cur = IMPORT_CONN.cursor()
    cur.execute(sql, params)
    rec = cur.fetchone()
    return rec[0] if rec else None


# â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _record_import_batch(source, entity, filename=None, dry_run=False, total_rows=0,
                         inserted=0, skipped=0, errors=None, status='COMPLETED', notes=None):
    errors = errors or []
    sample = '\n'.join(str(e) for e in errors[:25])
    if notes:
        sample = (str(notes) + ('\n' if sample else '') + sample).strip()
    try:
        return insert("""
            INSERT INTO import_batches
              (source,entity,filename,dry_run,total_rows,inserted_rows,skipped_rows,
               error_count,status,notes,created_by)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """, (source, entity, filename, 1 if dry_run else 0, int(total_rows or 0),
              int(inserted or 0), int(skipped or 0), len(errors), status, sample[:4000] if sample else None,
              session.get('username', 'system')))
    except Exception:
        return None


def _update_import_batch(batch_id, inserted=0, skipped=0, errors=None, status='COMPLETED', notes=None):
    if not batch_id:
        return
    errors = errors or []
    sample = '\n'.join(str(e) for e in errors[:25])
    if notes:
        sample = (str(notes) + ('\n' if sample else '') + sample).strip()
    try:
        execute("""
            UPDATE import_batches
            SET inserted_rows=?, skipped_rows=?, error_count=?, status=?, notes=?
            WHERE id=?
        """, (int(inserted or 0), int(skipped or 0), len(errors), status,
              sample[:4000] if sample else None, batch_id))
    except Exception:
        pass


def _recent_import_batches(limit=20):
    try:
        return rows(f"""
            SELECT TOP {int(limit)} *
            FROM import_batches
            ORDER BY created_at DESC, id DESC
        """)
    except Exception:
        return []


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
    if text in ('inactive', 'dormant', 'closed', 'close', '0', 'false', 'no'):
        return 0
    if text in ('complete', 'completed', 'paid', '2'):
        return 2
    if text in ('writeoff', 'written_off', 'written off', 'bad', '3'):
        return 3
    return _parse_int(text, default)


def _norm_key(k):
    key = str(k or '').strip().lower()
    key = re.sub(r'[^a-z0-9]+', '_', key).strip('_')
    return re.sub(r'_+', '_', key)


def _clean_group_name(value):
    text = str(value or '').strip()
    m = re.search(r'\((mon|tue|wed|thu|fri|sat|sun|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\)\s*$', text, re.I)
    day = DAYS_MAP.get(m.group(1).lower()) if m else None
    if m:
        text = text[:m.start()].strip()
    return text, day


def _strip_trailing_code(value):
    text = str(value or '').strip()
    if text.endswith(')') and '(' in text:
        prefix, suffix = text.rsplit('(', 1)
        if suffix[:-1].isdigit():
            return prefix.strip()
    return text


def _officer_name_code(value):
    text = str(value or '').strip()
    code = None
    if text.endswith(')') and '(' in text:
        prefix, suffix = text.rsplit('(', 1)
        if suffix[:-1].isdigit():
            code = _parse_int(suffix[:-1], None)
            text = prefix.strip()
    return text, code


def _find_or_create_officer(value):
    name, code = _officer_name_code(value)
    if code is not None:
        existing = row("SELECT id FROM program_officers WHERE code=?", (code,))
        if existing:
            return existing['id']
    if name:
        existing = row("SELECT id FROM program_officers WHERE name LIKE ?", (f'%{name}%',))
        if existing:
            return existing['id']
    fallback = row("SELECT TOP 1 id FROM program_officers WHERE status=1 ORDER BY id")
    if fallback and not name:
        return fallback['id']
    if not name:
        return fallback['id'] if fallback else None
    if code is None:
        code = scalar("SELECT ISNULL(MAX(code),0)+1 FROM program_officers") or 1
    return _imp_insert("INSERT INTO program_officers(name,code,phone) VALUES(?,?,?)", (name, code, ''))


def _find_or_create_group_from_row(r):
    group_name, day_from_name = _clean_group_name(r.get('group_name', '') or r.get('group', '') or r.get('name', ''))
    if not group_name:
        return None
    existing = row("SELECT id FROM groups WHERE name LIKE ?", (f'%{group_name}%',))
    if existing:
        return existing['id']
    officer_id = _find_or_create_officer(r.get('officer_name', '') or r.get('officer', ''))
    if not officer_id:
        fallback = row("SELECT TOP 1 id FROM program_officers WHERE status=1 ORDER BY id")
        officer_id = fallback['id'] if fallback else None
    if not officer_id:
        return None
    day_str = (r.get('meeting_day', '') or '').lower()
    meeting_day = DAYS_MAP.get(day_str, day_from_name or 1)
    formation_date = _parse_date(r.get('formation_date', '') or r.get('admission_date', '')) or date.today()
    meeting_place = (r.get('village', '') or r.get('meeting_place', '') or r.get('location', '')).strip()
    return _imp_insert(
        "INSERT INTO groups(name,meeting_day,program_officer_id,formation_date,meeting_place,status) VALUES(?,?,?,?,?,1)",
        (group_name, meeting_day, officer_id, formation_date, meeting_place or None)
    )


def _split_member_name(value):
    text = str(value or '').strip()
    passbook_no = None
    if text.endswith(')') and '(' in text:
        prefix, suffix = text.rsplit('(', 1)
        if suffix[:-1].isdigit():
            passbook_no = _parse_int(suffix[:-1], None)
            text = prefix.strip()
    father = ''
    if ' / ' in text:
        parts = text.split(' / ', 1)
        text = parts[0].strip()
        father = parts[1].strip()
    return text, father, passbook_no


def _norm(row_dict):
    """Normalise dict keys to lowercase snake_case and AMMS report aliases."""
    aliases = {
        'member_id_no': 'national_id',
        'id_number': 'national_id',
        'ghana_card': 'national_id',
        'nid_number1': 'national_id',
        'nid_number2': 'alt_national_id',
        'client_name': 'name',
        'member_name': 'name',
        'member': 'name',
        'borrower_name': 'name',
        'father_husband_name': 'father_name',
        'center': 'group_name',
        'centre': 'group_name',
        'center_name': 'group_name',
        'centre_name': 'group_name',
        'group': 'group_name',
        'group_name': 'group_name',
        'program_officer': 'officer_name',
        'program_officer_name': 'officer_name',
        'loan_amount': 'disbursed_amount',
        'principal': 'disbursed_amount',
        'principal_amount': 'disbursed_amount',
        'loan_date': 'disbursed_date',
        'disbursement_date': 'disbursed_date',
        'disbursed_date': 'disbursed_date',
        'disbursed_amount_with_interest': 'total_repay_amount',
        'installment_type': 'repayment_frequency',
        'member_passbook_no': 'member_passbook',
        'passbook': 'passbook_no',
        'mobile': 'phone',
        'payment_date': 'payment_date',
        'repayment_date': 'payment_date',
        'collection_date': 'payment_date',
        'trans_date': 'payment_date',
        'transaction_date': 'payment_date',
        'amount_paid': 'amount_paid',
        'paid_amount': 'amount_paid',
        'repayment_amount': 'amount_paid',
        'collection_amount': 'amount_paid',
        'credit': 'amount_paid',
        'loan_id': 'loan_id',
    }
    out = {}
    for k, v in row_dict.items():
        key = aliases.get(_norm_key(k), _norm_key(k))
        out[key] = v
    return out

def _program_defaults(program_id):
    p = row("SELECT * FROM programs WHERE id=?", (program_id,))
    if not p:
        return 24, 0.0
    return _parse_int(p.get('duration_weeks'), 24) or 24, _parse_float(p.get('interest_rate'), 0)

def _add_months(d, months):
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)


def _import_total_installments(r, default_total=24):
    explicit = (_parse_int(r.get('total_installments'), 0) or
                _parse_int(r.get('installments'), 0) or
                _parse_int(r.get('duration_weeks'), 0))
    if explicit > 0:
        return explicit
    duration = _parse_int(r.get('duration', ''), 0)
    # AMMS Duration usually stores months. 6 months = 24 weekly payments.
    if duration == 6:
        return 24
    return default_total or 24


def _loan_numbers(r, program_id, amount):
    duration, default_interest = _program_defaults(program_id)
    total = _import_total_installments(r, duration or 24)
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
        primary = list(data[header_idx])
        secondary = list(data[header_idx + 1]) if header_idx + 1 < len(data) else []
        subheader_terms = {'disbursed_date', 'principal_amount', 'disbursed_amount_with_interest',
                           'firstinstallment_date', 'cheque_number', 'bank_account_bank'}
        has_subheader = len({ _norm_key(v) for v in secondary if v } & subheader_terms) >= 2
        headers = []
        width = max(len(primary), len(secondary))
        for i in range(width):
            pkey = _norm_key(primary[i]) if i < len(primary) else ''
            skey = _norm_key(secondary[i]) if has_subheader and i < len(secondary) else ''
            if skey and (not pkey or pkey.startswith('col') or pkey == 'loan_disbursed'):
                headers.append(skey)
            else:
                headers.append(pkey or skey or f'col{i}')
        start_row = header_idx + (2 if has_subheader else 1)
        result = []
        for r in data[start_row:]:
            if any(v is not None and str(v).strip() for v in r):
                result.append(_norm({headers[i]: (str(v).strip() if v is not None else '')
                                     for i, v in enumerate(r) if i < len(headers)}))
        return result
    else:
        raise ValueError('Only CSV and Excel .xlsx files are supported. Save old .xls files as .xlsx first.')


# â”€â”€ File import handlers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _import_groups(data):
    inserted = skipped = 0
    errors = []
    seen = set()
    for i, r in enumerate(data, 2):
        raw_group = r.get('group_name', '') or r.get('name', '')
        name, day_from_name = _clean_group_name(raw_group)
        if not name:
            errors.append(f'Row {i}: group name is required')
            skipped += 1
            continue
        if name.lower() in seen:
            skipped += 1
            continue
        seen.add(name.lower())
        if scalar("SELECT COUNT(*) FROM groups WHERE name=?", (name,)):
            skipped += 1
            continue
        day_str = (r.get('meeting_day', '') or '').lower()
        meeting_day = DAYS_MAP.get(day_str, day_from_name or 1)
        formation_date = _parse_date(r.get('formation_date', '') or r.get('admission_date', '')) or date.today()
        officer_id = _find_or_create_officer(r.get('officer_name', '') or r.get('officer', ''))
        if not officer_id:
            errors.append(f'Row {i}: no program officer found or available to create group')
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
        raw_name = r.get('name', '').strip()
        name, parsed_father, parsed_pno = _split_member_name(raw_name)
        if not name:
            errors.append(f'Row {i}: name is required')
            skipped += 1
            continue
        national_id = str(r.get('national_id', '') or '').strip()
        if national_id and scalar("SELECT COUNT(*) FROM members WHERE national_id=?", (national_id,)):
            skipped += 1
            continue
        group_name, _day = _clean_group_name(r.get('group_name', '') or r.get('group', ''))
        group_id = _find_or_create_group_from_row(r)
        if not group_id:
            errors.append(f'Row {i}: group "{group_name}" not found and could not be created')
            skipped += 1
            continue
        admission_date = _parse_date(r.get('admission_date', '')) or date.today()
        dob = _parse_date(r.get('date_of_birth', '') or r.get('dob', ''))
        sex = SEX_MAP.get((r.get('sex', '') or '').strip().lower(), 'Female')
        pno_raw = (r.get('passbook_no', '') or r.get('passbook', '')).strip()
        try:
            pno = int(pno_raw) if pno_raw else parsed_pno
        except Exception:
            pno = parsed_pno
        if not pno:
            pno = 1 if DRY_RUN and group_id < 0 else scalar("SELECT ISNULL(MAX(passbook_no),0)+1 FROM members WHERE group_id=?", (group_id,))
        if not national_id:
            if not (DRY_RUN and group_id < 0) and scalar("SELECT COUNT(*) FROM members WHERE group_id=? AND name=?", (group_id, name)):
                skipped += 1
                continue
            national_id = f'IMPORT-{group_id}-{pno}'
        _imp_insert("""
            INSERT INTO members(group_id,passbook_no,name,father_name,national_id,
              date_of_birth,sex,marital_status,religion,education,profession,
              phone,address,admission_date,notes,status,dropout_reason)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (group_id, pno, name,
              r.get('father_name', '') or parsed_father, national_id or None, dob, sex,
              r.get('marital_status', ''), r.get('religion', ''),
              r.get('education', ''), r.get('profession', ''),
              r.get('phone', ''), r.get('address', ''),
              admission_date, r.get('notes', ''),
              _parse_status(r.get('status', ''), 1), r.get('dropout_reason', '')))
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
        nid = (r.get('member_national_id', '') or r.get('national_id', '') or r.get('nid_number1', '')).strip()
        raw_name = r.get('name', '').strip()
        member_name, _father, parsed_pno = _split_member_name(raw_name)
        pbook = (r.get('member_passbook', '') or r.get('passbook_no', '') or (str(parsed_pno) if parsed_pno else '')).strip()
        if nid:
            m = row("SELECT id,group_id FROM members WHERE national_id=?", (nid,))
            if m:
                mid, gid = m['id'], m['group_id']
        if not mid and pbook:
            group_name, _day = _clean_group_name(r.get('group_name', '') or r.get('group', ''))
            if group_name:
                m = row("""
                    SELECT m.id,m.group_id FROM members m
                    JOIN groups g ON g.id=m.group_id
                    WHERE m.passbook_no=? AND g.name LIKE ?
                """, (pbook, f'%{group_name}%'))
            else:
                m = row("SELECT id,group_id FROM members WHERE passbook_no=?", (pbook,))
            if m:
                mid, gid = m['id'], m['group_id']
        if not mid and member_name:
            group_name, _day = _clean_group_name(r.get('group_name', '') or r.get('group', ''))
            if group_name:
                m = row("""
                    SELECT m.id,m.group_id FROM members m
                    JOIN groups g ON g.id=m.group_id
                    WHERE m.name LIKE ? AND g.name LIKE ?
                """, (f'%{member_name}%', f'%{group_name}%'))
            else:
                m = row("SELECT TOP 1 id,group_id FROM members WHERE name LIKE ?", (f'%{member_name}%',))
            if m:
                mid, gid = m['id'], m['group_id']
        if not mid:
            errors.append(f'Row {i}: member not found (use national_id, passbook_no, or matching borrower/group name)')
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
        total_repay_amount = _parse_float(r.get('total_repay_amount', ''), 0)
        if total_repay_amount > amount and not r.get('interest_rate'):
            r['interest_rate'] = round(((total_repay_amount - amount) / amount) * 100, 4)
        cycle      = _parse_int(r.get('cycle', ''), 1)
        status     = _parse_status(r.get('status', ''), 1)
        total, interest, service_charge, inst_amount = _loan_numbers(r, pid, amount)
        default_outstanding = round(amount + (amount * interest / 100.0), 2)
        outstanding = _parse_float(r.get('outstanding', ''), default_outstanding)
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

        first_due = (_parse_date(r.get('firstinstallment_date', '')) or
                     _parse_date(r.get('first_installment_date', '')))
        if not first_due:
            first_due = disbursed_date + (timedelta(days=30) if freq == 'MONTHLY' else timedelta(days=7))
        due = first_due
        total_repay = round(amount + (amount * interest / 100.0), 2)
        for n in range(1, total + 1):
            sched_amt = inst_amount if n < total else round(total_repay - inst_amount * (total - 1), 2)
            _imp_insert("""
                INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount,paid_amount,status)
                VALUES(?,?,?,?,0,0)
            """, (lid, n, due, sched_amt))
            due = _add_months(due, 1) if freq == 'MONTHLY' else due + timedelta(weeks=1)

        inserted += 1
    return inserted, skipped, errors


def _find_member_for_import_row(r):
    nid = (r.get('member_national_id', '') or r.get('national_id', '') or r.get('nid_number1', '')).strip()
    raw_name = (r.get('name', '') or r.get('member_name', '') or r.get('borrower_name', '')).strip()
    member_name, _father, parsed_pno = _split_member_name(raw_name)
    pbook = (r.get('member_passbook', '') or r.get('passbook_no', '') or (str(parsed_pno) if parsed_pno else '')).strip()
    if nid:
        m = _conn_row("SELECT id,group_id,name,passbook_no,national_id FROM members WHERE national_id=?", (nid,))
        if m:
            return m
    group_name, _day = _clean_group_name(r.get('group_name', '') or r.get('group', ''))
    if pbook:
        if group_name:
            m = _conn_row("""
                SELECT m.id,m.group_id,m.name,m.passbook_no,m.national_id FROM members m
                JOIN groups g ON g.id=m.group_id
                WHERE m.passbook_no=? AND g.name LIKE ?
            """, (pbook, f'%{group_name}%'))
        else:
            m = _conn_row("SELECT id,group_id,name,passbook_no,national_id FROM members WHERE passbook_no=?", (pbook,))
        if m:
            return m
    if member_name:
        if group_name:
            m = _conn_row("""
                SELECT TOP 1 m.id,m.group_id,m.name,m.passbook_no,m.national_id FROM members m
                JOIN groups g ON g.id=m.group_id
                WHERE m.name LIKE ? AND g.name LIKE ?
                ORDER BY m.id DESC
            """, (f'%{member_name}%', f'%{group_name}%'))
        else:
            m = _conn_row("SELECT TOP 1 id,group_id,name,passbook_no,national_id FROM members WHERE name LIKE ? ORDER BY id DESC", (f'%{member_name}%',))
        if m:
            return m
    return None


def _find_loan_for_import_repayment(r):
    loan_id = _parse_int(r.get('loan_id', ''), 0)
    if loan_id:
        loan = _conn_row("SELECT * FROM loan_accounts WHERE id=?", (loan_id,))
        if loan:
            return loan
    member = _find_member_for_import_row(r)
    if not member:
        return None
    loan = _conn_row("""
        SELECT TOP 1 * FROM loan_accounts
        WHERE member_id=? AND status=1
        ORDER BY disbursed_date DESC, id DESC
    """, (member['id'],))
    if loan:
        return loan
    return _conn_row("""
        SELECT TOP 1 * FROM loan_accounts
        WHERE member_id=?
        ORDER BY disbursed_date DESC, id DESC
    """, (member['id'],))


def _apply_import_repayment(loan, amount, payment_date):
    if DRY_RUN:
        return
    loan_id = loan['id']
    remaining = float(amount)
    pending = _conn_rows("""
        SELECT * FROM loan_schedule
        WHERE loan_id=? AND status != 1
        ORDER BY installment_no
    """, (loan_id,))
    for sched in pending:
        if remaining <= 0:
            break
        due_amt = float(sched['installment_amount'] or 0) - float(sched['paid_amount'] or 0)
        if due_amt <= 0:
            continue
        applied = min(remaining, due_amt)
        new_paid = round(float(sched['paid_amount'] or 0) + applied, 2)
        inst_amt = float(sched['installment_amount'] or 0)
        new_status = 1 if new_paid >= inst_amt else 2
        _imp_execute("""
            UPDATE loan_schedule SET paid_amount=?, status=?,
              paid_date=CASE WHEN ?=1 THEN ? ELSE paid_date END
            WHERE id=?
        """, (new_paid, new_status, new_status, payment_date, sched['id']))
        remaining -= applied

    total_paid = float(_conn_scalar("SELECT ISNULL(SUM(paid_amount),0) FROM loan_schedule WHERE loan_id=?", (loan_id,)) or 0)
    total_due = float(_conn_scalar("SELECT ISNULL(SUM(installment_amount),0) FROM loan_schedule WHERE loan_id=?", (loan_id,)) or 0)
    if total_due <= 0:
        disbursed = float(loan.get('disbursed_amount') or 0)
        interest = float(loan.get('interest_rate') or 0)
        total_due = disbursed + (disbursed * interest / 100)
    outstanding = max(0, round(total_due - total_paid, 2))
    overdue_amt = float(_conn_scalar("""
        SELECT ISNULL(SUM(installment_amount - paid_amount), 0)
        FROM loan_schedule
        WHERE loan_id=? AND due_date < GETDATE() AND status != 1
    """, (loan_id,)) or 0)
    pending_count = int(_conn_scalar("SELECT COUNT(*) FROM loan_schedule WHERE loan_id=? AND status != 1", (loan_id,)) or 0)
    new_status = 2 if pending_count == 0 else 1
    _imp_execute("UPDATE loan_accounts SET outstanding=?, overdue_amount=?, status=? WHERE id=?",
                 (outstanding, overdue_amt, new_status, loan_id))
    _imp_insert("""
        INSERT INTO loan_transactions(loan_id, trans_date, credit, description, created_by)
        VALUES(?,?,?,?,?)
    """, (loan_id, payment_date, amount, 'Repayment history import', 'import'))


def _import_repayments(data):
    inserted = skipped = 0
    errors = []
    for i, r in enumerate(data, 2):
        row_text = ' '.join(str(v or '') for v in r.values()).strip().lower()
        if not row_text or row_text.startswith('total') or ' total ' in f' {row_text} ':
            skipped += 1
            continue
        tx_type = str(r.get('type', '') or '').strip().upper()
        if tx_type and tx_type != 'LOAN COLLECTION':
            skipped += 1
            continue
        amount = _parse_float(r.get('amount_paid', '') or r.get('amount', '') or r.get('credit', ''), 0)
        if amount <= 0:
            errors.append(f'Row {i}: amount_paid must be > 0')
            skipped += 1
            continue
        payment_date = (_parse_date(r.get('payment_date', '')) or
                        _parse_date(r.get('date', '')) or date.today())
        loan = _find_loan_for_import_repayment(r)
        if not loan:
            errors.append(f'Row {i}: loan not found (use loan_id, national_id, passbook_no, or borrower/group name)')
            skipped += 1
            continue
        outstanding = float(loan.get('outstanding') or 0)
        if outstanding <= 0 and not DRY_RUN:
            skipped += 1
            continue
        post_amount = amount if outstanding <= 0 else min(amount, outstanding)
        _apply_import_repayment(loan, post_amount, payment_date)
        inserted += 1
    return inserted, skipped, errors


def _find_or_create_security_account(member_id, opened_date):
    prog = (_conn_row("SELECT TOP 1 id FROM programs WHERE type='SECURITY' AND is_active=1 ORDER BY id") or
            _conn_row("SELECT TOP 1 id FROM programs WHERE name LIKE '%SECURITY%' ORDER BY id"))
    if not prog:
        return None
    acct = _conn_row("""
        SELECT TOP 1 id,balance FROM savings_accounts
        WHERE member_id=? AND program_id=? AND status=1
        ORDER BY id DESC
    """, (member_id, prog['id']))
    if acct:
        return acct['id']
    return _imp_insert("""
        INSERT INTO savings_accounts(member_id,program_id,opened_date,balance,status,minimum_deposit)
        VALUES(?,?,?,?,1,0)
    """, (member_id, prog['id'], opened_date, 0))


def _import_security_deposits(data):
    inserted = skipped = 0
    errors = []
    for i, r in enumerate(data, 2):
        row_text = ' '.join(str(v or '') for v in r.values()).strip().lower()
        if not row_text or row_text.startswith('total') or ' total ' in f' {row_text} ':
            skipped += 1
            continue
        tx_type = str(r.get('type', '') or '').strip().upper()
        if tx_type and tx_type != 'SECURITY DEPOSIT':
            skipped += 1
            continue
        credit = _parse_float(r.get('amount_paid', '') or r.get('credit', ''), 0)
        debit = _parse_float(r.get('debit', ''), 0)
        if credit <= 0 and debit <= 0:
            errors.append(f'Row {i}: credit or debit amount is required')
            skipped += 1
            continue
        trans_date = (_parse_date(r.get('payment_date', '')) or
                      _parse_date(r.get('date', '')) or date.today())
        member = _find_member_for_import_row(r)
        if not member:
            errors.append(f'Row {i}: member not found (use national_id, passbook_no, or member/group name)')
            skipped += 1
            continue
        acct_id = _find_or_create_security_account(member['id'], trans_date)
        if not acct_id:
            errors.append(f'Row {i}: no active SECURITY program found. Create a Security Deposit program first.')
            skipped += 1
            continue
        _imp_insert("""
            INSERT INTO savings_transactions(account_id,trans_date,debit,credit,description,created_by)
            VALUES(?,?,?,?,?,?)
        """, (acct_id, trans_date, debit, credit, 'Security deposit import', 'import'))
        _imp_execute("""
            UPDATE savings_accounts
            SET balance = ISNULL(balance,0) + ? - ?
            WHERE id=?
        """, (credit, debit, acct_id))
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
    return render_template('import_data.html', import_history=_recent_import_batches())


@app.route('/admin/import/file', methods=['POST'])
@login_required
@admin_required
def import_file():
    global DRY_RUN, DRY_RUN_ID, CURRENT_IMPORT_BATCH_ID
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
        'repayments': _import_repayments,
        'security_deposits': _import_security_deposits,
        'savings': _import_savings,
    }
    if entity not in handlers:
        flash('Unknown entity type.', 'danger')
        return redirect(url_for('import_data'))
    if not dry_run:
        payload = {'entity': entity, 'filename': f.filename, 'rows': len(data)}
        if not request_or_consume_approval('DATA_IMPORT', 'import', 0,
                                           f'Import {len(data)} row(s) into {entity} from {f.filename}', payload):
            return redirect(url_for('import_data'))
    batch_id = None
    try:
        DRY_RUN = dry_run
        DRY_RUN_ID = -1
        if not dry_run:
            batch_id = _record_import_batch('file', entity, f.filename, dry_run, len(data), 0, 0, [], status='RUNNING')
            CURRENT_IMPORT_BATCH_ID = batch_id
        with _import_scope():
            ins, skp, errs = handlers[entity](data)
        if dry_run:
            _record_import_batch('file', entity, f.filename, dry_run, len(data), ins, skp, errs,
                                 status='VALIDATED')
        else:
            _update_import_batch(batch_id, ins, skp, errs, status='COMPLETED')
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
        if batch_id:
            _update_import_batch(batch_id, 0, 0, [str(e)], status='FAILED')
        else:
            _record_import_batch('file', entity or 'unknown', f.filename if f else None, dry_run,
                                 len(data) if 'data' in locals() else 0, 0, 0, [str(e)], status='FAILED')
        flash(f'Import failed - all changes rolled back: {e}', 'danger')
    finally:
        DRY_RUN = False
        CURRENT_IMPORT_BATCH_ID = None
    return redirect(url_for('import_data'))


@app.route('/admin/import/batches/<int:id>/rollback', methods=['POST'])
@login_required
@admin_required
def import_batch_rollback(id):
    batch = row("SELECT * FROM import_batches WHERE id=?", (id,))
    if not batch:
        flash('Import batch not found.', 'danger')
        return redirect(url_for('import_data'))
    if batch.get('dry_run'):
        flash('Validation-only batches do not insert data and cannot be rolled back.', 'warning')
        return redirect(url_for('import_data'))
    if batch.get('status') == 'ROLLED_BACK':
        flash('This import batch has already been rolled back.', 'warning')
        return redirect(url_for('import_data'))
    if batch.get('status') not in ('COMPLETED', 'FAILED'):
        flash('Only completed or failed import batches can be rolled back.', 'danger')
        return redirect(url_for('import_data'))

    note = request.form.get('rollback_note', '').strip()
    payload = {'batch_id': id, 'source': batch.get('source'), 'entity': batch.get('entity'), 'note': note}
    if not request_or_consume_approval('IMPORT_ROLLBACK', 'import_batch', id,
                                       f'Rollback import batch #{id} ({batch.get("entity")})', payload):
        return redirect(url_for('import_data'))

    delete_order = [
        'loan_schedule', 'loan_transactions', 'savings_transactions', 'group_fund_transactions',
        'loan_accounts', 'savings_accounts', 'members', 'groups', 'program_officers'
    ]
    deleted = []
    try:
        with db_transaction() as c:
            for table in delete_order:
                cnt = scalar(f"SELECT COUNT(*) FROM {table} WHERE source_import_batch_id=?", (id,)) or 0
                if cnt:
                    _execute_c(c, f"DELETE FROM {table} WHERE source_import_batch_id=?", (id,))
                    deleted.append(f'{table}:{cnt}')
            _execute_c(c, """
                UPDATE import_batches
                SET status='ROLLED_BACK', rolled_back_by=?, rolled_back_at=GETDATE(), rollback_note=?
                WHERE id=?
            """, (session.get('username'), note[:500] if note else None, id))
    except Exception as e:
        flash(f'Rollback blocked. Some imported records already have dependent activity: {e}', 'danger')
        return redirect(url_for('import_data'))

    log_action('import_rollback', f'Batch #{id}: {", ".join(deleted) or "nothing to delete"}')
    flash(f'Import batch #{id} rolled back. {", ".join(deleted) or "No stamped rows found."}', 'success')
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
    global AMMS_MEMBER_MAP, CURRENT_IMPORT_BATCH_ID
    AMMS_MEMBER_MAP = {}
    server       = request.form.get('server', '.').strip() or '.'
    database     = request.form.get('database', 'MMS').strip() or 'MMS'
    tbl_groups   = request.form.get('tbl_groups', '').strip()
    tbl_members  = request.form.get('tbl_members', '').strip()
    tbl_loans    = request.form.get('tbl_loans', '').strip()
    tbl_schedule = request.form.get('tbl_schedule', '').strip()
    tbl_savings  = request.form.get('tbl_savings', '').strip()
    payload = {'server': server, 'database': database, 'groups': tbl_groups, 'members': tbl_members, 'loans': tbl_loans, 'schedule': tbl_schedule, 'savings': tbl_savings}
    if not request_or_consume_approval('AMMS_DIRECT_IMPORT', 'import', 0,
                                       f'AMMS direct import from {server}/{database}', payload):
        return redirect(url_for('import_data'))
    batch_id = _record_import_batch('amms_direct', 'multiple', f'{server}/{database}', False, 0, 0, 0, [], status='RUNNING')
    CURRENT_IMPORT_BATCH_ID = batch_id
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
        notes = '; '.join(f'{entity}: {result}' for entity, result in results.items())
        _update_import_batch(batch_id, 0, 0, [], status='COMPLETED', notes=notes)
        log_action('amms_import', f'server={server} db={database}')
        for entity, result in results.items():
            flash(f'{entity}: {result}', 'success')
        if not results:
            flash('Nothing selected to import.', 'warning')
    except Exception as e:
        _update_import_batch(batch_id, 0, 0, [str(e)], status='FAILED')
        flash(f'AMMS import failed: {e}', 'danger')
    finally:
        CURRENT_IMPORT_BATCH_ID = None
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
            safe_logical = str(logical).replace("'", "''")
            safe_dest = dest.replace("'", "''")
            moves.append(f"MOVE N'{safe_logical}' TO N'{safe_dest}'")

        move_sql = ', '.join(moves)
        safe_bak = bak_path.replace("'", "''")
        cur.execute(f"RESTORE DATABASE [{temp_db}] FROM DISK=N'{safe_bak}' WITH {move_sql}, REPLACE, RECOVERY")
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
    global AMMS_MEMBER_MAP, CURRENT_IMPORT_BATCH_ID
    AMMS_MEMBER_MAP = {}
    temp_db      = (request.form.get('temp_db', '') or 'MFI_temp_import').strip()
    tbl_groups   = request.form.get('tbl_groups', '').strip()
    tbl_members  = request.form.get('tbl_members', '').strip()
    tbl_loans    = request.form.get('tbl_loans', '').strip()
    tbl_schedule = request.form.get('tbl_schedule', '').strip()
    tbl_savings  = request.form.get('tbl_savings', '').strip()

    payload = {'temp_db': temp_db, 'groups': tbl_groups, 'members': tbl_members, 'loans': tbl_loans, 'schedule': tbl_schedule, 'savings': tbl_savings}
    if not request_or_consume_approval('AMMS_BACKUP_IMPORT', 'import', 0,
                                       f'AMMS backup import from {temp_db}', payload):
        _backup_drop_temp(temp_db)
        return redirect(url_for('import_data'))
    batch_id = _record_import_batch('amms_backup', 'multiple', temp_db, False, 0, 0, 0, [], status='RUNNING')
    CURRENT_IMPORT_BATCH_ID = batch_id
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

        notes = '; '.join(f'{entity}: {result}' for entity, result in results.items())
        _update_import_batch(batch_id, 0, 0, [], status='COMPLETED', notes=notes)
        log_action('backup_import', f'temp_db={temp_db}')
        for entity, result in results.items():
            flash(f'{entity}: {result}', 'success')
        if not results:
            flash('Nothing selected to import.', 'warning')

    except Exception as e:
        _update_import_batch(batch_id, 0, 0, [str(e)], status='FAILED')
        flash(f'Import from backup failed: {e}', 'danger')
    finally:
        CURRENT_IMPORT_BATCH_ID = None
        _backup_drop_temp(temp_db)

    return redirect(url_for('import_data'))
