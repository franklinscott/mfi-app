from app import app, row, rows, scalar, execute, insert, log_action, login_required, admin_required, manager_required, _apply_loan_repayment, cash_ops_required, LoanPaymentError, DatabaseError, mark_unit_of_work_failed, my_officer_id, can_access, deny_access
from flask import render_template, request, redirect, url_for, session, flash
from datetime import date, datetime, timedelta


def _next_working_day(d):
    """Return d advanced past any weekends and declared holidays."""
    holiday_set = set(str(h['date'])[:10] for h in rows("SELECT date FROM holidays"))
    while d.weekday() >= 5 or d.isoformat() in holiday_set:
        d += timedelta(days=1)
    return d


@app.route('/working-day')
@login_required
def working_day():
    from app import my_officer_id
    wd      = row("SELECT * FROM working_days WHERE status=1")
    history = rows("SELECT TOP 30 * FROM working_days ORDER BY date DESC")

    day_progress = []
    day_totals   = {}
    if wd:
        oid      = my_officer_id()
        oid_filt = "AND g.program_officer_id=?" if oid else ""
        p        = [str(wd['date']), str(wd['date']), str(wd['date']), wd['date'].weekday() + 1]
        if oid:
            p.append(oid)
        day_progress = rows(f"""
            SELECT g.id, g.name AS group_name, po.name AS officer_name,
                   ISNULL(exp.expected, 0)  AS expected,
                   ISNULL(col.collected, 0) AS collected,
                   ISNULL(sav.sav_collected, 0) AS sav_collected
            FROM groups g
            JOIN program_officers po ON po.id=g.program_officer_id
            LEFT JOIN (
                SELECT la.group_id, SUM(s.installment_amount - s.paid_amount) AS expected
                FROM loan_schedule s JOIN loan_accounts la ON la.id=s.loan_id
                WHERE s.due_date=? AND s.status!=1
                GROUP BY la.group_id
            ) exp ON exp.group_id=g.id
            LEFT JOIN (
                SELECT la.group_id, SUM(lt.credit) AS collected
                FROM loan_transactions lt JOIN loan_accounts la ON la.id=lt.loan_id
                WHERE lt.trans_date=? AND lt.credit>0
                GROUP BY la.group_id
            ) col ON col.group_id=g.id
            LEFT JOIN (
                SELECT m.group_id, SUM(st.credit) AS sav_collected
                FROM savings_transactions st JOIN savings_accounts sa ON sa.id=st.account_id
                JOIN members m ON m.id=sa.member_id
                WHERE st.trans_date=? AND st.credit>0
                GROUP BY m.group_id
            ) sav ON sav.group_id=g.id
            WHERE g.meeting_day=? AND g.status=1 {oid_filt}
            ORDER BY g.name
        """, p)

        for g in day_progress:
            exp  = float(g['expected']  or 0)
            col  = float(g['collected'] or 0)
            g['expected']      = exp
            g['collected']     = col
            g['sav_collected'] = float(g['sav_collected'] or 0)
            g['gap']           = max(0, exp - col)
            g['pct']           = min(100, round(col / exp * 100) if exp > 0 else (100 if col > 0 else 0))
            g['done']          = col > 0 and g['pct'] >= 99

        day_totals = {
            'expected'  : sum(float(g['expected'])      for g in day_progress),
            'collected' : sum(float(g['collected'])     for g in day_progress),
            'sav'       : sum(float(g['sav_collected']) for g in day_progress),
            'groups'    : len(day_progress),
            'done'      : sum(1 for g in day_progress if g['done']),
        }
        if day_totals['expected'] > 0:
            day_totals['pct'] = min(100, round(day_totals['collected'] / day_totals['expected'] * 100))
        else:
            day_totals['pct'] = 100 if day_totals['collected'] > 0 else 0

    suggested_date = _next_working_day(date.today()).isoformat()
    return render_template('working_day.html', wd=wd, history=history,
                           day_progress=day_progress, day_totals=day_totals,
                           today=date.today().isoformat(),
                           suggested_date=suggested_date)


@app.route('/working-day/<int:id>')
@login_required
def working_day_detail(id):
    wd = row("SELECT * FROM working_days WHERE id=?", (id,))
    if not wd:
        flash('Working day not found.', 'danger')
        return redirect(url_for('working_day'))

    d = str(wd['date'])

    loan_summary = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               COUNT(DISTINCT lt.id) AS tx_count,
               ISNULL(SUM(lt.credit), 0) AS collected,
               ISNULL(SUM(lt.debit),  0) AS disbursed
        FROM loan_transactions lt
        JOIN loan_accounts la ON la.id=lt.loan_id
        JOIN groups g ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE lt.trans_date=?
        GROUP BY g.name, po.name
        ORDER BY g.name
    """, (d,))

    sav_summary = rows("""
        SELECT g.name AS group_name,
               ISNULL(SUM(CASE WHEN st.credit>0 THEN st.credit ELSE 0 END), 0) AS deposited,
               ISNULL(SUM(CASE WHEN st.debit>0  THEN st.debit  ELSE 0 END), 0) AS withdrawn
        FROM savings_transactions st
        JOIN savings_accounts sa ON sa.id=st.account_id
        JOIN members m ON m.id=sa.member_id
        LEFT JOIN groups g ON g.id=m.group_id
        WHERE st.trans_date=?
        GROUP BY g.name
        ORDER BY g.name
    """, (d,))

    totals = {
        'collected' : float(scalar("SELECT ISNULL(SUM(credit),0) FROM loan_transactions WHERE trans_date=? AND credit>0", (d,)) or 0),
        'disbursed' : float(scalar("SELECT ISNULL(SUM(debit), 0) FROM loan_transactions WHERE trans_date=? AND debit>0",  (d,)) or 0),
        'sav_dep'   : float(scalar("SELECT ISNULL(SUM(st.credit),0) FROM savings_transactions st WHERE st.trans_date=? AND st.credit>0", (d,)) or 0),
        'sav_wd'    : float(scalar("SELECT ISNULL(SUM(st.debit), 0) FROM savings_transactions st WHERE st.trans_date=? AND st.debit>0",  (d,)) or 0),
        'members_served': scalar("""
            SELECT COUNT(DISTINCT la.member_id) FROM loan_transactions lt
            JOIN loan_accounts la ON la.id=lt.loan_id WHERE lt.trans_date=? AND lt.credit>0
        """, (d,)) or 0,
    }
    overdue_count = scalar("""
        SELECT COUNT(*) FROM loan_schedule WHERE due_date=? AND status!=1
          AND (installment_amount - paid_amount) > 0
    """, (d,)) or 0

    return render_template('working_day_detail.html', wd=wd,
                           loan_summary=loan_summary, sav_summary=sav_summary,
                           totals=totals, overdue_count=overdue_count)


@app.route('/working-day/open', methods=['POST'])
@login_required
@manager_required
def open_day():
    requested = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
    adjusted  = _next_working_day(requested)
    d         = adjusted.isoformat()

    if adjusted != requested:
        day_name = requested.strftime('%A')
        flash(f'{requested.isoformat()} is a {day_name}/holiday — moved to next working day: {d}.', 'info')

    if row("SELECT id FROM working_days WHERE date=?", (d,)):
        flash(f'Working day {d} already exists.', 'warning')
    elif row("SELECT id FROM working_days WHERE status=1"):
        flash('Please close the current open day first.', 'warning')
    else:
        insert("INSERT INTO working_days(date,status,opened_by,opened_at) VALUES(?,1,?,GETDATE())",
               (d, session['username']))
        log_action('open_day', d)
        flash(f'Working day {d} opened.', 'success')
    return redirect(url_for('working_day'))


@app.route('/working-day/close', methods=['POST'])
@login_required
@manager_required
def close_day():
    wd = row("SELECT * FROM working_days WHERE status=1")
    if not wd:
        flash('No open working day.', 'warning')
        return redirect(url_for('working_day'))
    missing = scalar("""
        SELECT COUNT(*) FROM loan_schedule s
        JOIN loan_accounts la ON la.id=s.loan_id
        WHERE s.due_date=? AND s.status NOT IN (1)
          AND (s.installment_amount - s.paid_amount) > 0
          AND (s.comments IS NULL OR LTRIM(RTRIM(s.comments))='')
    """, (wd['date'],))
    if missing:
        flash(f'Cannot close: {missing} overdue record(s) missing comments. Open Daily Overdue Report first.', 'danger')
        return redirect(url_for('overdue_report'))
    batch_count = int(scalar("""
        SELECT COUNT(*) FROM collection_batches WHERE collection_date=?
    """, (wd['date'],)) or 0)
    cashup_count = int(scalar("""
        SELECT COUNT(*) FROM cash_consolidations WHERE trans_date=?
    """, (wd['date'],)) or 0)
    if batch_count > 0 and cashup_count == 0:
        flash('Cannot close: loan officer collections have not been counted and deposited to bank. Open Cash Consolidation first.', 'danger')
        return redirect(url_for('cash_consolidation', date=wd['date']))
    gl_missing = 0
    gl_missing += int(scalar("""
        SELECT COUNT(*)
        FROM loan_transactions lt
        WHERE lt.trans_date=?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CONCAT('LN', lt.loan_id, '%')
                AND je.entry_date=lt.trans_date
          )
    """, (wd['date'],)) or 0)
    gl_missing += int(scalar("""
        SELECT COUNT(*)
        FROM savings_transactions st
        WHERE st.trans_date=?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CONCAT('SAV', st.account_id, '%')
                AND je.entry_date=st.trans_date
          )
    """, (wd['date'],)) or 0)
    gl_missing += int(scalar("""
        SELECT COUNT(*)
        FROM fee_transactions ft
        WHERE ft.trans_date=?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CASE WHEN ft.loan_id IS NOT NULL THEN CONCAT('LN', ft.loan_id, '%')
                                           ELSE CONCAT('MEM', ft.member_id, '%') END
                AND je.entry_date=ft.trans_date
          )
    """, (wd['date'],)) or 0)
    gl_missing += int(scalar("""
        SELECT COUNT(*)
        FROM group_fund_transactions gft
        WHERE gft.trans_date=?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CONCAT('GF', gft.loan_id, '%')
                AND je.entry_date=gft.trans_date
          )
    """, (wd['date'],)) or 0)
    if gl_missing:
        flash(f'Cannot close: {gl_missing} transaction(s) are missing GL postings. Open GL Posting Control first.', 'danger')
        return redirect(url_for('gl_posting_control', **{'from': wd['date'], 'to': wd['date']}))
    execute("UPDATE working_days SET status=2, closed_by=?, closed_at=GETDATE() WHERE id=?",
            (session['username'], wd['id']))
    log_action('close_day', str(wd['date']))
    flash(f'Working day {wd["date"]} closed.', 'success')
    return redirect(url_for('working_day'))


@app.route('/working-day/overdue')
@login_required
def overdue_report():
    wd     = row("SELECT * FROM working_days WHERE status=1")
    overdue = []
    if wd:
        overdue = rows("""
            SELECT s.id AS schedule_id, s.due_date, s.installment_amount,
                   s.paid_amount, s.installment_amount-s.paid_amount AS overdue_amt,
                   s.comments, la.id AS loan_id, la.outstanding,
                   m.name AS member_name, m.passbook_no,
                   ISNULL(g.name, 'Individual') AS group_name
            FROM loan_schedule s
            JOIN loan_accounts la ON la.id=s.loan_id
            JOIN members m ON m.id=la.member_id
            LEFT JOIN groups g ON g.id=la.group_id
            WHERE s.due_date=? AND (s.installment_amount - s.paid_amount) > 0
            ORDER BY g.name, m.passbook_no
        """, (wd['date'],))
    return render_template('overdue.html', wd=wd, overdue=overdue)


@app.route('/working-day/overdue/comment', methods=['POST'])
@login_required
def save_overdue_comment():
    execute("UPDATE loan_schedule SET comments=? WHERE id=?",
            (request.form['comments'], request.form['schedule_id']))
    return redirect(url_for('overdue_report'))


@app.route('/working-day/overdue/save-all', methods=['POST'])
@login_required
@cash_ops_required
def save_overdue_all():
    wd    = row("SELECT date FROM working_days WHERE status=1")
    if not wd:
        flash('No working day is open. Cannot record payments.', 'danger')
        return redirect(url_for('overdue_report'))
    rdate = str(wd['date'])
    paid  = 0
    for key, val in request.form.items():
        if key.startswith('pay_') and val:
            try:
                amt = float(val)
            except ValueError:
                continue
            if amt > 0:
                lid  = int(key[4:])
                if not can_access('loan', lid):
                    mark_unit_of_work_failed(f'loan #{lid} is outside your portfolio')
                    return deny_access('loan', lid)
                loan = row("SELECT * FROM loan_accounts WHERE id=? AND status=1", (lid,))
                if loan:
                    try:
                        _apply_loan_repayment(lid, loan, amt, rdate, 'Overdue payment — daily report')
                    except (LoanPaymentError, DatabaseError) as e:
                        # All-or-nothing: none of this form's payments are kept.
                        mark_unit_of_work_failed(e)
                        flash(f'No payments were saved. Loan #{lid}: {e}', 'danger')
                        return redirect(url_for('overdue_report'))
                    log_action('overdue_pay', f'Loan {lid}, Amount {amt}')
                    paid += 1
        elif key.startswith('comment_') and val is not None:
            sid = int(key[8:])
            execute("UPDATE loan_schedule SET comments=? WHERE id=?", (val, sid))
    if paid:
        flash(f'{paid} payment(s) recorded from overdue report.', 'success')
    return redirect(url_for('overdue_report'))


# ── Member Search ─────────────────────────────────────────────────────────────

@app.route('/search')
@login_required
def member_search():
    q       = request.args.get('q', '').strip()
    results = []
    oid = my_officer_id()
    scope_sql = ("AND (m.group_id IS NULL OR g.program_officer_id=?)") if oid else ""
    if q:
        results = rows(f"""
            SELECT m.id, m.passbook_no, m.name, m.national_id, m.status,
                   ISNULL(g.name, 'Individual') AS group_name,
                   CASE WHEN m.group_id IS NULL THEN 'individual' ELSE 'group' END AS member_type,
                   la.id AS loan_id, la.outstanding, la.status AS loan_status,
                   la.overdue_amount
            FROM members m
            LEFT JOIN groups g ON g.id=m.group_id
            LEFT JOIN loan_accounts la ON la.member_id=m.id AND la.status=1
            WHERE (m.name LIKE ? OR CAST(m.passbook_no AS NVARCHAR) LIKE ? OR m.national_id LIKE ?)
              {scope_sql}
            ORDER BY m.name
        """, (f'%{q}%', f'%{q}%', f'%{q}%') + ((oid,) if oid else ()))
    return render_template('member_search.html', results=results, q=q)


# ── Holidays ──────────────────────────────────────────────────────────────────

@app.route('/holidays', methods=['GET', 'POST'])
@login_required
@admin_required
def holidays():
    if request.method == 'POST':
        hdate = request.form['date']
        desc  = request.form.get('description', '').strip()

        if row("SELECT id FROM holidays WHERE date=?", (hdate,)):
            flash(f'{hdate} is already declared as a holiday.', 'warning')
            return redirect(url_for('holidays'))

        insert("INSERT INTO holidays(date, description, created_by) VALUES(?,?,?)",
               (hdate, desc, session['username']))

        affected = rows("""
            SELECT s.id, s.due_date FROM loan_schedule s
            WHERE s.due_date = ? AND s.status != 1
        """, (hdate,))

        rescheduled = 0
        for s in affected:
            new_date = datetime.strptime(hdate, '%Y-%m-%d').date() + timedelta(weeks=1)
            while row("SELECT id FROM holidays WHERE date=?", (new_date.isoformat(),)):
                new_date += timedelta(weeks=1)
            execute("UPDATE loan_schedule SET due_date=? WHERE id=?",
                    (new_date.isoformat(), s['id']))
            rescheduled += 1

        log_action('add_holiday', f'{hdate} — {desc}. {rescheduled} installment(s) rescheduled.')
        flash(f'Holiday saved. {rescheduled} installment(s) rescheduled to next meeting day.', 'success')
        return redirect(url_for('holidays'))

    hols = rows("SELECT * FROM holidays ORDER BY date DESC")
    return render_template('holidays.html', holidays=hols)


@app.route('/holidays/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def holiday_delete(id):
    h = row("SELECT * FROM holidays WHERE id=?", (id,))
    if h:
        execute("DELETE FROM holidays WHERE id=?", (id,))
        log_action('delete_holiday', str(h['date']))
        flash(f'Holiday {h["date"]} removed. '
              f'Note: installments that were rescheduled away from this date remain on their new dates.',
              'info')
    return redirect(url_for('holidays'))
