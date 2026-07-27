from app import (app, row, rows, scalar, execute, insert, db_transaction,
                  _insert_c, _execute_c, log_action, login_required, admin_required,
                  manager_required, cash_ops_required, my_officer_id, add_months, _apply_loan_repayment,
                  request_or_consume_approval,
                  _auto_post)
from flask import render_template, request, redirect, url_for, session, flash
from datetime import date, datetime, timedelta
from decimal import Decimal
import os, base64


def _registration_wait_error(member, disbursed_date):
    """Return an error message if member has not completed the 14-day wait."""
    admission = member.get('admission_date') if member else None
    if not admission:
        return 'Member admission date is missing. Update the member record before disbursing a loan.'

    if hasattr(admission, 'date') and not isinstance(admission, date):
        admission = admission.date()
    elif isinstance(admission, str):
        admission = datetime.strptime(admission[:10], '%Y-%m-%d').date()

    disb_date = datetime.strptime(str(disbursed_date)[:10], '%Y-%m-%d').date()
    eligible_date = admission + timedelta(days=14)
    if disb_date < eligible_date:
        return (
            f'Member was admitted on {admission.isoformat()}. Loans can only be '
            f'disbursed after 14 days, from {eligible_date.isoformat()}.'
        )
    return None


# ── Group Loans ───────────────────────────────────────────────────────────────

def _disbursement_credit_gl(disbursement_method, bank_entity_id):
    """Return the GL account code credited when a loan is disbursed."""
    method = (disbursement_method or 'CHEQUE').upper()
    if method == 'CASH':
        return '1001'
    if bank_entity_id:
        bank = row("""
            SELECT ga.code
            FROM business_entities be
            LEFT JOIN gl_accounts ga ON ga.id=be.gl_account_id
            WHERE be.id=? AND be.is_active=1
        """, (bank_entity_id,))
        if bank and bank.get('code'):
            return bank['code']
    return '1002'


def _active_banks():
    return rows("""
        SELECT id, name, account_number, branch
        FROM business_entities
        WHERE is_active=1 AND entity_type IN ('BANK','RURAL_BANK')
        ORDER BY name
    """)


def _save_loan_photo(mid):
    photo_data = request.form.get('photo_data', '')
    if not (photo_data.startswith('data:image/') and ',' in photo_data):
        return
    try:
        header, encoded = photo_data.split(',', 1)
        ext = 'jpg' if 'jpeg' in header or 'jpg' in header else 'png'
        filename = f'member_{mid}.{ext}'
        photo_dir = os.path.join(app.root_path, 'static', 'member_photos')
        os.makedirs(photo_dir, exist_ok=True)
        with open(os.path.join(photo_dir, filename), 'wb') as f:
            f.write(base64.b64decode(encoded))
        execute("UPDATE members SET photo=? WHERE id=?", (filename, mid))
    except Exception:
        flash('Loan saved, but photo could not be decoded. Please retake it from the member profile.', 'warning')


def _create_group_loan_atomic(mid, mem, program_id, amount, rate, total, sc, ddate,
                              purpose, laf_number, cheque_number, grace_period,
                              monthly_income, disb_method, bank_entity_id, cycle,
                              total_repay, inst_amount, sec_prog, ins_rate, username):
    grp = row("SELECT meeting_day FROM groups WHERE id=?", (mem['group_id'],))
    meeting_day = grp['meeting_day'] if grp else 1
    start = datetime.strptime(ddate, '%Y-%m-%d').date()
    days_ahead = (meeting_day - 1) - start.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    due = start + timedelta(days=days_ahead) + timedelta(weeks=1)
    holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))
    gf_weekly = float(round(Decimal(str(inst_amount)) * Decimal('0.05'), 2))
    ins_amount = round(amount * ins_rate / 100, 2)

    with db_transaction() as c:
        lid = _insert_c(c, """
            INSERT INTO loan_accounts(member_id,group_id,program_id,cycle,
              disbursed_amount,service_charge,interest_rate,disbursed_date,
              installment_amount,total_installments,outstanding,purpose,
              laf_number,cheque_number,grace_period,monthly_income,
              disbursement_method,bank_entity_id,approval_status,recommended_by,approved_by,approved_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,GETDATE())
        """, (mid, mem['group_id'], program_id, cycle, amount, sc, rate, ddate,
              inst_amount, total, total_repay, purpose, laf_number, cheque_number,
              grace_period, monthly_income, disb_method, bank_entity_id,
              'DISBURSED', username, username))

        def next_non_holiday(d):
            while d.isoformat() in holiday_set:
                d += timedelta(weeks=1)
            return d

        for i in range(1, total + 1):
            inst = inst_amount if i < total else round(total_repay - inst_amount * (total - 1), 2)
            safe_due = next_non_holiday(due)
            _insert_c(c, "INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount) VALUES(?,?,?,?)",
                      (lid, i, safe_due.isoformat(), inst))
            due = due + timedelta(weeks=1)

        txn_id = _insert_c(c, "INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
                           (lid, ddate, amount, 'Loan Disbursement', username))
        credit_gl = _disbursement_credit_gl(disb_method, bank_entity_id)
        _auto_post('1101', credit_gl, amount, ddate, f'LN{lid}-T{txn_id}',
                   f'Group loan disbursement - Loan #{lid}', conn=c, strict=True)

        if sec_prog:
            sec_acct = row("SELECT id FROM savings_accounts WHERE member_id=? AND program_id=? AND status=1",
                           (mid, sec_prog['id']))
            if not sec_acct:
                _insert_c(c, "INSERT INTO savings_accounts(member_id,program_id,opened_date,minimum_deposit) VALUES(?,?,?,?)",
                          (mid, sec_prog['id'], ddate, 0))

        if ins_amount > 0:
            _insert_c(c, "INSERT INTO fee_transactions(member_id,loan_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?,?)",
                      (mid, lid, 'LOAN_INSURANCE', ins_amount, ddate, username))
            _auto_post('1001', '4105', ins_amount, ddate, f'LN{lid}-INS',
                       f'Insurance premium - Loan #{lid}', conn=c, strict=True)

        _execute_c(c, "UPDATE loan_accounts SET group_fund_weekly=? WHERE id=?", (gf_weekly, lid))

    return lid, gf_weekly


def _create_individual_loan_atomic(mid, program_id, amount, rate, total, sc, ddate,
                                   purpose, freq, cheque_number, disb_method,
                                   bank_entity_id, cycle, total_repay, inst_amount,
                                   ins_rate, username):
    holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))
    start_d = datetime.strptime(ddate, '%Y-%m-%d').date()
    ins_amount = round(amount * ins_rate / 100, 2)

    def next_non_holiday_from(d):
        while d.isoformat() in holiday_set:
            d += timedelta(weeks=1)
        return d

    with db_transaction() as c:
        lid = _insert_c(c, """
            INSERT INTO loan_accounts
              (member_id,group_id,program_id,cycle,disbursed_amount,service_charge,
               interest_rate,disbursed_date,installment_amount,total_installments,
               outstanding,purpose,loan_type,repayment_frequency,cheque_number,
               disbursement_method,bank_entity_id,approval_status,recommended_by,approved_by,approved_at)
            VALUES (?,NULL,?,?,?,?,?,?,?,?,?,?,'INDIVIDUAL',?,?,?,?,?,?,?,GETDATE())
        """, (mid, program_id, cycle, amount, sc, rate, ddate, inst_amount, total,
              total_repay, purpose, freq, cheque_number, disb_method, bank_entity_id,
              'DISBURSED', username, username))

        due = next_non_holiday_from(add_months(start_d, 1) if freq == 'MONTHLY'
                                    else start_d + timedelta(weeks=1))
        for i in range(1, total + 1):
            inst = inst_amount if i < total else round(total_repay - inst_amount * (total - 1), 2)
            _insert_c(c, "INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount) VALUES(?,?,?,?)",
                      (lid, i, due.isoformat(), inst))
            due = next_non_holiday_from(add_months(due, 1) if freq == 'MONTHLY'
                                        else due + timedelta(weeks=1))

        txn_id = _insert_c(c, "INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
                           (lid, ddate, amount, 'Individual Loan Disbursement', username))
        credit_gl = _disbursement_credit_gl(disb_method, bank_entity_id)
        _auto_post('1102', credit_gl, amount, ddate, f'LN{lid}-T{txn_id}',
                   f'Individual loan disbursement - Loan #{lid}', conn=c, strict=True)

        if ins_amount > 0:
            _insert_c(c, "INSERT INTO fee_transactions(member_id,loan_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?,?)",
                      (mid, lid, 'LOAN_INSURANCE', ins_amount, ddate, username))
            _auto_post('1001', '4105', ins_amount, ddate, f'LN{lid}-INS',
                       f'Insurance premium - Loan #{lid}', conn=c, strict=True)

    return lid


GROUP_LOAN_INTEREST_RATE = 20.0
GROUP_LOAN_INSTALLMENTS = 24

PER_PAGE = 50

@app.route('/loans')
@login_required
def loans():
    q    = request.args.get('q', '')
    st   = request.args.get('status', '1')
    page = max(1, request.args.get('page', 1, type=int))
    oid  = my_officer_id()
    officer_clause = "AND g.program_officer_id = ?" if oid else ""
    where_params = [f'%{q}%', f'%{q}%', st, st] + ([oid] if oid else [])
    total = scalar(f"""
        SELECT COUNT(*)
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        WHERE (m.name LIKE ? OR m.national_id LIKE ?)
          AND (? = '' OR la.status = ?)
          {officer_clause}
    """, where_params) or 0
    pages  = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page   = min(page, pages)
    offset = (page - 1) * PER_PAGE
    data = rows(f"""
        SELECT la.*, m.name AS member_name, m.passbook_no,
               g.name AS group_name, p.name AS program_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        JOIN programs p ON p.id=la.program_id
        WHERE (m.name LIKE ? OR m.national_id LIKE ?)
          AND (? = '' OR la.status = ?)
          {officer_clause}
        ORDER BY la.disbursed_date DESC
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
    """, where_params + [offset, PER_PAGE])
    return render_template('loans.html', loans=data, q=q, status=st,
                           page=page, pages=pages, total=total)


@app.route('/loans/new', methods=['GET', 'POST'])
@login_required
@manager_required
def loan_new():
    member_id = request.args.get('member_id')
    oid = my_officer_id()
    officer_clause = "AND g.program_officer_id = ?" if oid else ""
    members_list = rows(f"""
        SELECT m.id, m.name, m.passbook_no, g.name AS group_name,
               g.id AS group_id, g.meeting_day
        FROM members m JOIN groups g ON g.id=m.group_id
        WHERE m.status=1 {officer_clause}
        ORDER BY g.name, m.passbook_no
    """, ([oid] if oid else []))
    loan_programs = rows("SELECT * FROM programs WHERE type='LOAN' AND is_active=1 ORDER BY name")
    banks = _active_banks()

    sec_prog_id = scalar("SELECT id FROM programs WHERE type='SECURITY' AND is_active=1")
    member_security = {}
    if sec_prog_id:
        for m in members_list:
            cycle_next = (scalar("SELECT ISNULL(MAX(cycle),0)+1 FROM loan_accounts WHERE member_id=?",
                                 (m['id'],)) or 1)
            bal = float(scalar("""
                SELECT ISNULL(SUM(balance),0) FROM savings_accounts
                WHERE member_id=? AND program_id=? AND status=1
            """, (m['id'], sec_prog_id)) or 0)
            member_security[m['id']] = {'cycle': cycle_next, 'balance': bal}

    if request.method == 'POST':
        mid    = int(request.form['member_id'])
        mem    = row("SELECT * FROM members WHERE id=?", (mid,))
        prog   = row("SELECT * FROM programs WHERE id=?", (request.form['program_id'],))
        amount = float(request.form['disbursed_amount'])
        rate   = GROUP_LOAN_INTEREST_RATE
        total  = GROUP_LOAN_INSTALLMENTS
        sc     = float(request.form.get('service_charge', 0))
        ddate  = request.form['disbursed_date']
        purpose = request.form.get('purpose', '')

        laf_number     = request.form.get('laf_number',    '').strip() or None
        cheque_number  = request.form.get('cheque_number', '').strip() or None
        disb_method    = request.form.get('disbursement_method', 'CHEQUE').upper()
        bank_entity_id = request.form.get('bank_entity_id', type=int)
        grace_period   = int(request.form.get('grace_period', 0) or 0)
        monthly_income = float(request.form.get('monthly_income') or 0) or None
        size_override = request.form.get('size_override') == '1'
        size_override_reason = request.form.get('size_override_reason', '').strip()

        total_repay = amount + (amount * rate / 100)
        inst_amount = round(total_repay / total, 2)
        cycle = (scalar("SELECT ISNULL(MAX(cycle),0)+1 FROM loan_accounts WHERE member_id=?", (mid,)) or 1)

        def _loan_form_err(msg):
            flash(msg, 'danger')
            return render_template('loan_form.html', members=members_list,
                                   programs=loan_programs, member_id=str(mid),
                                   member_security=member_security,
                                   banks=banks,
                                   today=date.today().isoformat())

        if disb_method not in ('CHEQUE', 'CASH'):
            return _loan_form_err('Select a valid disbursement method.')
        if disb_method == 'CHEQUE':
            if not bank_entity_id:
                return _loan_form_err('Select the bank before issuing a cheque.')
            if not cheque_number:
                return _loan_form_err('Enter the cheque number before disbursing by cheque.')

        if row("SELECT id FROM loan_accounts WHERE member_id=? AND status=1", (mid,)):
            return _loan_form_err('This member already has an active loan. Repay or close it before disbursing a new one.')

        group_size = int(scalar("SELECT COUNT(*) FROM members WHERE group_id=? AND status=1", (mem['group_id'],)) or 0)
        min_members = int(scalar("SELECT ISNULL(min_members,10) FROM groups WHERE id=?", (mem['group_id'],)) or 10)
        if group_size < min_members and not size_override:
            return _loan_form_err(
                f'Group loan blocked. This group has {group_size} active member(s); '
                f'at least {min_members} are normally required. Manager/admin can override with a reason.'
            )
        if group_size < min_members and size_override and not size_override_reason:
            return _loan_form_err('Enter the manager/admin override reason for disbursing below the group minimum.')

        wait_err = _registration_wait_error(mem, ddate)
        if wait_err:
            return _loan_form_err(wait_err)

        solidarity_fails = rows("""
            SELECT DISTINCT m2.name
            FROM loan_accounts la2
            JOIN members m2 ON m2.id = la2.member_id
            WHERE la2.group_id = ? AND la2.member_id != ? AND la2.status = 1
              AND la2.overdue_amount > 0
              AND EXISTS (
                  SELECT 1 FROM loan_schedule s2
                  WHERE s2.loan_id = la2.id AND s2.status != 1
                    AND s2.due_date < ? AND DATEDIFF(day, s2.due_date, ?) > 28
              )
        """, (mem['group_id'], mid, ddate, ddate))
        if solidarity_fails:
            names = ', '.join(r['name'] for r in solidarity_fails)
            return _loan_form_err(
                f'Group solidarity check failed — {len(solidarity_fails)} member(s) '
                f'have overdue > 4 weeks: {names}. Resolve overdue before disbursing to this group.')

        if cycle == 1 and prog and prog.get('max_loan_amount'):
            if amount > float(prog['max_loan_amount']):
                return _loan_form_err(
                    f'Loan amount exceeds the cycle-1 program ceiling of {float(prog["max_loan_amount"]):,.2f}.')
        elif cycle > 1:
            prev = row("SELECT disbursed_amount FROM loan_accounts WHERE member_id=? AND cycle=? ORDER BY id DESC",
                       (mid, cycle - 1))
            if prev and amount > float(prev['disbursed_amount']) * 1.5:
                cap = float(prev['disbursed_amount']) * 1.5
                return _loan_form_err(
                    f'Loan exceeds cycle {cycle} ceiling — max is 150% of cycle {cycle-1} amount: {cap:,.2f}.')

        sec_required_pct = Decimal('0.10') if cycle == 1 else Decimal('0.15')
        sec_required_amt = round(Decimal(str(amount)) * sec_required_pct, 2)
        sec_pct_label    = '10%' if cycle == 1 else '15%'
        sec_prog = row("SELECT id FROM programs WHERE type='SECURITY' AND is_active=1")
        sec_balance = Decimal('0')
        if sec_prog:
            sec_balance = Decimal(str(
                scalar("SELECT ISNULL(SUM(balance), 0) FROM savings_accounts WHERE member_id=? AND program_id=? AND status=1",
                       (mid, sec_prog['id'])) or 0))

        if sec_balance < sec_required_amt:
            shortfall = sec_required_amt - sec_balance
            flash(f'Disbursement blocked. Security deposit balance is {float(sec_balance):,.2f} but cycle {cycle} '
                  f'requires {sec_pct_label} of loan = {float(sec_required_amt):,.2f}. '
                  f'Shortfall: {float(shortfall):,.2f}. Please top up the security account first.', 'danger')
            return render_template('loan_form.html', members=members_list,
                                   programs=loan_programs, member_id=member_id,
                                   member_security=member_security,
                                   banks=banks, today=date.today().isoformat())

        try:
            lid, gf_weekly = _create_group_loan_atomic(
                mid, mem, request.form['program_id'], amount, rate, total, sc, ddate,
                purpose, laf_number, cheque_number, grace_period, monthly_income,
                disb_method, bank_entity_id, cycle, total_repay, inst_amount,
                sec_prog, float(request.form.get('insurance_rate') or 0), session['username']
            )
        except Exception as e:
            flash(f'Disbursement failed. Nothing was saved because one posting failed: {e}', 'danger')
            return render_template('loan_form.html', members=members_list,
                                   programs=loan_programs, member_id=member_id,
                                   member_security=member_security,
                                   banks=banks, today=date.today().isoformat())

        if group_size < min_members and size_override:
            execute("""
                UPDATE loan_accounts
                SET approval_note=?
                WHERE id=?
            """, (f'Group size override: {group_size}/{min_members}. Reason: {size_override_reason}', lid))
            log_action('group_size_override', f'Loan {lid}: {group_size}/{min_members} - {size_override_reason}')

        _save_loan_photo(mid)
        log_action('disburse_loan', f'Member {mid}, Amount {amount}, Cycle {cycle}')
        flash(f'Loan disbursed successfully. Group fund: {gf_weekly:,.2f}/week.', 'success')
        return redirect(url_for('loan_detail', id=lid))

        lid = insert("""
            INSERT INTO loan_accounts(member_id,group_id,program_id,cycle,
              disbursed_amount,service_charge,interest_rate,disbursed_date,
              installment_amount,total_installments,outstanding,purpose,
              laf_number,cheque_number,grace_period,monthly_income,
              disbursement_method,bank_entity_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (mid, mem['group_id'], request.form['program_id'], cycle,
              amount, sc, rate, ddate, inst_amount, total, amount + sc, purpose,
              laf_number, cheque_number, grace_period, monthly_income,
              disb_method, bank_entity_id))

        grp = row("SELECT meeting_day FROM groups WHERE id=?", (mem['group_id'],))
        meeting_day = grp['meeting_day'] if grp else 1
        start = datetime.strptime(ddate, '%Y-%m-%d').date()
        days_ahead = (meeting_day - 1) - start.weekday()
        if days_ahead <= 0:
            days_ahead += 7
        due = start + timedelta(days=days_ahead) + timedelta(weeks=1)

        holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))

        def next_non_holiday(d):
            while d.isoformat() in holiday_set:
                d += timedelta(weeks=1)
            return d

        for i in range(1, total + 1):
            inst     = inst_amount if i < total else round(total_repay - inst_amount * (total - 1), 2)
            safe_due = next_non_holiday(due)
            insert("INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount) VALUES(?,?,?,?)",
                   (lid, i, safe_due.isoformat(), inst))
            due = due + timedelta(weeks=1)

        insert("INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
               (lid, ddate, amount, 'Loan Disbursement', session['username']))
        # GL: disburse cash → debit loan receivable, credit cash
        credit_gl = _disbursement_credit_gl(disb_method, bank_entity_id)
        _auto_post('1101', credit_gl, amount, ddate, f'LN{lid}',
                   f'Group loan disbursement — Loan #{lid}')
        # Service charge is part of the repayment schedule, so GL income is
        # recognized through repayments instead of upfront at disbursement.
        recognize_charge_upfront = False
        if recognize_charge_upfront and sc > 0:
            _auto_post('1001', '4101', sc, ddate, f'LN{lid}',
                       f'Service charge — Loan #{lid}')

        # Security deposit is paid upfront before disbursement (10% cycle 1, 15% subsequent).
        # No weekly security collection during the loan — ensure minimum_deposit stays 0.
        if sec_prog:
            sec_acct = row("SELECT id FROM savings_accounts WHERE member_id=? AND program_id=? AND status=1",
                           (mid, sec_prog['id']))
            if not sec_acct:
                insert("INSERT INTO savings_accounts(member_id,program_id,opened_date,minimum_deposit) VALUES(?,?,?,?)",
                       (mid, sec_prog['id'], ddate, 0))

        photo_data = request.form.get('photo_data', '')
        if photo_data.startswith('data:image/') and ',' in photo_data:
            try:
                header, encoded = photo_data.split(',', 1)
                ext      = 'jpg' if 'jpeg' in header or 'jpg' in header else 'png'
                filename = f'member_{mid}.{ext}'
                photo_dir = os.path.join(app.root_path, 'static', 'member_photos')
                os.makedirs(photo_dir, exist_ok=True)
                with open(os.path.join(photo_dir, filename), 'wb') as f:
                    f.write(base64.b64decode(encoded))
                execute("UPDATE members SET photo=? WHERE id=?", (filename, mid))
            except Exception:
                flash('Loan saved, but photo could not be decoded. Please retake it from the member profile.', 'warning')

        ins_rate   = float(request.form.get('insurance_rate') or 0)
        ins_amount = round(amount * ins_rate / 100, 2)
        if ins_amount > 0:
            insert("INSERT INTO fee_transactions(member_id,loan_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?,?)",
                   (mid, lid, 'LOAN_INSURANCE', ins_amount, ddate, session['username']))
            _auto_post('1001', '4105', ins_amount, ddate, f'LN{lid}',
                       f'Insurance premium — Loan #{lid}')

        gf_weekly = float(round(Decimal(str(inst_amount)) * Decimal('0.05'), 2))
        execute("UPDATE loan_accounts SET group_fund_weekly=? WHERE id=?", (gf_weekly, lid))

        log_action('disburse_loan', f'Member {mid}, Amount {amount}, Cycle {cycle}')
        flash(f'Loan disbursed successfully. Group fund: {gf_weekly:,.2f}/week.', 'success')
        return redirect(url_for('loan_detail', id=lid))

    return render_template('loan_form.html', members=members_list,
                           programs=loan_programs, member_id=member_id,
                           member_security=member_security,
                           banks=banks,
                           today=date.today().isoformat())


def _disburse_single(mid, group_id, program_id, amount, ddate, ins_rate, user,
                     disbursement_method='CHEQUE', bank_entity_id=None, cheque_number=None):
    """Disburse a single loan atomically. Returns (loan_id, None) or (None, error_str)."""
    prog = row("SELECT * FROM programs WHERE id=? AND is_active=1 AND type='LOAN'", (program_id,))
    if not prog:
        return None, 'Program not found'
    mem = row("SELECT admission_date FROM members WHERE id=?", (mid,))
    wait_err = _registration_wait_error(mem, ddate)
    if wait_err:
        return None, wait_err
    if row("SELECT id FROM loan_accounts WHERE member_id=? AND status=1", (mid,)):
        return None, 'Already has an active loan'

    rate        = GROUP_LOAN_INTEREST_RATE
    total       = GROUP_LOAN_INSTALLMENTS
    sc          = round(amount * rate / 100, 2)
    total_repay = round(amount + sc, 2)
    inst_amount = round(total_repay / total, 2)
    cycle       = (scalar("SELECT MAX(cycle) FROM loan_accounts WHERE member_id=?", (mid,)) or 0) + 1

    if cycle > 1:
        prev = row("SELECT disbursed_amount FROM loan_accounts WHERE member_id=? AND cycle=? ORDER BY id DESC",
                   (mid, cycle - 1))
        if prev and amount > float(prev['disbursed_amount']) * 1.5:
            return None, f'Exceeds cycle {cycle} ceiling ({float(prev["disbursed_amount"])*1.5:,.2f})'

    grp_row     = row("SELECT meeting_day FROM groups WHERE id=?", (group_id,))
    meeting_day = grp_row['meeting_day'] if grp_row else 1
    start       = datetime.strptime(ddate, '%Y-%m-%d').date()
    days_ahead  = (meeting_day - 1) - start.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    due         = start + timedelta(days=days_ahead) + timedelta(weeks=1)
    holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))
    sec_prog    = row("SELECT id FROM programs WHERE type='SECURITY' AND is_active=1")

    try:
        with db_transaction() as c:
            lid = _insert_c(c, """
                INSERT INTO loan_accounts(member_id,group_id,program_id,cycle,
                  disbursed_amount,service_charge,interest_rate,disbursed_date,
                  installment_amount,total_installments,outstanding,purpose,
                  disbursement_method,bank_entity_id,cheque_number)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (mid, group_id, program_id, cycle, amount, sc, rate, ddate,
                  inst_amount, total, amount + sc, 'Group Bulk Disbursement',
                  disbursement_method, bank_entity_id, cheque_number))

            d = due
            for i in range(1, total + 1):
                inst = inst_amount if i < total else round(total_repay - inst_amount * (total - 1), 2)
                while d.isoformat() in holiday_set:
                    d += timedelta(weeks=1)
                _insert_c(c, "INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount) VALUES(?,?,?,?)",
                          (lid, i, d.isoformat(), inst))
                d += timedelta(weeks=1)

            _insert_c(c, "INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
                      (lid, ddate, amount, 'Group Bulk Disbursement', user))
            credit_gl = _disbursement_credit_gl(disbursement_method, bank_entity_id)
            _auto_post('1101', credit_gl, amount, ddate, f'LN{lid}',
                       f'Group bulk disbursement - Loan #{lid}', conn=c, strict=True)
            recognize_charge_upfront = False
            if recognize_charge_upfront and sc > 0:
                _auto_post('1001', '4101', sc, ddate, f'LN{lid}',
                           f'Service charge - Loan #{lid}', conn=c, strict=True)

            ins_amount = round(amount * ins_rate / 100, 2)
            if ins_amount > 0:
                _insert_c(c, "INSERT INTO fee_transactions(member_id,loan_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?,?)",
                          (mid, lid, 'LOAN_INSURANCE', ins_amount, ddate, user))
                _auto_post('1001', '4105', ins_amount, ddate, f'LN{lid}',
                           f'Insurance premium - Loan #{lid}', conn=c, strict=True)

            gf_weekly = float(round(Decimal(str(inst_amount)) * Decimal('0.05'), 2))
            _execute_c(c, "UPDATE loan_accounts SET group_fund_weekly=? WHERE id=?", (gf_weekly, lid))

            if sec_prog:
                sec_acct = row("SELECT id FROM savings_accounts WHERE member_id=? AND program_id=? AND status=1",
                               (mid, sec_prog['id']))
                if not sec_acct:
                    _insert_c(c, "INSERT INTO savings_accounts(member_id,program_id,opened_date,minimum_deposit) VALUES(?,?,?,?)",
                              (mid, sec_prog['id'], ddate, 0))
    except Exception as e:
        return None, f'Database error: {str(e)}'

    return lid, None


@app.route('/loans/group-disburse', methods=['GET', 'POST'])
@login_required
@manager_required
def loan_group_disburse():
    groups_list   = rows("SELECT * FROM groups WHERE status=1 ORDER BY name")
    programs_list = rows("SELECT * FROM programs WHERE type='LOAN' AND is_active=1 ORDER BY name")
    banks = _active_banks()

    group_id   = request.values.get('group_id',   type=int)
    program_id = request.values.get('program_id', type=int)
    ddate      = request.values.get('ddate', date.today().isoformat())

    grp      = row("SELECT * FROM groups WHERE id=?",   (group_id,))   if group_id   else None
    prog     = row("SELECT * FROM programs WHERE id=?", (program_id,)) if program_id else None
    eligible = []
    if group_id:
        eligible = rows("""
            SELECT m.id, m.name, m.passbook_no,
                   ISNULL(MAX(la.cycle), 0) AS last_cycle
            FROM members m
            LEFT JOIN loan_accounts la ON la.member_id = m.id
            WHERE m.group_id=? AND m.status=1
              AND NOT EXISTS (SELECT 1 FROM loan_accounts la2 WHERE la2.member_id=m.id AND la2.status=1)
            GROUP BY m.id, m.name, m.passbook_no
            ORDER BY m.passbook_no
        """, (group_id,))

    if request.method == 'POST' and group_id and program_id:
        ins_rate = float(request.form.get('ins_rate') or 0)
        disb_method = request.form.get('disbursement_method', 'CHEQUE').upper()
        bank_entity_id = request.form.get('bank_entity_id', type=int)
        cheque_prefix = (request.form.get('cheque_prefix', '') or '').strip()
        size_override = request.form.get('size_override') == '1'
        size_override_reason = request.form.get('size_override_reason', '').strip()
        done, errs = 0, []

        if disb_method not in ('CHEQUE', 'CASH'):
            errs.append('Select a valid disbursement method.')
        if disb_method == 'CHEQUE' and not bank_entity_id:
            errs.append('Select the bank before issuing cheques.')
        if disb_method == 'CHEQUE' and not cheque_prefix:
            errs.append('Enter a cheque number or cheque prefix for the batch.')
        group_size = int(scalar("SELECT COUNT(*) FROM members WHERE group_id=? AND status=1", (group_id,)) or 0)
        min_members = int(scalar("SELECT ISNULL(min_members,10) FROM groups WHERE id=?", (group_id,)) or 10)
        if group_size < min_members and not size_override:
            errs.append(f'Group has {group_size}/{min_members} active members. Manager/admin can override with a reason.')
        if group_size < min_members and size_override and not size_override_reason:
            errs.append('Enter the manager/admin override reason for disbursing below the group minimum.')

        if errs:
            for e in errs:
                flash(e, 'warning')
            return render_template('loan_group_disburse.html',
                                   groups_list=groups_list, programs_list=programs_list,
                                   group_id=group_id, program_id=program_id, ddate=ddate,
                                   grp=grp, prog=prog, eligible=eligible, banks=banks)

        for mem in eligible:
            if not request.form.get(f'chk_{mem["id"]}'):
                continue
            raw = request.form.get(f'amt_{mem["id"]}', '').strip()
            if not raw:
                errs.append(f'{mem["name"]}: no amount entered')
                continue
            try:
                amount = float(raw)
            except ValueError:
                errs.append(f'{mem["name"]}: invalid amount')
                continue

            cheque_number = f'{cheque_prefix}-{mem["passbook_no"]}' if disb_method == 'CHEQUE' else None
            lid, err = _disburse_single(mem['id'], group_id, program_id,
                                        amount, ddate, ins_rate, session['username'],
                                        disb_method, bank_entity_id, cheque_number)
            if err:
                errs.append(f'{mem["name"]}: {err}')
            else:
                if group_size < min_members and size_override:
                    execute("UPDATE loan_accounts SET approval_note=? WHERE id=?",
                            (f'Group size override: {group_size}/{min_members}. Reason: {size_override_reason}', lid))
                    log_action('group_size_override', f'Loan {lid}: {group_size}/{min_members} - {size_override_reason}')
                log_action('disburse_loan', f'Bulk disburse: member {mem["id"]}, amount {amount}')
                done += 1

        if done:
            flash(f'{done} loan(s) disbursed successfully.', 'success')
        for e in errs:
            flash(e, 'warning')
        if done:
            return redirect(url_for('loan_group_disburse', group_id=group_id,
                                    program_id=program_id, ddate=ddate))

    return render_template('loan_group_disburse.html',
                           groups_list=groups_list, programs_list=programs_list,
                           group_id=group_id, program_id=program_id, ddate=ddate,
                           grp=grp, prog=prog, eligible=eligible, banks=banks)


@app.route('/loans/approvals')
@login_required
@manager_required
def loan_approvals():
    status = request.args.get('status', 'PENDING')
    data = rows("""
        SELECT la.*, m.name AS member_name, m.passbook_no,
               ISNULL(g.name, 'Individual') AS group_name,
               p.name AS program_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        JOIN programs p ON p.id=la.program_id
        WHERE (?='' OR la.approval_status=?)
        ORDER BY la.created_at DESC, la.id DESC
    """, (status, status))
    counts = {
        'PENDING': scalar("SELECT COUNT(*) FROM loan_accounts WHERE approval_status='PENDING'") or 0,
        'APPROVED': scalar("SELECT COUNT(*) FROM loan_accounts WHERE approval_status='APPROVED'") or 0,
        'DISBURSED': scalar("SELECT COUNT(*) FROM loan_accounts WHERE approval_status='DISBURSED'") or 0,
        'REJECTED': scalar("SELECT COUNT(*) FROM loan_accounts WHERE approval_status='REJECTED'") or 0,
    }
    return render_template('loan_approvals.html', loans=data, status=status, counts=counts)


@app.route('/loans/<int:id>/approval', methods=['POST'])
@login_required
@manager_required
def loan_approval_action(id):
    action = request.form.get('action')
    note = request.form.get('approval_note', '').strip()
    loan = row("SELECT * FROM loan_accounts WHERE id=?", (id,))
    if not loan:
        flash('Loan not found.', 'danger')
        return redirect(url_for('loan_approvals'))
    if action == 'approve':
        execute("""
            UPDATE loan_accounts
            SET approval_status='APPROVED', approved_by=?, approved_at=GETDATE(), approval_note=?
            WHERE id=?
        """, (session['username'], note, id))
        log_action('loan_approved', f'Loan #{id}')
        flash(f'Loan #{id} approved.', 'success')
    elif action == 'reject':
        execute("""
            UPDATE loan_accounts
            SET approval_status='REJECTED', approved_by=?, approved_at=GETDATE(), approval_note=?
            WHERE id=?
        """, (session['username'], note, id))
        log_action('loan_rejected', f'Loan #{id}')
        flash(f'Loan #{id} rejected.', 'warning')
    else:
        flash('Invalid approval action.', 'danger')
    return redirect(request.referrer or url_for('loan_approvals'))


@app.route('/loans/<int:id>')
@login_required
def loan_detail(id):
    loan = row("""
        SELECT la.*, m.name AS member_name, m.passbook_no, m.national_id,
               ISNULL(g.name,'—') AS group_name, p.name AS program_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        JOIN programs p ON p.id=la.program_id
        WHERE la.id=?
    """, (id,))
    if not loan: return redirect(url_for('loans'))
    if loan.get('bank_entity_id'):
        bank = row("SELECT name, account_number FROM business_entities WHERE id=?", (loan['bank_entity_id'],))
        if bank:
            loan['bank_name'] = bank['name']
            loan['bank_account_number'] = bank['account_number']
    schedule     = rows("SELECT * FROM loan_schedule WHERE loan_id=? ORDER BY installment_no", (id,))
    transactions = rows("SELECT * FROM loan_transactions WHERE loan_id=? ORDER BY trans_date DESC", (id,))
    merge_candidates = []
    if loan['status'] == 1 and session.get('role') in ('admin', 'manager'):
        merge_candidates = rows("""
            SELECT id, disbursed_date, disbursed_amount, outstanding,
                   installment_amount, total_installments, cheque_number
            FROM loan_accounts
            WHERE member_id=? AND id<>? AND status=1
            ORDER BY disbursed_date, id
        """, (loan['member_id'], id))
    total_paid   = sum(float(s['paid_amount']) for s in schedule)
    total_due    = sum(float(s['installment_amount']) for s in schedule)
    sec_row = row("""
        SELECT sa.id, sa.minimum_deposit, sa.balance
        FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
        WHERE sa.member_id=? AND p.type='SECURITY' AND sa.status=1
    """, (loan['member_id'],))
    sec_weekly  = sec_row['minimum_deposit'] if sec_row else None
    sec_balance = float(sec_row['balance']) if sec_row else 0.0
    sec_pct_label = '10%' if int(loan.get('cycle') or 1) == 1 else '15%'
    sec_required = round(
        float(loan.get('disbursed_amount') or 0) *
        (0.10 if int(loan.get('cycle') or 1) == 1 else 0.15),
        2
    )
    sav_balance = float(scalar("""
        SELECT ISNULL(SUM(sa.balance), 0) FROM savings_accounts sa
        JOIN programs p ON p.id=sa.program_id
        WHERE sa.member_id=? AND p.type='SAVINGS' AND sa.status=1
    """, (loan['member_id'],)) or 0)
    loan_outstanding = float(loan['outstanding'] or 0)
    current_wd  = row("SELECT * FROM working_days WHERE status=1 ORDER BY id DESC")
    return render_template('loan_detail.html', loan=loan, schedule=schedule,
                           transactions=transactions, total_paid=total_paid,
                           total_due=total_due, sec_weekly=sec_weekly,
                           sec_balance=sec_balance, sav_balance=sav_balance,
                           sec_pct_label=sec_pct_label,
                           sec_required=sec_required,
                           loan_outstanding=loan_outstanding,
                           merge_candidates=merge_candidates,
                           today=date.today().isoformat(), current_wd=current_wd)


@app.route('/loans/<int:id>/adjust', methods=['POST'])
@login_required
@manager_required
def loan_adjust(id):
    if not row("SELECT id FROM working_days WHERE status=1"):
        flash('No working day is open. Cannot record adjustment.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    loan = row("SELECT * FROM loan_accounts WHERE id=? AND status=1", (id,))
    if not loan:
        flash('Loan not found or not active.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    source  = request.form.get('adj_source', 'savings')
    amount  = float(request.form.get('adj_amount') or 0)
    adate   = request.form.get('adj_date', date.today().isoformat())

    if amount <= 0:
        flash('Enter a valid adjustment amount greater than zero.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    if amount > float(loan['outstanding'] or 0):
        flash('Adjustment cannot exceed outstanding balance. Use Foreclose for full settlement.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    prog_type = 'SECURITY' if source == 'security' else 'SAVINGS'
    label     = 'Security deposit' if source == 'security' else 'Savings'
    prog      = row("SELECT id FROM programs WHERE type=? AND is_active=1", (prog_type,))
    if not prog:
        flash(f'No active {label.lower()} program found.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    acct = row("SELECT * FROM savings_accounts WHERE member_id=? AND program_id=? AND status=1",
               (loan['member_id'], prog['id']))
    if not acct:
        flash(f'No active {label.lower()} account found for this member.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    if float(acct['balance']) < amount:
        flash(f'Insufficient {label.lower()} balance ({float(acct["balance"]):,.2f}).', 'danger')
        return redirect(url_for('loan_detail', id=id))

    payload = {'loan_id': id, 'source': source, 'amount': round(amount, 2), 'date': adate}
    if not request_or_consume_approval('LOAN_ADJUSTMENT', 'loan', id,
                                       f'{label} offset {amount:,.2f} on Loan #{id}', payload):
        return redirect(url_for('loan_detail', id=id))

    insert("INSERT INTO savings_transactions(account_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
           (acct['id'], adate, amount, f'{label} offset — Loan #{id} adjustment', session['username']))
    execute("UPDATE savings_accounts SET balance=balance-? WHERE id=?", (amount, acct['id']))

    _apply_loan_repayment(id, loan, amount, adate, f'Loan adjustment — {label} offset')
    log_action('loan_adjust', f'Loan {id}: {label} offset {amount:,.2f} on {adate}')
    flash(f'Adjustment saved — {amount:,.2f} applied from {label.lower()} account.', 'success')
    return redirect(url_for('loan_detail', id=id))


@app.route('/loans/<int:id>/merge', methods=['POST'])
@login_required
@manager_required
def loan_merge(id):
    """Merge split loans for one member into a single master loan.

    Used for Bliss legacy imports where the old system split facilities above
    8,000 into separate loan accounts. Accounting entries are not reposted;
    existing transactions are moved to the master loan and the extra loan
    records are closed with an audit note.
    """
    master = row("SELECT * FROM loan_accounts WHERE id=?", (id,))
    if not master or master['status'] != 1:
        flash('Master loan not found or not active.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    selected = []
    for raw in request.form.getlist('merge_loan_ids'):
        try:
            lid = int(raw)
        except Exception:
            continue
        if lid != id and lid not in selected:
            selected.append(lid)
    if not selected:
        flash('Select at least one split loan to merge.', 'warning')
        return redirect(url_for('loan_detail', id=id))

    ph = ','.join('?' for _ in selected)
    source_loans = rows(f"SELECT * FROM loan_accounts WHERE id IN ({ph})", selected)
    found_ids = {int(l['id']) for l in source_loans}
    missing = [lid for lid in selected if lid not in found_ids]
    if missing:
        flash(f'Some selected loans were not found: {missing}', 'danger')
        return redirect(url_for('loan_detail', id=id))

    for loan in source_loans:
        if int(loan['member_id']) != int(master['member_id']):
            flash('Merge blocked. All loans must belong to the same member.', 'danger')
            return redirect(url_for('loan_detail', id=id))
        if int(loan['status']) != 1:
            flash(f'Loan #{loan["id"]} is not active and cannot be merged.', 'danger')
            return redirect(url_for('loan_detail', id=id))

    all_ids = [id] + selected
    all_ph = ','.join('?' for _ in all_ids)
    principal = sum(float(l['disbursed_amount'] or 0) for l in [master] + source_loans)
    service_charge = sum(float(l['service_charge'] or 0) for l in [master] + source_loans)
    rate = GROUP_LOAN_INTEREST_RATE if (master.get('loan_type') or 'GROUP') == 'GROUP' else float(master.get('interest_rate') or 0)
    installments = GROUP_LOAN_INSTALLMENTS if (master.get('loan_type') or 'GROUP') == 'GROUP' else int(master.get('total_installments') or GROUP_LOAN_INSTALLMENTS)
    total_repay = round(principal * (1 + rate / 100.0), 2)
    installment = round(total_repay / max(1, installments), 2)
    paid_total = float(scalar(f"SELECT ISNULL(SUM(credit),0) FROM loan_transactions WHERE loan_id IN ({all_ph})", all_ids) or 0)
    paid_for_schedule = min(paid_total, total_repay)
    first_due = scalar(f"SELECT MIN(due_date) FROM loan_schedule WHERE loan_id IN ({all_ph})", all_ids)
    if not first_due:
        first_due = master['disbursed_date'] + timedelta(weeks=1)
    if hasattr(first_due, 'date') and not isinstance(first_due, date):
        first_due = first_due.date()
    elif isinstance(first_due, str):
        first_due = datetime.strptime(first_due[:10], '%Y-%m-%d').date()

    payload = {'master_loan_id': id, 'merge_loan_ids': selected, 'principal': round(principal, 2), 'installments': installments}
    if not request_or_consume_approval('LOAN_MERGE', 'loan', id,
                                       f'Merge {len(selected)} split loan(s) into Loan #{id}', payload):
        return redirect(url_for('loan_detail', id=id))

    try:
        with db_transaction() as c:
            for src in source_loans:
                src_id = int(src['id'])
                _execute_c(c, """
                    UPDATE loan_transactions
                    SET description = LEFT(ISNULL(description,'') + ?, 200), loan_id=?
                    WHERE loan_id=?
                """, (f' (merged from Loan #{src_id})', id, src_id))
                note = f'Merged into Loan #{id} on {date.today().isoformat()} by {session.get("username", "system")}'
                _execute_c(c, """
                    UPDATE loan_accounts
                    SET status=2, outstanding=0, overdue_amount=0,
                        approval_note=LEFT(ISNULL(approval_note + ' | ', '') + ?, 500)
                    WHERE id=?
                """, (note, src_id))

            _execute_c(c, f"DELETE FROM loan_schedule WHERE loan_id IN ({all_ph})", all_ids)

            remaining_paid = paid_for_schedule
            due = first_due
            for n in range(1, installments + 1):
                sched_amt = installment if n < installments else round(total_repay - installment * (installments - 1), 2)
                paid = round(min(remaining_paid, sched_amt), 2)
                remaining_paid = round(max(0.0, remaining_paid - paid), 2)
                sched_status = 1 if paid >= sched_amt else (2 if paid > 0 else 0)
                paid_date = due if sched_status == 1 else None
                _insert_c(c, """
                    INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount,paid_amount,status,paid_date)
                    VALUES(?,?,?,?,?,?,?)
                """, (id, n, due, sched_amt, paid, sched_status, paid_date))
                due = due + timedelta(weeks=1)

            outstanding = round(max(0.0, total_repay - paid_for_schedule), 2)
            status = 2 if outstanding <= 0 else 1
            merged_note = f'Merged split loans {selected} into this master loan on {date.today().isoformat()}.'
            _execute_c(c, """
                UPDATE loan_accounts
                SET disbursed_amount=?, service_charge=?, interest_rate=?, total_installments=?,
                    installment_amount=?, outstanding=?, status=?, overdue_amount=(
                        SELECT ISNULL(SUM(installment_amount-paid_amount),0)
                        FROM loan_schedule
                        WHERE loan_id=? AND due_date<GETDATE() AND status<>1
                    ), group_fund_weekly=?, approval_note=LEFT(ISNULL(approval_note + ' | ', '') + ?, 500)
                WHERE id=?
            """, (principal, service_charge, rate, installments, installment, outstanding, status,
                  id, round(installment * 0.05, 2), merged_note, id))

        log_action('loan_merge', f'Loan {id} merged source loans {selected}')
        msg = f'Merged {len(selected)} split loan(s). Master loan is now {principal:,.2f} over {installments} weeks.'
        if paid_total > total_repay:
            msg += f' Note: payments exceed merged repayable amount by {paid_total - total_repay:,.2f}; review member statement.'
        flash(msg, 'success')
    except Exception as e:
        flash(f'Merge failed. Nothing was saved: {e}', 'danger')
    return redirect(url_for('loan_detail', id=id))



@app.route('/loans/<int:id>/print-schedule')
@login_required
def loan_print_schedule(id):
    loan = row("""
        SELECT la.*, m.name AS member_name, m.passbook_no, m.national_id,
               ISNULL(g.name,'—') AS group_name, p.name AS program_name,
               ISNULL(po.name,'') AS officer_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        JOIN programs p ON p.id=la.program_id
        LEFT JOIN program_officers po ON po.id=g.program_officer_id
        WHERE la.id=?
    """, (id,))
    if not loan:
        return redirect(url_for('loans'))
    schedule = rows("SELECT * FROM loan_schedule WHERE loan_id=? ORDER BY installment_no", (id,))
    return render_template('loan_schedule_print.html', loan=loan, schedule=schedule)


@app.route('/loans/<int:id>/repay', methods=['POST'])
@login_required
@cash_ops_required
def loan_repay(id):
    if not row("SELECT id FROM working_days WHERE status=1"):
        flash('No working day is open. Ask the branch manager to open the working day first.', 'danger')
        return redirect(url_for('loan_detail', id=id))
    loan = row("SELECT * FROM loan_accounts WHERE id=?", (id,))
    if not loan or loan['status'] != 1:
        flash('Loan not found or not active.', 'danger')
        return redirect(url_for('loans'))
    amount = float(request.form['amount'])
    rdate  = request.form['repay_date']
    desc   = f'Repayment ({request.form.get("notes","")})'.strip()
    _apply_loan_repayment(id, loan, amount, rdate, desc)
    log_action('loan_repay', f'Loan {id}, Amount {amount}')
    flash(f'Payment of {amount:,.2f} recorded.', 'success')
    return redirect(url_for('loan_detail', id=id))


@app.route('/loans/<int:id>/foreclose', methods=['POST'])
@login_required
@admin_required
def loan_foreclose(id):
    loan = row("SELECT * FROM loan_accounts WHERE id=? AND status=1", (id,))
    if not loan:
        flash('Loan not found or already closed.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    fdate       = request.form.get('fdate', date.today().isoformat())
    cash_amt    = float(request.form.get('cash_amt') or 0)
    use_sec     = bool(request.form.get('use_security'))
    mid         = loan['member_id']
    sec_applied = 0.0
    sec_acct_id = None

    if use_sec:
        sec_prog = row("SELECT id FROM programs WHERE type='SECURITY' AND is_active=1")
        if sec_prog:
            sec_acct = row("SELECT * FROM savings_accounts WHERE member_id=? AND program_id=? AND status=1",
                           (mid, sec_prog['id']))
            if sec_acct and float(sec_acct['balance']) > 0:
                sec_applied = min(float(sec_acct['balance']), float(loan['outstanding']))
                sec_acct_id = sec_acct['id']

    if cash_amt <= 0 and sec_applied <= 0:
        flash('Specify a cash amount or enable security offset.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    disbursed = float(loan.get('disbursed_amount') or 0)
    rate = float(loan.get('interest_rate') or 0)
    total_due = disbursed * (1 + rate / 100) if disbursed else float(loan['outstanding'] or 0)
    loan_acct = '1102' if loan.get('loan_type') == 'INDIVIDUAL' else '1101'
    int_acct = '4002' if loan.get('loan_type') == 'INDIVIDUAL' else '4001'

    def settlement_split(amount):
        if total_due > 0:
            principal = round(float(amount) * disbursed / total_due, 2)
            interest = round(float(amount) - principal, 2)
        else:
            principal = float(amount)
            interest = 0.0
        return principal, interest

    payload = {'loan_id': id, 'cash_amount': round(cash_amt, 2), 'security_applied': round(sec_applied, 2), 'date': fdate}
    if not request_or_consume_approval('LOAN_FORECLOSURE', 'loan', id,
                                       f'Foreclose Loan #{id}: cash {cash_amt:,.2f}, security {sec_applied:,.2f}', payload):
        return redirect(url_for('loan_detail', id=id))

    try:
        with db_transaction() as c:
            if cash_amt > 0:
                _insert_c(c, "INSERT INTO loan_transactions(loan_id,trans_date,credit,description,created_by) VALUES(?,?,?,?,?)",
                          (id, fdate, cash_amt, 'Foreclosure — Cash Settlement', session['username']))
            if cash_amt > 0:
                principal, interest = settlement_split(cash_amt)
                _auto_post('1001', loan_acct, principal, fdate, f'LN{id}',
                           f'Foreclosure cash principal - Loan #{id}', conn=c, strict=True)
                _auto_post('1001', int_acct, interest, fdate, f'LN{id}',
                           f'Foreclosure cash interest - Loan #{id}', conn=c, strict=True)
            if sec_applied > 0:
                _insert_c(c, "INSERT INTO savings_transactions(account_id,trans_date,debit,credit,description,created_by) VALUES(?,?,?,?,?,?)",
                          (sec_acct_id, fdate, sec_applied, 0, f'Security offset — Loan #{id} foreclosure', session['username']))
                _execute_c(c, "UPDATE savings_accounts SET balance=balance-? WHERE id=?", (sec_applied, sec_acct_id))
                _insert_c(c, "INSERT INTO loan_transactions(loan_id,trans_date,credit,description,created_by) VALUES(?,?,?,?,?)",
                          (id, fdate, sec_applied, 'Foreclosure — Security Offset', session['username']))
            if sec_applied > 0:
                principal, interest = settlement_split(sec_applied)
                _auto_post('2002', loan_acct, principal, fdate, f'LN{id}',
                           f'Foreclosure security principal - Loan #{id}', conn=c, strict=True)
                _auto_post('2002', int_acct, interest, fdate, f'LN{id}',
                           f'Foreclosure security interest - Loan #{id}', conn=c, strict=True)
            _execute_c(c, "UPDATE loan_schedule SET status=1, paid_amount=installment_amount, paid_date=? WHERE loan_id=? AND status!=1",
                       (fdate, id))
            _execute_c(c, "UPDATE loan_accounts SET status=2, outstanding=0, overdue_amount=0 WHERE id=?", (id,))
            if sec_acct_id:
                _execute_c(c, "UPDATE savings_accounts SET minimum_deposit=0 WHERE id=?", (sec_acct_id,))
    except Exception as e:
        flash(f'Foreclosure failed: {str(e)}', 'danger')
        return redirect(url_for('loan_detail', id=id))

    log_action('foreclose_loan', f'Loan {id}: cash={cash_amt:,.2f}, security={sec_applied:,.2f}')
    parts = []
    if cash_amt:    parts.append(f'Cash: {cash_amt:,.2f}')
    if sec_applied: parts.append(f'Security offset: {sec_applied:,.2f}')
    flash(f'Loan #{id} foreclosed. {", ".join(parts)}.', 'success')
    return redirect(url_for('loan_detail', id=id))


# ── Loan Reschedule ───────────────────────────────────────────────────────────

@app.route('/loans/<int:id>/reschedule', methods=['GET', 'POST'])
@login_required
@manager_required
def loan_reschedule(id):
    loan = row("""
        SELECT la.*, m.name AS member_name, ISNULL(g.name,'—') AS group_name,
               p.name AS program_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        JOIN programs p ON p.id=la.program_id
        WHERE la.id=?
    """, (id,))
    if not loan or loan['status'] != 1:
        flash('Loan not found or not active.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    pending = rows("""
        SELECT * FROM loan_schedule WHERE loan_id=? AND status!=1
        ORDER BY installment_no
    """, (id,))

    if request.method == 'POST':
        new_total  = int(request.form['new_installments'])
        start_date = request.form['start_date']
        outstanding = float(loan['outstanding'])
        new_inst    = round(outstanding / new_total, 2)

        grp         = row("SELECT meeting_day FROM groups WHERE id=?", (loan['group_id'],)) if loan['group_id'] else None
        meeting_day = grp['meeting_day'] if grp else 1
        start       = datetime.strptime(start_date, '%Y-%m-%d').date()
        days_ahead  = (meeting_day - 1) - start.weekday()
        if days_ahead <= 0:
            days_ahead += 7
        due         = start + timedelta(days=days_ahead)

        holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))
        last_no     = scalar("""
            SELECT ISNULL(MAX(installment_no), 0) FROM loan_schedule
            WHERE loan_id=? AND status=1
        """, (id,)) or 0

        payload = {'loan_id': id, 'new_installments': new_total, 'start_date': start_date, 'outstanding': round(outstanding, 2)}
        if not request_or_consume_approval('LOAN_RESCHEDULE', 'loan', id,
                                           f'Reschedule Loan #{id} to {new_total} installment(s)', payload):
            return redirect(url_for('loan_detail', id=id))

        execute("DELETE FROM loan_schedule WHERE loan_id=? AND status!=1", (id,))
        for i in range(1, new_total + 1):
            inst = new_inst if i < new_total else round(outstanding - new_inst * (new_total - 1), 2)
            while due.isoformat() in holiday_set:
                due += timedelta(weeks=1)
            insert("INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount) VALUES(?,?,?,?)",
                   (id, last_no + i, due.isoformat(), inst))
            due += timedelta(weeks=1)

        execute("UPDATE loan_accounts SET installment_amount=?, is_rescheduled=1 WHERE id=?",
                (new_inst, id))
        log_action('reschedule_loan',
                   f'Loan {id}: {new_total} installments of {new_inst:,.2f} from {start_date}')
        flash(f'Loan rescheduled — {new_total} installments of {new_inst:,.2f} starting {start_date}.', 'success')
        return redirect(url_for('loan_detail', id=id))

    return render_template('loan_reschedule.html', loan=loan, pending=pending,
                           today=date.today().isoformat())


# ── Individual Loans ──────────────────────────────────────────────────────────

@app.route('/individual-loan')
@login_required
def individual_loan():
    q      = request.args.get('q', '')
    status = request.args.get('status', '1')
    data = rows("""
        SELECT m.*,
               la.id AS loan_id, la.disbursed_amount, la.outstanding,
               la.overdue_amount, la.status AS loan_status,
               p.name AS program_name
        FROM members m
        LEFT JOIN loan_accounts la ON la.member_id=m.id AND la.loan_type='INDIVIDUAL' AND la.status=1
        LEFT JOIN programs p ON p.id=la.program_id
        WHERE m.group_id IS NULL
          AND (m.name LIKE ? OR m.national_id LIKE ? OR CAST(m.passbook_no AS NVARCHAR) LIKE ?)
          AND (? = '' OR m.status = ?)
        ORDER BY m.passbook_no
    """, (f'%{q}%', f'%{q}%', f'%{q}%', status, status))
    return render_template('individual_loan.html', members=data, q=q, status=status)


@app.route('/individual-loan/member/new', methods=['GET', 'POST'])
@login_required
@manager_required
def individual_member_new():
    next_pno = scalar("SELECT ISNULL(MAX(passbook_no),1000)+1 FROM members WHERE group_id IS NULL") or 1001
    if request.method == 'POST':
        pno = int(request.form.get('passbook_no') or next_pno)
        mid = insert("""
            INSERT INTO members
              (group_id,passbook_no,name,father_name,national_id,date_of_birth,sex,
               marital_status,religion,education,profession,phone,address,admission_date,notes)
            VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (pno, request.form['name'], request.form.get('father_name', ''),
              request.form['national_id'], request.form.get('date_of_birth') or None,
              request.form.get('sex', 'Female'), request.form.get('marital_status', ''),
              request.form.get('religion', ''), request.form.get('education', ''),
              request.form.get('profession', ''), request.form.get('phone', ''),
              request.form.get('address', ''), request.form['admission_date'],
              request.form.get('notes', '')))
        adate = request.form['admission_date']
        for fee_type, field in [('PASSBOOK', 'passbook_fee'), ('ADMISSION', 'admission_fee')]:
            amt = float(request.form.get(field) or 0)
            if amt > 0:
                insert("INSERT INTO fee_transactions(member_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?)",
                       (mid, fee_type, amt, adate, session['username']))
                acct = '4103' if fee_type == 'PASSBOOK' else '4104'
                _auto_post('1001', acct, amt, adate, f'MEM{mid}',
                           f'{"Passbook" if fee_type=="PASSBOOK" else "Admission"} fee — {request.form["name"]}')
        log_action('add_individual_member', request.form['name'])
        flash('Individual member registered.', 'success')
        return redirect(url_for('individual_loan'))
    return render_template('individual_member_form.html', m=None,
                           next_pno=next_pno, today=date.today().isoformat())


@app.route('/individual-loan/disburse', methods=['GET', 'POST'])
@login_required
@manager_required
def individual_loan_new():
    member_id     = request.args.get('member_id')
    ind_members   = rows("SELECT id, name, passbook_no FROM members WHERE group_id IS NULL AND status=1 ORDER BY passbook_no")
    loan_programs = rows("SELECT * FROM programs WHERE type='LOAN' AND is_active=1 ORDER BY name")
    banks = _active_banks()

    if request.method == 'POST':
        mid    = int(request.form['member_id'])
        mem    = row("SELECT * FROM members WHERE id=? AND group_id IS NULL", (mid,))
        if not mem:
            flash('Member not found.', 'danger')
            return redirect(url_for('individual_loan_new'))

        amount  = float(request.form['disbursed_amount'])
        rate    = float(request.form['interest_rate'])
        total   = int(request.form['total_installments'])
        sc      = float(request.form.get('service_charge', 0))
        ddate   = request.form['disbursed_date']
        purpose = request.form.get('purpose', '')
        freq    = request.form.get('repayment_frequency', 'WEEKLY')

        wait_err = _registration_wait_error(mem, ddate)
        if wait_err:
            flash(wait_err, 'danger')
            return render_template('individual_loan_form.html',
                                   members=ind_members, programs=loan_programs,
                                   member_id=str(mid), banks=banks,
                                   today=date.today().isoformat())

        total_repay = amount + (amount * rate / 100)
        inst_amount = round(total_repay / total, 2)
        cycle = (scalar("SELECT ISNULL(MAX(cycle),0)+1 FROM loan_accounts WHERE member_id=? AND loan_type='INDIVIDUAL'",
                        (mid,)) or 1)

        cheque_number  = request.form.get('cheque_number', '').strip() or None
        disb_method    = request.form.get('disbursement_method', 'CHEQUE').upper()
        bank_entity_id = request.form.get('bank_entity_id', type=int)
        if disb_method not in ('CHEQUE', 'CASH'):
            flash('Select a valid disbursement method.', 'danger')
            return render_template('individual_loan_form.html',
                                   members=ind_members, programs=loan_programs,
                                   member_id=str(mid), banks=banks,
                                   today=date.today().isoformat())
        if disb_method == 'CHEQUE':
            if not bank_entity_id:
                flash('Select the bank before issuing a cheque.', 'danger')
                return render_template('individual_loan_form.html',
                                       members=ind_members, programs=loan_programs,
                                       member_id=str(mid), banks=banks,
                                       today=date.today().isoformat())
            if not cheque_number:
                flash('Enter the cheque number before disbursing by cheque.', 'danger')
                return render_template('individual_loan_form.html',
                                       members=ind_members, programs=loan_programs,
                                       member_id=str(mid), banks=banks,
                                       today=date.today().isoformat())
        try:
            lid = _create_individual_loan_atomic(
                mid, request.form['program_id'], amount, rate, total, sc, ddate,
                purpose, freq, cheque_number, disb_method, bank_entity_id, cycle,
                total_repay, inst_amount, float(request.form.get('insurance_rate') or 0),
                session['username']
            )
        except Exception as e:
            flash(f'Individual loan disbursement failed. Nothing was saved because one posting failed: {e}', 'danger')
            return render_template('individual_loan_form.html',
                                   members=ind_members, programs=loan_programs,
                                   member_id=str(mid), banks=banks,
                                   today=date.today().isoformat())

        _save_loan_photo(mid)
        log_action('individual_loan_disburse', f'Member {mid}, Amount {amount}, Cycle {cycle}')
        flash(f'Individual loan disbursed - {amount:,.2f} over {total} installments.', 'success')
        return redirect(url_for('individual_transaction', q=mem['passbook_no']))

        lid = insert("""
            INSERT INTO loan_accounts
              (member_id,group_id,program_id,cycle,disbursed_amount,service_charge,
               interest_rate,disbursed_date,installment_amount,total_installments,
               outstanding,purpose,loan_type,repayment_frequency,cheque_number,
               disbursement_method,bank_entity_id)
            VALUES (?,NULL,?,?,?,?,?,?,?,?,?,?,'INDIVIDUAL',?,?,?,?)
        """, (mid, request.form['program_id'], cycle, amount, sc, rate,
              ddate, inst_amount, total, amount + sc, purpose, freq, cheque_number,
              disb_method, bank_entity_id))

        holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))
        start_d = datetime.strptime(ddate, '%Y-%m-%d').date()

        def next_non_holiday_from(d):
            while d.isoformat() in holiday_set:
                d += timedelta(weeks=1)
            return d

        due = next_non_holiday_from(add_months(start_d, 1) if freq == 'MONTHLY'
                                    else start_d + timedelta(weeks=1))

        for i in range(1, total + 1):
            inst = inst_amount if i < total else round(total_repay - inst_amount * (total - 1), 2)
            insert("INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount) VALUES(?,?,?,?)",
                   (lid, i, due.isoformat(), inst))
            due = next_non_holiday_from(add_months(due, 1) if freq == 'MONTHLY'
                                        else due + timedelta(weeks=1))

        insert("INSERT INTO loan_transactions(loan_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
               (lid, ddate, amount, 'Individual Loan Disbursement', session['username']))
        credit_gl = _disbursement_credit_gl(disb_method, bank_entity_id)
        _auto_post('1102', credit_gl, amount, ddate, f'LN{lid}',
                   f'Individual loan disbursement — Loan #{lid}')
        recognize_charge_upfront = False
        if recognize_charge_upfront and sc > 0:
            _auto_post('1001', '4101', sc, ddate, f'LN{lid}',
                       f'Service charge — Loan #{lid}')

        photo_data = request.form.get('photo_data', '')
        if photo_data.startswith('data:image/') and ',' in photo_data:
            try:
                header, encoded = photo_data.split(',', 1)
                ext   = 'jpg' if 'jpeg' in header or 'jpg' in header else 'png'
                fname = f'member_{mid}.{ext}'
                photo_dir = os.path.join(app.root_path, 'static', 'member_photos')
                os.makedirs(photo_dir, exist_ok=True)
                with open(os.path.join(photo_dir, fname), 'wb') as f:
                    f.write(base64.b64decode(encoded))
                execute("UPDATE members SET photo=? WHERE id=?", (fname, mid))
            except Exception:
                flash('Loan saved, but photo could not be decoded. Please retake it from the member profile.', 'warning')

        ins_rate   = float(request.form.get('insurance_rate') or 0)
        ins_amount = round(amount * ins_rate / 100, 2)
        if ins_amount > 0:
            insert("INSERT INTO fee_transactions(member_id,loan_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?,?)",
                   (mid, lid, 'LOAN_INSURANCE', ins_amount, ddate, session['username']))
            _auto_post('1001', '4105', ins_amount, ddate, f'LN{lid}',
                       f'Insurance premium — Loan #{lid}')

        log_action('individual_loan_disburse', f'Member {mid}, Amount {amount}, Cycle {cycle}')
        flash(f'Individual loan disbursed — {amount:,.2f} over {total} installments.', 'success')
        return redirect(url_for('individual_transaction', q=mem['passbook_no']))

    return render_template('individual_loan_form.html',
                           members=ind_members, programs=loan_programs,
                           member_id=member_id, banks=banks,
                           today=date.today().isoformat())


# ── Individual Transaction ────────────────────────────────────────────────────

@app.route('/individual-transaction', methods=['GET', 'POST'])
@login_required
@cash_ops_required
def individual_transaction():
    wd           = row("SELECT date FROM working_days WHERE status=1")
    default_date = str(wd['date']) if wd else date.today().isoformat()

    q             = request.args.get('q', '')
    member        = None
    loan          = None
    savings_accts = []
    schedule_rows = []
    txn_rows      = []
    sav_history   = {}

    if q:
        member = row("""
            SELECT m.*, NULL AS group_name FROM members m
            WHERE m.group_id IS NULL AND m.status=1
              AND (CAST(m.passbook_no AS NVARCHAR)=? OR m.name LIKE ?)
        """, [q, f'%{q}%'])
        if member:
            loan = row("""
                SELECT la.*, p.name AS program_name FROM loan_accounts la
                JOIN programs p ON p.id=la.program_id
                WHERE la.member_id=? AND la.loan_type='INDIVIDUAL' AND la.status=1
            """, (member['id'],))
            savings_accts = rows("""
                SELECT sa.*, p.name AS program_name FROM savings_accounts sa
                JOIN programs p ON p.id=sa.program_id
                WHERE sa.member_id=? AND sa.status=1 ORDER BY p.name
            """, (member['id'],))
            if loan:
                schedule_rows = rows("SELECT * FROM loan_schedule WHERE loan_id=? ORDER BY installment_no", (loan['id'],))
                txn_rows      = rows("SELECT * FROM loan_transactions WHERE loan_id=? ORDER BY trans_date DESC", (loan['id'],))

            sav_history = {}
            for sa in savings_accts:
                sav_history[sa['id']] = rows("""
                    SELECT trans_date, debit, credit, description, created_by
                    FROM savings_transactions WHERE account_id=?
                    ORDER BY trans_date DESC, id DESC
                """, (sa['id'],))

    if request.method == 'POST':
        action = request.form.get('action', 'repay')
        q_back = request.form.get('q', q)

        if not row("SELECT id FROM working_days WHERE status=1"):
            flash('No working day is open. Cannot save transaction.', 'danger')
            return redirect(url_for('individual_transaction', q=q_back))

        tdate_check = request.form.get('repay_date') or request.form.get('sav_date') or default_date
        if row("SELECT id FROM holidays WHERE date=?", (tdate_check,)):
            flash(f'{tdate_check} is a declared holiday — no transaction can be saved for this date.', 'danger')
            return redirect(url_for('individual_transaction', q=q_back))

        if action == 'savings':
            sid   = int(request.form['savings_id'])
            amt   = float(request.form.get('sav_amount') or 0)
            ttype = request.form.get('sav_type', 'deposit')
            tdate = request.form.get('sav_date', default_date)
            acct  = row("SELECT * FROM savings_accounts WHERE id=? AND status=1", (sid,))
            if acct and amt > 0:
                if ttype == 'withdraw' and float(acct['balance']) < amt:
                    flash('Insufficient savings balance.', 'danger')
                else:
                    debit  = amt if ttype == 'withdraw' else 0
                    credit = amt if ttype == 'deposit'  else 0
                    insert("""
                        INSERT INTO savings_transactions(account_id,trans_date,debit,credit,description,created_by)
                        VALUES(?,?,?,?,?,?)
                    """, (sid, tdate, debit, credit,
                          f'Individual {"deposit" if ttype=="deposit" else "withdrawal"}',
                          session['username']))
                    execute("UPDATE savings_accounts SET balance=? WHERE id=?",
                            (float(acct['balance']) - debit + credit, sid))
                    prog = row("SELECT type FROM programs WHERE id=?", (acct['program_id'],))
                    gl_savings = '2002' if (prog and prog['type'] == 'SECURITY') else '2001'
                    if ttype == 'deposit':
                        _auto_post('1001', gl_savings, amt, tdate, f'SAV{sid}',
                                   f'Individual savings deposit - Account #{sid}')
                    else:
                        _auto_post(gl_savings, '1001', amt, tdate, f'SAV{sid}',
                                   f'Individual savings withdrawal - Account #{sid}')
                    log_action('individual_savings', f'Account {sid}, {ttype} {amt}')
                    flash(f'Savings {"deposit" if ttype=="deposit" else "withdrawal"} of {amt:,.2f} recorded.', 'success')
        else:
            loan_id = int(request.form['loan_id'])
            amount  = float(request.form['amount'])
            rdate   = request.form.get('repay_date', default_date)
            desc    = request.form.get('description', 'Individual repayment').strip()
            ln      = row("SELECT * FROM loan_accounts WHERE id=? AND status=1", (loan_id,))
            if ln and amount > 0:
                _apply_loan_repayment(loan_id, ln, amount, rdate, desc)
                log_action('individual_repay', f'Loan {loan_id}, Amount {amount}')
                flash(f'Payment of {amount:,.2f} recorded.', 'success')

        return redirect(url_for('individual_transaction', q=q_back))

    fee_rows = rows("SELECT * FROM fee_transactions WHERE member_id=? ORDER BY trans_date DESC, id DESC",
                    (member['id'],)) if member else []
    return render_template('individual_transaction.html',
                           q=q, member=member, loan=loan,
                           schedule=schedule_rows, transactions=txn_rows,
                           fees=fee_rows, savings_accts=savings_accts,
                           sav_history=sav_history if member else {},
                           default_date=default_date, wd=wd)


# ── Meeting Schedule ─────────────────────────────────────────────────────────

@app.route('/schedule')
@login_required
def meeting_schedule():
    from app import DAYS as _DAYS
    oid          = my_officer_id()
    oid_filt     = "AND g.program_officer_id=?" if oid else ""
    params       = [oid] if oid else []
    all_groups   = rows(f"""
        SELECT g.id, g.name, g.meeting_day, g.status, g.meeting_place,
               po.name AS officer_name,
               COUNT(DISTINCT m.id)  AS member_count,
               COUNT(DISTINCT la.id) AS active_loans
        FROM groups g
        JOIN program_officers po ON po.id=g.program_officer_id
        LEFT JOIN members m  ON m.group_id=g.id  AND m.status=1
        LEFT JOIN loan_accounts la ON la.group_id=g.id AND la.status=1
        WHERE g.status=1 {oid_filt}
        GROUP BY g.id, g.name, g.meeting_day, g.status, g.meeting_place, po.name
        ORDER BY g.meeting_day, g.name
    """, params)

    wd           = row("SELECT date FROM working_days WHERE status=1")
    today_wkday  = (wd['date'].weekday() + 1) if wd else (date.today().weekday() + 1)

    if wd:
        coll_rows = rows("""
            SELECT la.group_id, ISNULL(SUM(lt.credit),0) AS collected
            FROM loan_transactions lt
            JOIN loan_accounts la ON la.id=lt.loan_id
            WHERE lt.trans_date=? AND lt.credit>0
            GROUP BY la.group_id
        """, (str(wd['date']),))
        exp_rows  = rows("""
            SELECT la.group_id, ISNULL(SUM(s.installment_amount - s.paid_amount),0) AS expected
            FROM loan_schedule s
            JOIN loan_accounts la ON la.id=s.loan_id
            WHERE s.due_date=? AND s.status!=1
            GROUP BY la.group_id
        """, (str(wd['date']),))
        coll_map  = {r['group_id']: float(r['collected']) for r in coll_rows}
        exp_map   = {r['group_id']: float(r['expected'])  for r in exp_rows}
        for g in all_groups:
            g['is_today']       = (g['meeting_day'] == today_wkday)
            g['collected_today'] = coll_map.get(g['id'], 0.0)
            g['expected_today']  = exp_map.get(g['id'], 0.0)
            pct = (g['collected_today'] / g['expected_today'] * 100
                   if g['expected_today'] > 0 else (100.0 if g['collected_today'] > 0 else 0.0))
            g['pct'] = min(100, round(pct))
    else:
        for g in all_groups:
            g['is_today'] = (g['meeting_day'] == today_wkday)
            g['collected_today'] = g['expected_today'] = g['pct'] = 0

    by_day = {d: [] for d in range(1, 6)}
    for g in all_groups:
        by_day[g['meeting_day']].append(g)

    return render_template('meeting_schedule.html',
                           by_day=by_day, DAYS=_DAYS,
                           today_wkday=today_wkday, wd=wd)


# ── Group Collection Sheet ────────────────────────────────────────────────────

@app.route('/collection', methods=['GET', 'POST'])
@login_required
@cash_ops_required
def collection():
    oid = my_officer_id()
    groups_list = (rows("SELECT * FROM groups WHERE status=1 AND program_officer_id=? ORDER BY name", (oid,))
                   if oid else rows("SELECT * FROM groups WHERE status=1 ORDER BY name"))

    group_id     = request.args.get('group_id') or request.form.get('group_id')
    wd           = row("SELECT date FROM working_days WHERE status=1")
    default_date = str(wd['date']) if wd else date.today().isoformat()
    cdate        = request.args.get('date') or request.form.get('cdate') or default_date

    # Auto-redirect if exactly one group meets today
    if request.method == 'GET' and not group_id and wd:
        weekday  = wd['date'].weekday() + 1
        oid_filt = "AND program_officer_id=?" if oid else ""
        auto     = rows(f"SELECT id FROM groups WHERE meeting_day=? AND status=1 {oid_filt}",
                        ([weekday, oid] if oid else [weekday]))
        if len(auto) == 1:
            return redirect(url_for('collection', group_id=str(auto[0]['id'])))

    # Build today's hub data when no group selected
    today_hub = []
    if not group_id and wd:
        weekday  = wd['date'].weekday() + 1
        oid_filt = "AND g.program_officer_id=?" if oid else ""
        hub_rows = rows(f"""
            SELECT g.id, g.name, po.name AS officer_name,
                   COUNT(DISTINCT m.id)  AS member_count,
                   COUNT(DISTINCT la.id) AS loan_count
            FROM groups g
            JOIN program_officers po ON po.id=g.program_officer_id
            LEFT JOIN members m  ON m.group_id=g.id AND m.status=1
            LEFT JOIN loan_accounts la ON la.group_id=g.id AND la.status=1
            WHERE g.meeting_day=? AND g.status=1 {oid_filt}
            GROUP BY g.id, g.name, po.name
            ORDER BY g.name
        """, ([weekday, oid] if oid else [weekday]))
        for hg in hub_rows:
            coll = float(scalar("""
                SELECT ISNULL(SUM(lt.credit),0) FROM loan_transactions lt
                JOIN loan_accounts la ON la.id=lt.loan_id
                WHERE la.group_id=? AND lt.trans_date=?
            """, (hg['id'], str(wd['date']))) or 0)
            exp  = float(scalar("""
                SELECT ISNULL(SUM(s.installment_amount - s.paid_amount),0)
                FROM loan_schedule s JOIN loan_accounts la ON la.id=s.loan_id
                WHERE la.group_id=? AND s.due_date=? AND s.status!=1
            """, (hg['id'], str(wd['date']))) or 0)
            hg['collected'] = coll
            hg['expected']  = exp
            hg['pct']       = min(100, round(coll / exp * 100) if exp > 0 else (100 if coll > 0 else 0))
            hg['done']      = coll > 0 and (exp == 0 or coll >= exp * 0.99)
            today_hub.append(hg)

    grp            = None
    sheet          = []
    grp_gf_balance = 0
    is_holiday     = row("SELECT * FROM holidays WHERE date=?", (cdate,))

    if group_id:
        grp = row("""
            SELECT g.*, po.name AS officer_name
            FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
            WHERE g.id=?
        """, (group_id,))
        if grp:
            from app import DAYS as _DAYS
            grp['meeting_day_name'] = _DAYS.get(grp['meeting_day'], '')

        loan_rows = rows("""
            SELECT m.id AS member_id, m.name AS member_name, m.passbook_no,
                   ISNULL(m.father_name,'') AS father_name,
                   la.id AS loan_id, la.disbursed_amount, la.interest_rate,
                   la.installment_amount, la.total_installments, la.cycle,
                   la.group_fund_weekly, la.outstanding, la.overdue_amount,
                   s.id AS schedule_id,
                   ISNULL(s.installment_amount, 0) AS realizable,
                   ISNULL(s.paid_amount, 0) AS sched_paid, s.status AS sched_status,
                   ISNULL(lt.collected_today, 0) AS collected_today,
                   ISNULL(gft.gf_today, 0) AS gf_collected_today
            FROM members m
            LEFT JOIN loan_accounts la ON la.member_id=m.id AND la.status=1
            LEFT JOIN loan_schedule s ON s.loan_id=la.id AND s.due_date=?
            LEFT JOIN (SELECT loan_id, SUM(credit) AS collected_today FROM loan_transactions
                       WHERE trans_date=? GROUP BY loan_id) lt ON lt.loan_id=la.id
            LEFT JOIN (SELECT loan_id, SUM(amount) AS gf_today FROM group_fund_transactions
                       WHERE trans_date=? GROUP BY loan_id) gft ON gft.loan_id=la.id
            WHERE m.group_id=? AND m.status=1
            ORDER BY m.passbook_no
        """, (cdate, cdate, cdate, group_id))

        grp_gf_balance = float(scalar("SELECT ISNULL(group_fund_balance,0) FROM groups WHERE id=?",
                                      (int(group_id),)) or 0)

        sec_prog = row("SELECT id FROM programs WHERE type='SECURITY' AND is_active=1")
        if sec_prog:
            missing_sec = rows("""
                SELECT m.id
                FROM members m
                WHERE m.group_id=? AND m.status=1
                  AND NOT EXISTS (
                      SELECT 1 FROM savings_accounts sa
                      WHERE sa.member_id=m.id AND sa.program_id=? AND sa.status=1
                  )
            """, (group_id, sec_prog['id']))
            for ms in missing_sec:
                insert("""
                    INSERT INTO savings_accounts(member_id,program_id,opened_date,balance,minimum_deposit,status)
                    VALUES(?,?,?,0,0,1)
                """, (ms['id'], sec_prog['id'], cdate))

        sav_rows = rows("""
            SELECT sa.id AS savings_id, sa.member_id, sa.balance, sa.minimum_deposit,
                   p.name AS program_name, p.type AS program_type,
                   ISNULL(st.deposited_today, 0) AS deposited_today,
                   ISNULL(st.withdrawn_today, 0) AS withdrawn_today
            FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
            LEFT JOIN (SELECT account_id, SUM(credit) AS deposited_today, SUM(debit) AS withdrawn_today
                       FROM savings_transactions WHERE trans_date=? GROUP BY account_id) st
              ON st.account_id=sa.id
            WHERE sa.status=1
              AND sa.member_id IN (SELECT id FROM members WHERE group_id=? AND status=1)
            ORDER BY sa.member_id, p.type
        """, (cdate, group_id))

        sav_map = {}
        for sv in sav_rows:
            sav_map.setdefault(sv['member_id'], []).append(sv)

        seen = set()
        for r in loan_rows:
            mid = r['member_id']
            if mid in seen: continue
            seen.add(mid)
            due_left      = max(0, float(r['realizable'] or 0) - float(r['sched_paid'] or 0)) if r['loan_id'] else 0
            gf_weekly     = float(r['group_fund_weekly'] or 0)
            gf_collected  = float(r['gf_collected_today'] or 0)
            gf_to_collect = max(0, gf_weekly - gf_collected) if r['loan_id'] else 0
            sec_target = sec_left = sec_weekly = sec_to_collect = sec_balance = sec_deposited_today = 0
            if r['loan_id']:
                for sv in sav_map.get(mid, []):
                    if sv['program_type'] == 'SECURITY':
                        sec_balance = float(sv['balance'] or 0)
                        sec_deposited_today = float(sv['deposited_today'] or 0)
                        pct = 0.10 if int(r['cycle'] or 1) == 1 else 0.15
                        sec_target = round(float(r['disbursed_amount'] or 0) * pct, 2)
                        sec_left = max(0, sec_target - sec_balance)
                        sec_weekly = round(sec_target / max(1, int(r['total_installments'] or 1)), 2)
                        sec_to_collect = max(0, min(sec_left, sec_weekly - sec_deposited_today))
                        break
            sheet.append({
                'member_id':    mid,
                'member_name':  r['member_name'],
                'father_name':  r['father_name'],
                'passbook_no':  r['passbook_no'],
                'loan_id':      r['loan_id'],
                'disbursed_amount':   float(r['disbursed_amount'] or 0),
                'interest_rate':      float(r['interest_rate'] or 0),
                'installment_amount': float(r['installment_amount'] or 0),
                'realizable':         float(r['realizable'] or 0),
                'due_left':           due_left,
                'collected_today':    float(r['collected_today'] or 0),
                'to_collect':         due_left,
                'outstanding':        float(r['outstanding'] or 0),
                'overdue_amount':     float(r['overdue_amount'] or 0),
                'savings':            sav_map.get(mid, []),
                'group_fund_weekly':  gf_weekly,
                'gf_collected_today': gf_collected,
                'gf_to_collect':      gf_to_collect,
                'sec_target':         sec_target,
                'sec_balance':        sec_balance,
                'sec_left':           sec_left,
                'sec_weekly':         sec_weekly,
                'sec_deposited_today': sec_deposited_today,
                'sec_to_collect':     sec_to_collect,
            })

    if request.method == 'POST' and group_id:
        cdate_post = request.form.get('cdate', cdate)
        if not row("SELECT id FROM working_days WHERE status=1"):
            flash('No working day is open. Cannot save collection.', 'danger')
            return redirect(url_for('collection', group_id=group_id))
        if row("SELECT id FROM holidays WHERE date=?", (cdate_post,)):
            flash(f'{cdate_post} is a declared holiday — no collection can be saved for this date.', 'danger')
            return redirect(url_for('collection', group_id=group_id, date=cdate_post))

        or_no_new = (request.form.get('or_number', '') or '').strip()
        batch_seq = int(scalar("""
            SELECT COUNT(*) + 1 FROM collection_batches
            WHERE group_id=? AND collection_date=?
        """, (group_id, cdate_post)) or 1)
        batch_no = f"COL-{cdate_post.replace('-', '')}-G{int(group_id):04d}-{batch_seq:04d}"

        try:
            with db_transaction() as c:
                batch_id = _insert_c(c, """
                    INSERT INTO collection_batches(batch_no,group_id,collection_date,or_number,created_by)
                    VALUES(?,?,?,?,?)
                """, (batch_no, group_id, cdate_post, or_no_new or None, session['username']))

                loan_total = savings_total = security_total = group_fund_total = 0.0
                processed = 0
                or_suffix_new = f' - OR#{or_no_new}' if or_no_new else ''

                for key, val in request.form.items():
                    try:
                        amt = float(val or 0)
                    except ValueError:
                        continue
                    if amt <= 0:
                        continue

                    if key.startswith('loan_'):
                        lid = int(key[5:])
                        loan = row("SELECT * FROM loan_accounts WHERE id=? AND status=1", (lid,))
                        if not loan:
                            continue
                        amt = min(amt, float(loan['outstanding'] or amt))
                        if amt <= 0:
                            continue

                        remaining = amt
                        pending = rows("""
                            SELECT * FROM loan_schedule
                            WHERE loan_id=? AND status != 1
                            ORDER BY installment_no
                        """, (lid,))
                        for s in pending:
                            if remaining <= 0:
                                break
                            due_amt = float(s['installment_amount']) - float(s['paid_amount'])
                            applied = min(remaining, due_amt)
                            new_paid = float(s['paid_amount']) + applied
                            new_status = 1 if new_paid >= float(s['installment_amount']) else 2
                            _execute_c(c, """
                                UPDATE loan_schedule SET paid_amount=?, status=?,
                                  paid_date=CASE WHEN ?=1 THEN ? ELSE paid_date END
                                WHERE id=?
                            """, (new_paid, new_status, new_status, cdate_post, s['id']))
                            remaining -= applied

                        total_paid = float(scalar("""
                            SELECT ISNULL(SUM(paid_amount),0)
                            FROM loan_schedule WHERE loan_id=?
                        """, (lid,)) or 0)
                        disbursed = float(loan.get('disbursed_amount') or 0)
                        rate = float(loan.get('interest_rate') or 0)
                        total_due = disbursed + disbursed * rate / 100
                        outstanding = max(0, total_due - total_paid)
                        overdue_amt = scalar("""
                            SELECT ISNULL(SUM(installment_amount - paid_amount), 0)
                            FROM loan_schedule
                            WHERE loan_id=? AND due_date < GETDATE() AND status != 1
                        """, (lid,))
                        all_pending = int(scalar("""
                            SELECT COUNT(*) FROM loan_schedule WHERE loan_id=? AND status != 1
                        """, (lid,)) or 0)
                        new_status = 2 if all_pending == 0 else 1
                        _execute_c(c, """
                            UPDATE loan_accounts SET outstanding=?, overdue_amount=?, status=?
                            WHERE id=?
                        """, (outstanding, overdue_amt or 0, new_status, lid))
                        txn_id = _insert_c(c, """
                            INSERT INTO loan_transactions(loan_id,trans_date,credit,description,created_by,collection_batch_id)
                            VALUES(?,?,?,?,?,?)
                        """, (lid, cdate_post, amt, f'Group collection{or_suffix_new}', session['username'], batch_id))

                        repay_total_due = disbursed * (1 + rate / 100) if disbursed else 0
                        loan_acct = '1102' if loan.get('loan_type') == 'INDIVIDUAL' else '1101'
                        int_acct = '4002' if loan.get('loan_type') == 'INDIVIDUAL' else '4001'
                        principal = round(amt * disbursed / repay_total_due, 2) if repay_total_due > 0 else amt
                        interest_part = round(amt - principal, 2)
                        if principal > 0:
                            _auto_post('1001', loan_acct, principal, cdate_post, f'LN{lid}-T{txn_id}',
                                       f'Group collection principal - Loan #{lid}', conn=c, strict=True)
                        if interest_part > 0:
                            _auto_post('1001', int_acct, interest_part, cdate_post, f'LN{lid}-T{txn_id}',
                                       f'Group collection interest - Loan #{lid}', conn=c, strict=True)
                        _insert_c(c, """
                            INSERT INTO collection_batch_lines(batch_id,member_id,loan_id,line_type,amount)
                            VALUES(?,?,?,?,?)
                        """, (batch_id, loan['member_id'], lid, 'LOAN', amt))
                        loan_total += amt
                        processed += 1

                    elif key.startswith('sec_'):
                        sid = int(key[4:])
                        acct = row("""
                            SELECT sa.*, m.id AS member_id, la.disbursed_amount, la.cycle
                            FROM savings_accounts sa
                            JOIN members m ON m.id=sa.member_id
                            LEFT JOIN loan_accounts la ON la.member_id=m.id AND la.status=1
                            WHERE sa.id=? AND sa.status=1
                        """, (sid,))
                        if not acct:
                            continue
                        if acct['disbursed_amount']:
                            sec_pct = 0.10 if (acct['cycle'] or 1) == 1 else 0.15
                            target = float(acct['disbursed_amount']) * sec_pct
                            room = max(0.0, target - float(acct['balance']))
                            amt = min(amt, room)
                        if amt <= 0:
                            continue
                        txn_id = _insert_c(c, """
                            INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by,collection_batch_id)
                            VALUES(?,?,?,?,?,?)
                        """, (sid, cdate_post, amt, f'Security deposit - Group collection{or_suffix_new}', session['username'], batch_id))
                        _execute_c(c, "UPDATE savings_accounts SET balance=balance+? WHERE id=?", (amt, sid))
                        _auto_post('1001', '2002', amt, cdate_post, f'SAV{sid}-T{txn_id}',
                                   f'Security deposit - account #{sid}', conn=c, strict=True)
                        _insert_c(c, """
                            INSERT INTO collection_batch_lines(batch_id,member_id,savings_account_id,line_type,amount)
                            VALUES(?,?,?,?,?)
                        """, (batch_id, acct['member_id'], sid, 'SECURITY_DEPOSIT', amt))
                        security_total += amt
                        processed += 1

                if processed == 0:
                    raise ValueError('No valid collection amount was entered.')

                total_amount = loan_total + savings_total + security_total + group_fund_total
                _execute_c(c, """
                    UPDATE collection_batches
                    SET loan_total=?, savings_total=?, security_total=?, group_fund_total=?, total_amount=?
                    WHERE id=?
                """, (loan_total, savings_total, security_total, group_fund_total, total_amount, batch_id))

        except Exception as e:
            flash(f'Collection batch failed. Nothing was saved: {e}', 'danger')
            return redirect(url_for('collection', group_id=group_id, date=cdate_post))

        log_action('group_collection_batch', f'{batch_no}: Group {group_id}, Date {cdate_post}, {processed} tx')
        flash(f'Collection batch {batch_no} saved - {processed} transaction(s) posted.', 'success')
        return redirect(url_for('collection', group_id=group_id, date=cdate_post))

        or_no     = (request.form.get('or_number', '') or '').strip()
        or_suffix = f' — OR#{or_no}' if or_no else ''
        processed = 0
        for key, val in request.form.items():
            try:
                amt = float(val or 0)
            except ValueError:
                continue
            if amt <= 0: continue

            if key.startswith('loan_'):
                lid  = int(key[5:])
                loan = row("SELECT * FROM loan_accounts WHERE id=? AND status=1", (lid,))
                if loan:
                    _apply_loan_repayment(lid, loan, amt, cdate_post, f'Group collection{or_suffix}')
                    processed += 1

            elif key.startswith('sav_wd_'):
                sid  = int(key[7:])
                acct = row("SELECT * FROM savings_accounts WHERE id=? AND status=1", (sid,))
                if acct and amt <= float(acct['balance']):
                    insert("INSERT INTO savings_transactions(account_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
                           (sid, cdate_post, amt, f'Savings withdrawal — Group collection{or_suffix}', session['username']))
                    execute("UPDATE savings_accounts SET balance=balance-? WHERE id=?", (amt, sid))
                    _auto_post('2001', '1001', amt, cdate_post, f'SAV{sid}',
                               f'Member savings withdrawal — account #{sid}')
                    processed += 1

            elif key.startswith('sec_wd_'):
                sid  = int(key[7:])
                acct = row("SELECT * FROM savings_accounts WHERE id=? AND status=1", (sid,))
                if acct and amt <= float(acct['balance']):
                    insert("INSERT INTO savings_transactions(account_id,trans_date,debit,description,created_by) VALUES(?,?,?,?,?)",
                           (sid, cdate_post, amt, f'Security withdrawal — Group collection{or_suffix}', session['username']))
                    execute("UPDATE savings_accounts SET balance=balance-? WHERE id=?", (amt, sid))
                    _auto_post('2002', '1001', amt, cdate_post, f'SAV{sid}',
                               f'Security deposit withdrawal — account #{sid}')
                    processed += 1

            elif key.startswith('sav_'):
                sid  = int(key[4:])
                if scalar("SELECT COUNT(*) FROM savings_transactions WHERE account_id=? AND trans_date=? AND description LIKE 'Group collection%'",
                          (sid, cdate_post)):
                    continue
                acct = row("SELECT * FROM savings_accounts WHERE id=? AND status=1", (sid,))
                if acct:
                    insert("INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by) VALUES(?,?,?,?,?)",
                           (sid, cdate_post, amt, f'Group collection{or_suffix}', session['username']))
                    execute("UPDATE savings_accounts SET balance=balance+? WHERE id=?", (amt, sid))
                    _auto_post('1001', '2001', amt, cdate_post, f'SAV{sid}',
                               f'Member savings deposit — account #{sid}')
                    processed += 1

            elif key.startswith('sec_'):
                sid  = int(key[4:])
                acct = row("""
                    SELECT sa.*, la.disbursed_amount, la.cycle
                    FROM savings_accounts sa JOIN members m ON m.id=sa.member_id
                    LEFT JOIN loan_accounts la ON la.member_id=m.id AND la.status=1
                    WHERE sa.id=? AND sa.status=1
                """, (sid,))
                if acct and acct['disbursed_amount']:
                    sec_pct = 0.10 if (acct['cycle'] or 1) == 1 else 0.15
                    target  = float(acct['disbursed_amount']) * sec_pct
                    room    = max(0.0, target - float(acct['balance']))
                    amt     = min(amt, room)
                if acct and amt > 0:
                    insert("INSERT INTO savings_transactions(account_id,trans_date,credit,description,created_by) VALUES(?,?,?,?,?)",
                           (sid, cdate_post, amt, f'Security deposit — Group collection{or_suffix}', session['username']))
                    execute("UPDATE savings_accounts SET balance=balance+? WHERE id=?", (amt, sid))
                    _auto_post('1001', '2002', amt, cdate_post, f'SAV{sid}',
                               f'Security deposit — account #{sid}')
                    processed += 1

            elif key.startswith('gf_'):
                gf_lid = int(key[3:])
                if scalar("SELECT COUNT(*) FROM group_fund_transactions WHERE loan_id=? AND trans_date=?",
                          (gf_lid, cdate_post)):
                    continue
                gf_ln = row("SELECT la.member_id, la.group_id FROM loan_accounts la WHERE la.id=? AND la.status=1", (gf_lid,))
                if gf_ln:
                    insert("INSERT INTO group_fund_transactions(group_id,member_id,loan_id,trans_date,amount,description,created_by) VALUES(?,?,?,?,?,?,?)",
                           (gf_ln['group_id'], gf_ln['member_id'], gf_lid, cdate_post, amt, 'Group fund — collection', session['username']))
                    execute("UPDATE groups SET group_fund_balance=group_fund_balance+? WHERE id=?", (amt, gf_ln['group_id']))
                    _auto_post('1001', '2003', amt, cdate_post, f'GF{gf_lid}',
                               f'Group fund contribution — Loan #{gf_lid}')
                    processed += 1

        log_action('group_collection', f'Group {group_id}, Date {cdate_post}, {processed} tx')
        flash(f'Collection saved — {processed} transaction(s) recorded.', 'success')
        return redirect(url_for('collection', group_id=group_id, date=cdate_post))

    return render_template('collection.html', groups=groups_list, grp=grp, sheet=sheet,
                           group_id=group_id, cdate=cdate, is_holiday=is_holiday,
                           grp_gf_balance=grp_gf_balance, today_hub=today_hub, wd=wd)


# ── Loan Write-Off ─────────────────────────────────────────────────────────────

@app.route('/loans/<int:id>/writeoff', methods=['GET', 'POST'])
@login_required
@admin_required
def loan_writeoff(id):
    loan = row("""
        SELECT la.*, m.name AS member_name,
               ISNULL(g.name, 'Individual') AS group_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        WHERE la.id=?
    """, (id,))
    if not loan:
        flash('Loan not found.', 'danger')
        return redirect(url_for('loans'))
    if int(loan['status']) != 1:
        flash('Only active loans can be written off.', 'danger')
        return redirect(url_for('loan_detail', id=id))

    outstanding = float(loan['outstanding'] or 0)

    if request.method == 'POST':
        if outstanding <= 0:
            flash('Loan has no outstanding balance to write off.', 'warning')
            return redirect(url_for('loan_detail', id=id))

        write_off_date = request.form['write_off_date']
        reason         = request.form.get('reason', '').strip() or 'Write-off'

        payload = {'loan_id': id, 'amount': round(outstanding, 2), 'date': write_off_date, 'reason': reason}
        if not request_or_consume_approval('LOAN_WRITEOFF', 'loan', id,
                                           f'Write off Loan #{id}: {outstanding:,.2f}', payload):
            return redirect(url_for('loan_detail', id=id))

        # GL: DR 5202 Bad Debts Written Off, CR 1101/1102 Loans Receivable
        loan_acct = '1102' if loan.get('loan_type') == 'INDIVIDUAL' else '1101'
        _auto_post('5202', loan_acct, outstanding, write_off_date, f'WO{id}',
                   f'Loan write-off — Loan #{id}, {loan["member_name"]}')

        execute("""
            UPDATE loan_accounts
            SET status=3, outstanding=0, overdue_amount=0,
                write_off_date=?, write_off_amount=?
            WHERE id=?
        """, (write_off_date, outstanding, id))

        insert("""
            INSERT INTO loan_transactions(loan_id, trans_date, debit, description, created_by)
            VALUES(?, ?, ?, ?, ?)
        """, (id, write_off_date, outstanding,
              f'Loan written off — {reason}', session['username']))

        log_action('loan_writeoff',
                   f'Loan #{id}, Amount: {outstanding:,.2f}, Member: {loan["member_name"]}, Reason: {reason}')
        flash(f'Loan #{id} written off. GL entry posted for {outstanding:,.2f}.', 'success')
        return redirect(url_for('loan_detail', id=id))

    return render_template('loan_writeoff_confirm.html', loan=loan,
                           outstanding=outstanding,
                           loan_acct='1102' if loan.get('loan_type') == 'INDIVIDUAL' else '1101',
                           today=date.today().isoformat())
