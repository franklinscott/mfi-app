from app import (app, row, rows, scalar, insert, db_transaction,
                 _insert_c, _execute_c, log_action, login_required,
                 manager_required, cash_ops_required, _auto_post,
                 scoped, my_officer_id)
from flask import render_template, request, redirect, url_for, session, flash


PER_PAGE = 50


@app.route('/savings')
@login_required
def savings():
    q = request.args.get('q', '')
    page = max(1, request.args.get('page', 1, type=int))
    oid = my_officer_id()
    # Officers see their groups' accounts plus unassigned individual clients.
    scope_sql = ("AND (m.group_id IS NULL OR m.group_id IN "
                 "(SELECT id FROM groups WHERE program_officer_id=?))") if oid else ""
    scope_p = (oid,) if oid else ()
    total = scalar(f"""
        SELECT COUNT(*)
        FROM savings_accounts sa
        JOIN members m ON m.id=sa.member_id
        WHERE (m.name LIKE ? OR m.national_id LIKE ?) {scope_sql}
    """, (f'%{q}%', f'%{q}%') + scope_p) or 0
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = min(page, pages)
    offset = (page - 1) * PER_PAGE
    data = rows(f"""
        SELECT sa.*, m.name AS member_name, m.passbook_no,
               ISNULL(g.name, 'Individual') AS group_name, p.name AS program_name
        FROM savings_accounts sa
        JOIN members m ON m.id=sa.member_id
        LEFT JOIN groups g ON g.id=m.group_id
        JOIN programs p ON p.id=sa.program_id
        WHERE (m.name LIKE ? OR m.national_id LIKE ?) {scope_sql}
        ORDER BY m.name
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
    """, (f'%{q}%', f'%{q}%') + scope_p + (offset, PER_PAGE))
    return render_template('savings.html', accounts=data, q=q,
                           page=page, pages=pages, total=total)


@app.route('/savings/new', methods=['GET', 'POST'])
@login_required
@manager_required
def savings_new():
    member_id = request.args.get('member_id')
    members_list = rows("""
        SELECT m.id, m.name, m.passbook_no, ISNULL(g.name, 'Individual') AS group_name
        FROM members m
        LEFT JOIN groups g ON g.id=m.group_id
        WHERE m.status=1
        ORDER BY ISNULL(g.name, 'Individual'), m.passbook_no
    """)
    savings_progs = rows("""
        SELECT * FROM programs
        WHERE type IN ('SAVINGS','SECURITY') AND is_active=1
        ORDER BY name
    """)
    if request.method == 'POST':
        sid = insert("INSERT INTO savings_accounts(member_id,program_id,opened_date) VALUES(?,?,?)",
                     (request.form['member_id'], request.form['program_id'], request.form['opened_date']))
        log_action('open_savings', f'Member {request.form["member_id"]}')
        flash('Savings account opened.', 'success')
        return redirect(url_for('savings_detail', id=sid))
    return render_template('savings_form.html', members=members_list,
                           programs=savings_progs, member_id=member_id)


@app.route('/savings/<int:id>')
@login_required
@scoped('savings')
def savings_detail(id):
    acct = row("""
        SELECT sa.*, m.name AS member_name, m.passbook_no,
               ISNULL(g.name, 'Individual') AS group_name, p.name AS program_name
        FROM savings_accounts sa
        JOIN members m ON m.id=sa.member_id
        LEFT JOIN groups g ON g.id=m.group_id
        JOIN programs p ON p.id=sa.program_id
        WHERE sa.id=?
    """, (id,))
    if not acct:
        return redirect(url_for('savings'))
    txns = rows("""
        SELECT * FROM savings_transactions
        WHERE account_id=?
        ORDER BY trans_date DESC, id DESC
    """, (id,))
    return render_template('savings_detail.html', acct=acct, txns=txns)


@app.route('/savings/<int:id>/transact', methods=['POST'])
@login_required
@cash_ops_required
@scoped('savings')
def savings_transact(id):
    if not row("SELECT id FROM working_days WHERE status=1"):
        flash('No working day is open. Ask the branch manager to open the working day first.', 'danger')
        return redirect(url_for('savings_detail', id=id))

    acct = row("SELECT * FROM savings_accounts WHERE id=? AND status=1", (id,))
    if not acct:
        return redirect(url_for('savings'))

    amount = float(request.form['amount'])
    ttype = request.form['type']
    tdate = request.form['trans_date']
    desc = request.form.get('description', '')

    if amount <= 0:
        flash('Amount must be greater than zero.', 'danger')
        return redirect(url_for('savings_detail', id=id))
    if ttype not in ('deposit', 'withdraw'):
        flash('Select either deposit or withdrawal.', 'danger')
        return redirect(url_for('savings_detail', id=id))
    if ttype == 'withdraw' and float(acct['balance']) < amount:
        flash('Insufficient balance.', 'danger')
        return redirect(url_for('savings_detail', id=id))

    debit = amount if ttype == 'withdraw' else 0
    credit = amount if ttype == 'deposit' else 0
    prog = row("SELECT type FROM programs WHERE id=?", (acct['program_id'],))
    gl_savings = '2002' if (prog and prog['type'] == 'SECURITY') else '2001'

    try:
        with db_transaction() as c:
            txn_id = _insert_c(c, """
                INSERT INTO savings_transactions(account_id,trans_date,debit,credit,description,created_by)
                VALUES(?,?,?,?,?,?)
            """, (id, tdate, debit, credit, desc, session['username']))
            # Relative update with the funds check inside the same statement:
            # a stale balance read can no longer overwrite a concurrent posting.
            if ttype == 'withdraw':
                changed = _execute_c(c, """
                    UPDATE savings_accounts SET balance=balance-?
                    WHERE id=? AND status=1 AND balance>=?
                """, (amount, id, amount))
                if not changed:
                    raise ValueError('Insufficient balance at the time of posting.')
            else:
                _execute_c(c, "UPDATE savings_accounts SET balance=balance+? WHERE id=?", (amount, id))
            if ttype == 'deposit':
                _auto_post('1001', gl_savings, amount, tdate, f'SAV{id}-T{txn_id}',
                           f'Savings deposit - Account #{id}', conn=c, strict=True)
            else:
                _auto_post(gl_savings, '1001', amount, tdate, f'SAV{id}-T{txn_id}',
                           f'Savings withdrawal - Account #{id}', conn=c, strict=True)
    except Exception as e:
        flash(f'Transaction failed. Nothing was saved because GL posting failed: {e}', 'danger')
        return redirect(url_for('savings_detail', id=id))

    log_action(f'savings_{ttype}', f'Account {id}, Amount {amount}')
    flash(f'{"Deposit" if ttype=="deposit" else "Withdrawal"} of {amount:,.2f} recorded.', 'success')
    return redirect(url_for('savings_detail', id=id))
