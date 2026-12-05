from app import (app, row, rows, scalar, execute, insert, db_transaction,
                 _insert_c, _execute_c, log_action, login_required, admin_required,
                 manager_required, accountant_required, request_or_consume_approval,
                 assert_period_open, PeriodLockedError, journal_line_tags_supported)
from flask import render_template, request, redirect, url_for, session, flash
from datetime import date, timedelta
from decimal import Decimal


@app.route('/accounts')
@login_required
@accountant_required
def gl_accounts():
    data = rows("SELECT * FROM gl_accounts WHERE is_active=1 ORDER BY code")
    return render_template('gl_accounts.html', accounts=data)


@app.route('/accounts/new', methods=['GET', 'POST'])
@login_required
@accountant_required
def gl_account_new():
    if request.method == 'POST':
        insert("INSERT INTO gl_accounts(code,name,type,sort_order) VALUES(?,?,?,?)",
               (request.form['code'], request.form['name'],
                request.form['type'], request.form.get('sort_order', 0)))
        flash('Account added.', 'success')
        return redirect(url_for('gl_accounts'))
    return render_template('gl_account_form.html', a=None)


@app.route('/accounts/journal', methods=['GET', 'POST'])
@login_required
@accountant_required
def journal():
    accounts = rows("SELECT * FROM gl_accounts WHERE is_active=1 ORDER BY code")
    if request.method == 'POST':
        accs    = request.form.getlist('account_id') or request.form.getlist('account_id[]')
        debits  = request.form.getlist('debit') or request.form.getlist('debit[]')
        credits = request.form.getlist('credit') or request.form.getlist('credit[]')
        memos   = request.form.getlist('memo') or request.form.getlist('memo[]')
        lines = []
        for acc, d, cr, memo in zip(accs, debits, credits, memos):
            debit = round(float(d or 0), 2)
            credit = round(float(cr or 0), 2)
            if acc and (debit or credit):
                lines.append((acc, debit, credit, memo))
        total_debit = round(sum(l[1] for l in lines), 2)
        total_credit = round(sum(l[2] for l in lines), 2)
        if not lines:
            flash('Journal entry must contain at least one debit or credit line.', 'danger')
            return render_template('journal_form.html', accounts=accounts)
        if abs(total_debit - total_credit) > 0.01:
            flash(f'Journal is not balanced. Debit {total_debit:,.2f} differs from credit {total_credit:,.2f}.', 'danger')
            return render_template('journal_form.html', accounts=accounts)

        payload = {
            'entry_date': request.form['entry_date'],
            'reference': request.form.get('reference', ''),
            'description': request.form.get('description', ''),
            'lines': lines,
            'total_debit': total_debit,
            'total_credit': total_credit,
        }
        if not request_or_consume_approval('MANUAL_JOURNAL', 'journal', 0,
                                           f'Manual journal {total_debit:,.2f} on {request.form["entry_date"]}', payload):
            return redirect(url_for('journal_list'))

        with db_transaction() as c:
            eid = _insert_c(c, "INSERT INTO journal_entries(entry_date,reference,description,created_by) VALUES(?,?,?,?)",
                            (request.form['entry_date'], request.form.get('reference', ''),
                             request.form.get('description', ''), session['username']))
            for acc, debit, credit, memo in lines:
                _insert_c(c, "INSERT INTO journal_lines(entry_id,account_id,debit,credit,memo) VALUES(?,?,?,?,?)",
                          (eid, acc, debit, credit, memo))
        log_action('journal_entry', f'Entry #{eid}')
        flash('Journal entry saved.', 'success')
        return redirect(url_for('journal_list'))
    return render_template('journal_form.html', accounts=accounts)


@app.route('/accounts/journal/list')
@login_required
@accountant_required
def journal_list():
    data = rows("""
        SELECT
            je.id,
            je.entry_date,
            je.reference,
            je.description,
            je.created_by,
            je.reversed_by_entry_id,
            je.reversal_of_entry_id,
            je.reversal_reason,
            je.reversed_at,
            je.created_at,
            ISNULL(jl_agg.line_count, 0) AS line_count,
            ISNULL(jl_agg.total_debit, 0) AS total_debit
        FROM journal_entries je
        LEFT JOIN (
            SELECT entry_id, COUNT(*) AS line_count, SUM(debit) AS total_debit
            FROM journal_lines
            GROUP BY entry_id
        ) jl_agg ON jl_agg.entry_id = je.id
        ORDER BY je.entry_date DESC, je.id DESC
    """)
    return render_template('journal_list.html', entries=data)


@app.route('/accounts/journal/<int:id>/reverse', methods=['POST'])
@login_required
@accountant_required
def journal_reverse(id):
    original = row("SELECT * FROM journal_entries WHERE id=?", (id,))
    if not original:
        flash('Journal entry not found.', 'danger')
        return redirect(url_for('journal_list'))
    if original.get('reversed_by_entry_id'):
        flash('This journal entry has already been reversed.', 'warning')
        return redirect(url_for('journal_list'))
    if original.get('reversal_of_entry_id'):
        flash('A reversal entry cannot itself be reversed here. Post a correcting journal if needed.', 'warning')
        return redirect(url_for('journal_list'))

    reason = request.form.get('reason', '').strip()
    if len(reason) < 5:
        flash('Enter a clear reversal reason.', 'danger')
        return redirect(url_for('journal_list'))

    lines = rows("SELECT * FROM journal_lines WHERE entry_id=? ORDER BY id", (id,))
    if not lines:
        flash('Journal entry has no lines to reverse.', 'danger')
        return redirect(url_for('journal_list'))

    rdate = request.form.get('entry_date') or date.today().isoformat()
    payload = {'journal_id': id, 'entry_date': rdate, 'reason': reason}
    if not request_or_consume_approval('JOURNAL_REVERSAL', 'journal', id,
                                       f'Reverse journal #{id}: {reason}', payload):
        return redirect(url_for('journal_list'))

    ref = f"REV-{original.get('reference') or id}"
    desc = f"Reversal of journal #{id}: {reason}"
    with db_transaction() as c:
        rev_id = _insert_c(c, """
            INSERT INTO journal_entries
              (entry_date,reference,description,created_by,reversal_of_entry_id,reversal_reason)
            VALUES(?,?,?,?,?,?)
        """, (rdate, ref[:50], desc[:300], session['username'], id, reason[:300]))
        tagged = journal_line_tags_supported()
        for ln in lines:
            if tagged:
                _insert_c(c, """
                    INSERT INTO journal_lines(entry_id,account_id,debit,credit,memo,
                                              loan_id,savings_account_id,member_id)
                    VALUES(?,?,?,?,?,?,?,?)
                """, (rev_id, ln['account_id'], ln['credit'] or 0, ln['debit'] or 0,
                      f"Reversal of line #{ln['id']}", ln.get('loan_id'),
                      ln.get('savings_account_id'), ln.get('member_id')))
            else:
                _insert_c(c, """
                    INSERT INTO journal_lines(entry_id,account_id,debit,credit,memo)
                    VALUES(?,?,?,?,?)
                """, (rev_id, ln['account_id'], ln['credit'] or 0, ln['debit'] or 0,
                      f"Reversal of line #{ln['id']}"))
        _execute_c(c, """
            UPDATE journal_entries
            SET reversed_by_entry_id=?, reversed_at=GETDATE(), reversal_reason=?
            WHERE id=?
        """, (rev_id, reason[:300], id))
    log_action('journal_reverse', f'Journal #{id} reversed by #{rev_id}: {reason}')
    flash(f'Journal #{id} reversed by entry #{rev_id}.', 'success')
    return redirect(url_for('journal_list'))


@app.route('/accounts/trial-balance')
@login_required
@accountant_required
def trial_balance():
    as_of = request.args.get('date', date.today().isoformat())
    data  = rows("""
        SELECT a.code, a.name, a.type,
               ISNULL(SUM(jl.debit),0)  AS total_debit,
               ISNULL(SUM(jl.credit),0) AS total_credit,
               ISNULL(SUM(jl.debit),0) - ISNULL(SUM(jl.credit),0) AS balance
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date<=?)
            ON jl.account_id=a.id
        WHERE a.is_active=1
        GROUP BY a.id, a.code, a.name, a.type
        HAVING ISNULL(SUM(jl.debit),0)!=0 OR ISNULL(SUM(jl.credit),0)!=0
        ORDER BY a.code
    """, (as_of,))
    total_dr = sum(float(r['total_debit'])  for r in data)
    total_cr = sum(float(r['total_credit']) for r in data)
    return render_template('trial_balance.html', data=data, as_of=as_of,
                           total_dr=total_dr, total_cr=total_cr)


@app.route('/accounts/income-statement')
@login_required
@accountant_required
def income_statement():
    yr_start  = date(date.today().year, 1, 1).isoformat()
    from_date = request.args.get('from', yr_start)
    to_date   = request.args.get('to',   date.today().isoformat())

    revenue = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.credit),0) - ISNULL(SUM(jl.debit),0) AS amount
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date>=? AND je.entry_date<=?
                AND ISNULL(je.reference,'') NOT LIKE 'YECLOSE-%'
                AND ISNULL(je.reference,'') NOT LIKE 'REV-YECLOSE-%')
            ON jl.account_id=a.id
        WHERE a.type='INCOME' AND a.is_active=1
        GROUP BY a.id, a.code, a.name
        ORDER BY a.code
    """, (from_date, to_date))
    for r in revenue:
        r['amount'] = float(r['amount'] or 0)

    expenses = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.debit),0) - ISNULL(SUM(jl.credit),0) AS amount
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date>=? AND je.entry_date<=?
                AND ISNULL(je.reference,'') NOT LIKE 'YECLOSE-%'
                AND ISNULL(je.reference,'') NOT LIKE 'REV-YECLOSE-%')
            ON jl.account_id=a.id
        WHERE a.type='EXPENSE' AND a.is_active=1
        GROUP BY a.id, a.code, a.name
        ORDER BY a.code
    """, (from_date, to_date))
    for r in expenses:
        r['amount'] = float(r['amount'] or 0)

    total_revenue  = sum(r['amount'] for r in revenue)
    total_expenses = sum(r['amount'] for r in expenses)
    net_income     = round(total_revenue - total_expenses, 2)
    stat_reserve   = round(net_income * 0.10, 2) if net_income > 0 else 0.0
    distributable  = round(net_income - stat_reserve, 2)

    return render_template('income_statement.html',
                           revenue=revenue, expenses=expenses,
                           total_revenue=total_revenue, total_expenses=total_expenses,
                           net_income=net_income, stat_reserve=stat_reserve,
                           distributable=distributable,
                           from_date=from_date, to_date=to_date)


@app.route('/accounts/balance-sheet')
@login_required
@accountant_required
def balance_sheet():
    as_of = request.args.get('date', date.today().isoformat())

    assets = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.debit),0) - ISNULL(SUM(jl.credit),0) AS balance
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date<=?)
            ON jl.account_id=a.id
        WHERE a.type='ASSET' AND a.is_active=1
        GROUP BY a.id, a.code, a.name
        ORDER BY a.code
    """, (as_of,))
    for r in assets:
        r['balance'] = float(r['balance'] or 0)

    liabilities = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.credit),0) - ISNULL(SUM(jl.debit),0) AS balance
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date<=?)
            ON jl.account_id=a.id
        WHERE a.type='LIABILITY' AND a.is_active=1
        GROUP BY a.id, a.code, a.name
        ORDER BY a.code
    """, (as_of,))
    for r in liabilities:
        r['balance'] = float(r['balance'] or 0)

    equity = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.credit),0) - ISNULL(SUM(jl.debit),0) AS balance
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date<=?)
            ON jl.account_id=a.id
        WHERE a.type='EQUITY' AND a.is_active=1
        GROUP BY a.id, a.code, a.name
        ORDER BY a.code
    """, (as_of,))
    for r in equity:
        r['balance'] = float(r['balance'] or 0)

    # Income less expenses not yet closed to Retained Earnings, up to as_of.
    # (All years: once a year is closed its income/expense accounts net to 0.)
    net_income = float(scalar("""
        SELECT ISNULL(SUM(CASE WHEN a.type='INCOME'  THEN jl.credit - jl.debit
                               WHEN a.type='EXPENSE' THEN -(jl.debit - jl.credit)
                               ELSE 0 END), 0)
        FROM journal_lines jl
        JOIN journal_entries je ON je.id=jl.entry_id
        JOIN gl_accounts a ON a.id=jl.account_id
        WHERE je.entry_date<=? AND a.type IN ('INCOME','EXPENSE')
    """, (as_of,)) or 0)

    total_assets      = sum(r['balance'] for r in assets)
    total_liabilities = sum(r['balance'] for r in liabilities)
    total_equity      = sum(r['balance'] for r in equity)

    return render_template('balance_sheet.html',
                           assets=assets, liabilities=liabilities, equity=equity,
                           total_assets=total_assets,
                           total_liabilities=total_liabilities,
                           total_equity=total_equity,
                           net_income=net_income,
                           as_of=as_of)


@app.route('/accounts/reconciliation')
@login_required
@accountant_required
def accounting_reconciliation():
    as_of = request.args.get('date', date.today().isoformat())

    def gl_balance(code, normal='DR'):
        net = float(scalar("""
            SELECT ISNULL(SUM(jl.debit - jl.credit), 0)
            FROM gl_accounts a
            LEFT JOIN (journal_lines jl
                JOIN journal_entries je ON je.id=jl.entry_id
                    AND je.entry_date<=?)
                ON jl.account_id=a.id
            WHERE a.code=?
        """, (as_of, code)) or 0)
        return round(net if normal == 'DR' else -net, 2)

    def op_principal(loan_type):
        return round(float(scalar("""
            SELECT ISNULL(SUM(
                CASE
                  WHEN (ISNULL(disbursed_amount,0) + ISNULL(service_charge,0)) = 0 THEN 0
                  ELSE ISNULL(outstanding,0) * ISNULL(disbursed_amount,0)
                       / (ISNULL(disbursed_amount,0) + ISNULL(service_charge,0))
                END
            ), 0)
            FROM loan_accounts
            WHERE status=1 AND loan_type=?
        """, (loan_type,)) or 0), 2)

    checks = [
        {
            'area': 'Group loan principal',
            'account': '1101',
            'operational': op_principal('GROUP'),
            'gl': gl_balance('1101', 'DR'),
        },
        {
            'area': 'Individual loan principal',
            'account': '1102',
            'operational': op_principal('INDIVIDUAL'),
            'gl': gl_balance('1102', 'DR'),
        },
        {
            'area': 'Member savings liability',
            'account': '2001',
            'operational': round(float(scalar("""
                SELECT ISNULL(SUM(sa.balance),0)
                FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
                WHERE sa.status=1 AND p.type='SAVINGS'
            """) or 0), 2),
            'gl': gl_balance('2001', 'CR'),
        },
        {
            'area': 'Security deposit liability',
            'account': '2002',
            'operational': round(float(scalar("""
                SELECT ISNULL(SUM(sa.balance),0)
                FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
                WHERE sa.status=1 AND p.type='SECURITY'
            """) or 0), 2),
            'gl': gl_balance('2002', 'CR'),
        },
        {
            'area': 'Group fund liability',
            'account': '2003',
            'operational': round(float(scalar("SELECT ISNULL(SUM(group_fund_balance),0) FROM groups WHERE status=1") or 0), 2),
            'gl': gl_balance('2003', 'CR'),
        },
        {
            'area': 'Passbook fee income',
            'account': '4103',
            'operational': round(float(scalar("SELECT ISNULL(SUM(amount),0) FROM fee_transactions WHERE fee_type='PASSBOOK' AND trans_date<=?", (as_of,)) or 0), 2),
            'gl': gl_balance('4103', 'CR'),
        },
        {
            'area': 'Admission fee income',
            'account': '4104',
            'operational': round(float(scalar("SELECT ISNULL(SUM(amount),0) FROM fee_transactions WHERE fee_type='ADMISSION' AND trans_date<=?", (as_of,)) or 0), 2),
            'gl': gl_balance('4104', 'CR'),
        },
        {
            'area': 'Loan insurance income',
            'account': '4105',
            'operational': round(float(scalar("SELECT ISNULL(SUM(amount),0) FROM fee_transactions WHERE fee_type='LOAN_INSURANCE' AND trans_date<=?", (as_of,)) or 0), 2),
            'gl': gl_balance('4105', 'CR'),
        },
    ]

    for c in checks:
        c['difference'] = round(c['gl'] - c['operational'], 2)
        c['ok'] = abs(c['difference']) < 0.01

    total_mismatch = round(sum(abs(c['difference']) for c in checks), 2)
    return render_template('accounting_reconciliation.html',
                           checks=checks, as_of=as_of,
                           total_mismatch=total_mismatch)


@app.route('/accounts/posting-control')
@login_required
@accountant_required
def gl_posting_control():
    from_date = request.args.get('from', date.today().isoformat())
    to_date = request.args.get('to', date.today().isoformat())

    exceptions = []

    loan_ex = rows("""
        SELECT 'Loan Transaction' AS source, lt.id, lt.trans_date, m.name AS member_name,
               CONCAT('LN', lt.loan_id) AS expected_ref,
               CASE WHEN lt.debit > 0 THEN lt.debit ELSE lt.credit END AS amount,
               lt.description
        FROM loan_transactions lt
        JOIN loan_accounts la ON la.id=lt.loan_id
        JOIN members m ON m.id=la.member_id
        WHERE lt.trans_date BETWEEN ? AND ?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CONCAT('LN', lt.loan_id, '%')
                AND je.entry_date=lt.trans_date
          )
        ORDER BY lt.trans_date DESC, lt.id DESC
    """, (from_date, to_date))
    exceptions.extend(loan_ex)

    savings_ex = rows("""
        SELECT 'Savings Transaction' AS source, st.id, st.trans_date, m.name AS member_name,
               CONCAT('SAV', st.account_id) AS expected_ref,
               CASE WHEN st.debit > 0 THEN st.debit ELSE st.credit END AS amount,
               st.description
        FROM savings_transactions st
        JOIN savings_accounts sa ON sa.id=st.account_id
        JOIN members m ON m.id=sa.member_id
        WHERE st.trans_date BETWEEN ? AND ?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CONCAT('SAV', st.account_id, '%')
                AND je.entry_date=st.trans_date
          )
        ORDER BY st.trans_date DESC, st.id DESC
    """, (from_date, to_date))
    exceptions.extend(savings_ex)

    fee_ex = rows("""
        SELECT 'Fee Transaction' AS source, ft.id, ft.trans_date, m.name AS member_name,
               CASE WHEN ft.loan_id IS NOT NULL THEN CONCAT('LN', ft.loan_id)
                    ELSE CONCAT('MEM', ft.member_id) END AS expected_ref,
               ft.amount,
               ft.fee_type AS description
        FROM fee_transactions ft
        JOIN members m ON m.id=ft.member_id
        WHERE ft.trans_date BETWEEN ? AND ?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CASE WHEN ft.loan_id IS NOT NULL THEN CONCAT('LN', ft.loan_id, '%')
                                           ELSE CONCAT('MEM', ft.member_id, '%') END
                AND je.entry_date=ft.trans_date
          )
        ORDER BY ft.trans_date DESC, ft.id DESC
    """, (from_date, to_date))
    exceptions.extend(fee_ex)

    gf_ex = rows("""
        SELECT 'Group Fund' AS source, gft.id, gft.trans_date, m.name AS member_name,
               CONCAT('GF', gft.loan_id) AS expected_ref,
               gft.amount,
               gft.description
        FROM group_fund_transactions gft
        JOIN members m ON m.id=gft.member_id
        WHERE gft.trans_date BETWEEN ? AND ?
          AND NOT EXISTS (
              SELECT 1 FROM journal_entries je
              WHERE je.reference LIKE CONCAT('GF', gft.loan_id, '%')
                AND je.entry_date=gft.trans_date
          )
        ORDER BY gft.trans_date DESC, gft.id DESC
    """, (from_date, to_date))
    exceptions.extend(gf_ex)

    exceptions.sort(key=lambda r: (str(r['trans_date']), r['source'], r['id']), reverse=True)
    total_amount = round(sum(float(r['amount'] or 0) for r in exceptions), 2)

    return render_template('gl_posting_control.html',
                           exceptions=exceptions,
                           from_date=from_date,
                           to_date=to_date,
                           total_amount=total_amount)


@app.route('/accounts/loan-loss-provision')
@login_required
@accountant_required
def loan_loss_provision():
    as_of = request.args.get('date', date.today().isoformat())

    # Loans with at least one overdue unpaid installment
    par_loans = rows("""
        SELECT la.id, la.outstanding, m.name AS member_name,
               ISNULL(g.name, 'Individual') AS group_name,
               MIN(s.due_date) AS oldest_overdue,
               DATEDIFF(day, MIN(s.due_date), ?) AS days_overdue
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        JOIN loan_schedule s ON s.loan_id=la.id
            AND (s.installment_amount - s.paid_amount) > 0
            AND s.status != 1
            AND s.due_date <= ?
        WHERE la.status=1 AND la.outstanding > 0
        GROUP BY la.id, la.outstanding, m.name, g.name
        ORDER BY days_overdue DESC
    """, (as_of, as_of))

    # Performing loans (no overdue installment)
    current_loans = rows("""
        SELECT la.id, la.outstanding, m.name AS member_name,
               ISNULL(g.name, 'Individual') AS group_name,
               0 AS days_overdue
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        WHERE la.status=1 AND la.outstanding > 0
          AND la.id NOT IN (
              SELECT DISTINCT loan_id FROM loan_schedule
              WHERE (installment_amount - paid_amount) > 0
                AND status != 1 AND due_date <= ?
          )
    """, (as_of,))

    buckets = {
        'current': {'label': 'Performing (0 days)',  'rate': 0.00, 'loans': [], 'portfolio': 0.0, 'provision': 0.0},
        'b1_30':   {'label': '1–30 days overdue',    'rate': 0.10, 'loans': [], 'portfolio': 0.0, 'provision': 0.0},
        'b31_60':  {'label': '31–60 days overdue',   'rate': 0.25, 'loans': [], 'portfolio': 0.0, 'provision': 0.0},
        'b61_90':  {'label': '61–90 days overdue',   'rate': 0.50, 'loans': [], 'portfolio': 0.0, 'provision': 0.0},
        'b91plus': {'label': 'Over 90 days (Loss)',   'rate': 1.00, 'loans': [], 'portfolio': 0.0, 'provision': 0.0},
    }

    for l in current_loans:
        l['outstanding'] = float(l['outstanding'] or 0)
        buckets['current']['loans'].append(l)
        buckets['current']['portfolio'] += l['outstanding']

    for l in par_loans:
        l['outstanding']  = float(l['outstanding'] or 0)
        l['days_overdue'] = int(l['days_overdue'] or 0)
        d = l['days_overdue']
        if d <= 0:
            key = 'current'
        elif d <= 30:
            key = 'b1_30'
        elif d <= 60:
            key = 'b31_60'
        elif d <= 90:
            key = 'b61_90'
        else:
            key = 'b91plus'
        buckets[key]['loans'].append(l)
        buckets[key]['portfolio'] += l['outstanding']

    for b in buckets.values():
        b['provision'] = round(b['portfolio'] * b['rate'], 2)

    total_portfolio = sum(b['portfolio'] for b in buckets.values())
    total_provision = sum(b['provision'] for b in buckets.values())
    par_30 = sum(buckets[k]['portfolio'] for k in ('b1_30', 'b31_60', 'b61_90', 'b91plus'))
    par_30_pct = round(par_30 / total_portfolio * 100, 2) if total_portfolio > 0 else 0.0

    return render_template('loan_loss_provision.html',
                           buckets=buckets,
                           total_portfolio=total_portfolio,
                           total_provision=total_provision,
                           par_30=par_30, par_30_pct=par_30_pct,
                           as_of=as_of)


@app.route('/accounts/periods', methods=['GET', 'POST'])
@login_required
@accountant_required
def accounting_periods():
    if request.method == 'POST':
        period_name = request.form.get('period_name', '').strip()
        start_date = request.form.get('start_date')
        end_date = request.form.get('end_date')
        notes = request.form.get('notes', '').strip()
        action = request.form.get('action', 'lock')
        if not period_name or not start_date or not end_date:
            flash('Period name, start date and end date are required.', 'danger')
            return redirect(url_for('accounting_periods'))
        if start_date > end_date:
            flash('Start date cannot be after end date.', 'danger')
            return redirect(url_for('accounting_periods'))
        if action == 'lock':
            if row("""
                SELECT id FROM accounting_periods
                WHERE status='LOCKED' AND NOT (? > end_date OR ? < start_date)
            """, (start_date, end_date)):
                flash('This date range overlaps an already locked period.', 'danger')
                return redirect(url_for('accounting_periods'))
            insert("""
                INSERT INTO accounting_periods(period_name,start_date,end_date,status,locked_by,locked_at,notes)
                VALUES(?,?,?,'LOCKED',?,GETDATE(),?)
            """, (period_name, start_date, end_date, session['username'], notes or None))
            log_action('accounting_period_lock', f'{period_name}: {start_date} to {end_date}')
            flash('Accounting period locked. Backdated postings inside this period are now blocked.', 'success')
    periods = rows("SELECT * FROM accounting_periods ORDER BY start_date DESC, id DESC")
    return render_template('accounting_periods.html', periods=periods)


@app.route('/accounts/periods/<int:id>/unlock', methods=['POST'])
@login_required
@admin_required
def accounting_period_unlock(id):
    p = row("SELECT * FROM accounting_periods WHERE id=?", (id,))
    if p:
        execute("UPDATE accounting_periods SET status='OPEN', notes=LEFT(ISNULL(notes + ' | ', '') + ?, 500) WHERE id=?",
                (f'Unlocked by {session.get("username")}', id))
        log_action('accounting_period_unlock', f'{p["period_name"]}: {p["start_date"]} to {p["end_date"]}')
        flash('Accounting period unlocked.', 'warning')
    return redirect(url_for('accounting_periods'))


# ── Year-end close & ledger health (added 2026-10-30) ─────────────────────────
#
# Year-end close moves each year's income and expense balances into
# Retained Earnings (3003) with one journal entry, reference YECLOSE-<year>.
# The Income Statement ignores YECLOSE / REV-YECLOSE entries so a closed year
# still shows its real figures. To undo a close, reverse the entry from
# Journal Entries; the year can then be closed again.

RETAINED_EARNINGS_CODE = '3003'
YEAR_CLOSE_PREFIX = 'YECLOSE-'
_NOT_CLOSING_SQL = ("ISNULL(je.reference,'') NOT LIKE 'YECLOSE-%' "
                    "AND ISNULL(je.reference,'') NOT LIKE 'REV-YECLOSE-%'")


def _dec(v):
    return Decimal(str(v or 0)).quantize(Decimal('0.01'))


def _active_year_close(year):
    return row("""
        SELECT TOP 1 id, entry_date, created_by, created_at FROM journal_entries
        WHERE reference=? AND reversed_by_entry_id IS NULL AND reversal_of_entry_id IS NULL
        ORDER BY id DESC
    """, (f'{YEAR_CLOSE_PREFIX}{year}',))


def _year_pl_lines(year):
    """Net balance per income/expense account for the year, excluding
    closing entries and their reversals. net_debit > 0 = debit balance."""
    data = rows(f"""
        SELECT a.id, a.code, a.name, a.type,
               SUM(jl.debit) - SUM(jl.credit) AS net_debit
        FROM journal_lines jl
        JOIN journal_entries je ON je.id = jl.entry_id
        JOIN gl_accounts a ON a.id = jl.account_id
        WHERE a.type IN ('INCOME','EXPENSE')
          AND je.entry_date BETWEEN ? AND ?
          AND {_NOT_CLOSING_SQL}
        GROUP BY a.id, a.code, a.name, a.type
        HAVING SUM(jl.debit) <> SUM(jl.credit)
        ORDER BY a.code
    """, (f'{year}-01-01', f'{year}-12-31'))
    for r in data:
        r['net_debit'] = _dec(r['net_debit'])
        # natural-sign amount for display: income as credit, expense as debit
        r['amount'] = -r['net_debit'] if r['type'] == 'INCOME' else r['net_debit']
    return data


def _year_summaries():
    data = rows(f"""
        SELECT YEAR(je.entry_date) AS yr,
               SUM(CASE WHEN a.type='INCOME'  THEN jl.credit - jl.debit ELSE 0 END) AS income,
               SUM(CASE WHEN a.type='EXPENSE' THEN jl.debit - jl.credit ELSE 0 END) AS expenses
        FROM journal_lines jl
        JOIN journal_entries je ON je.id = jl.entry_id
        JOIN gl_accounts a ON a.id = jl.account_id
        WHERE a.type IN ('INCOME','EXPENSE') AND {_NOT_CLOSING_SQL}
        GROUP BY YEAR(je.entry_date)
        ORDER BY yr DESC
    """)
    today = date.today()
    for r in data:
        r['yr'] = int(r['yr'])
        r['income'] = _dec(r['income'])
        r['expenses'] = _dec(r['expenses'])
        r['net'] = r['income'] - r['expenses']
        r['close_entry'] = _active_year_close(r['yr'])
        r['year_ended'] = today > date(r['yr'], 12, 31)
    return data


@app.route('/accounts/year-end-close', methods=['GET', 'POST'])
@login_required
@accountant_required
def year_end_close():
    if request.method == 'POST':
        try:
            year = int(request.form.get('year', ''))
        except ValueError:
            flash('Choose a valid year.', 'danger')
            return redirect(url_for('year_end_close'))
        back = redirect(url_for('year_end_close', year=year))

        if date.today() <= date(year, 12, 31):
            flash(f'{year} has not ended yet. It can be closed from 1 January {year + 1}.', 'warning')
            return back
        if _active_year_close(year):
            flash(f'{year} is already closed. Reverse its closing entry first if you need to re-close it.', 'warning')
            return back
        open_years = [s['yr'] for s in _year_summaries()
                      if s['yr'] < year and not s['close_entry'] and s['net'] != 0]
        if open_years:
            flash(f'Close earlier years first: {", ".join(str(y) for y in sorted(open_years))}.', 'danger')
            return back

        lines = _year_pl_lines(year)
        if not lines:
            flash(f'{year} has no income or expense balances to close.', 'info')
            return back

        close_date = f'{year}-12-31'
        try:
            assert_period_open(close_date)
        except PeriodLockedError as e:
            flash(f'Cannot post the closing entry: {e}. Unlock December {year} under Period Locks, close the year, then lock it again.', 'danger')
            return back

        re_acct = row("SELECT id FROM gl_accounts WHERE code=? AND is_active=1", (RETAINED_EARNINGS_CODE,))
        if not re_acct:
            flash(f'Retained Earnings account {RETAINED_EARNINGS_CODE} is missing or inactive.', 'danger')
            return back

        total_net_debit = sum((l['net_debit'] for l in lines), Decimal('0.00'))
        net_profit = -total_net_debit
        payload = {'year': year, 'net_profit': str(net_profit),
                   'accounts': [[l['code'], str(l['net_debit'])] for l in lines]}
        if not request_or_consume_approval('YEAR_END_CLOSE', 'year', year,
                                           f'Close {year}: net {"profit" if net_profit >= 0 else "loss"} '
                                           f'{abs(net_profit):,.2f} to retained earnings', payload):
            return back

        ref = f'{YEAR_CLOSE_PREFIX}{year}'
        desc = f'Year-end close {year}: income and expenses to Retained Earnings'
        with db_transaction() as c:
            eid = _insert_c(c, """
                INSERT INTO journal_entries(entry_date,reference,description,created_by)
                VALUES(?,?,?,?)
            """, (close_date, ref, desc, session['username']))
            for l in lines:
                nd = l['net_debit']
                debit, credit = (Decimal('0.00'), nd) if nd > 0 else (-nd, Decimal('0.00'))
                _insert_c(c, """
                    INSERT INTO journal_lines(entry_id,account_id,debit,credit,memo)
                    VALUES(?,?,?,?,?)
                """, (eid, l['id'], debit, credit, f'Close {l["code"]} for {year}'))
            if total_net_debit != 0:
                debit, credit = ((total_net_debit, Decimal('0.00')) if total_net_debit > 0
                                 else (Decimal('0.00'), -total_net_debit))
                _insert_c(c, """
                    INSERT INTO journal_lines(entry_id,account_id,debit,credit,memo)
                    VALUES(?,?,?,?,?)
                """, (eid, re_acct['id'], debit, credit,
                      f'{year} net {"profit" if net_profit >= 0 else "loss"}'))
        log_action('year_end_close', f'{year}: entry #{eid}, net {net_profit}')
        flash(f'{year} closed. Net {"profit" if net_profit >= 0 else "loss"} of {abs(net_profit):,.2f} '
              f'moved to Retained Earnings (journal #{eid}).', 'success')
        return back

    summaries = _year_summaries()
    sel = request.args.get('year', type=int)
    if sel is None and summaries:
        pending = [s['yr'] for s in summaries if s['year_ended'] and not s['close_entry']]
        sel = min(pending) if pending else summaries[0]['yr']
    selected = next((s for s in summaries if s['yr'] == sel), None)
    lines = _year_pl_lines(sel) if selected else []
    return render_template('year_end_close.html', summaries=summaries, selected=selected,
                           lines=lines, re_code=RETAINED_EARNINGS_CODE)


@app.route('/accounts/ledger-health')
@login_required
@accountant_required
def ledger_health():
    checks = []

    def add(name, value, detail, ok_when_zero=True, link=None):
        value = _dec(value) if not isinstance(value, int) else value
        checks.append({'name': name, 'value': value, 'detail': detail,
                       'ok': (value == 0) if ok_when_zero else True, 'link': link})

    tb_diff = scalar("SELECT ISNULL(SUM(debit),0) - ISNULL(SUM(credit),0) FROM journal_lines")
    add('Trial balance difference (all debits − all credits)', tb_diff,
        'Must be zero. Anything else means a one-sided posting reached the ledger.')

    unbalanced = rows("""
        SELECT TOP 50 je.id, je.entry_date, je.reference, je.description,
               SUM(jl.debit) AS total_debit, SUM(jl.credit) AS total_credit
        FROM journal_entries je
        JOIN journal_lines jl ON jl.entry_id = je.id
        GROUP BY je.id, je.entry_date, je.reference, je.description
        HAVING SUM(jl.debit) <> SUM(jl.credit)
        ORDER BY je.entry_date DESC, je.id DESC
    """)
    add('Journal entries that do not balance', len(unbalanced),
        'Each entry must have equal debits and credits. Correct with a reversal and a new entry.')

    empty = rows("""
        SELECT TOP 50 je.id, je.entry_date, je.reference, je.description
        FROM journal_entries je
        WHERE NOT EXISTS (SELECT 1 FROM journal_lines jl WHERE jl.entry_id = je.id)
        ORDER BY je.entry_date DESC, je.id DESC
    """)
    add('Journal entries with no lines', len(empty),
        'Header saved without any debit/credit lines.')

    inactive = scalar("""
        SELECT COUNT(*) FROM journal_lines jl
        JOIN gl_accounts a ON a.id = jl.account_id
        WHERE a.is_active = 0
    """) or 0
    add('Postings on inactive accounts', int(inactive),
        'Lines sitting on accounts that have been switched off; they still count in the totals.')

    for code, label in (('2901', 'Suspense - Unallocated Receipts'),
                        ('2902', 'Loan Overpayments / Refunds Due')):
        bal = scalar("""
            SELECT ISNULL(SUM(jl.credit - jl.debit), 0) FROM journal_lines jl
            JOIN gl_accounts a ON a.id = jl.account_id WHERE a.code = ?
        """, (code,))
        add(f'{code} {label} balance', bal,
            'Clear to the right member/loan before locking the month.' if code == '2901'
            else 'Money owed back to clients. Refund or apply it.',
            ok_when_zero=(code == '2901'))

    unclosed = [s['yr'] for s in _year_summaries()
                if s['year_ended'] and not s['close_entry'] and s['net'] != 0]
    add('Ended years not yet closed to Retained Earnings', len(unclosed),
        ('Years: ' + ', '.join(str(y) for y in sorted(unclosed))) if unclosed
        else 'All ended years are closed.', link=url_for('year_end_close'))

    if journal_line_tags_supported():
        untagged = scalar("""
            SELECT COUNT(*) FROM journal_lines jl
            JOIN gl_accounts a ON a.id = jl.account_id
            WHERE a.code IN ('1101','1102','1103','1105','2001','2002')
              AND jl.loan_id IS NULL AND jl.savings_account_id IS NULL AND jl.member_id IS NULL
        """) or 0
        add('Loan/savings control-account lines without a loan or account tag', int(untagged),
            'Usually manual journals or offsets. These cannot be traced to a single loan or '
            'savings account. Informational.', ok_when_zero=False)

    return render_template('ledger_health.html', checks=checks,
                           unbalanced=unbalanced, empty=empty,
                           all_ok=all(c['ok'] for c in checks))
