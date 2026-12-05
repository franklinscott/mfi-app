from app import (app, row, rows, scalar, execute, insert, db_transaction,
                 _insert_c, log_action, login_required, manager_required, _auto_post)
from flask import render_template, request, redirect, url_for, session, flash
from datetime import date, datetime
import os
from werkzeug.utils import secure_filename


ALLOWED_DOCUMENT_EXTENSIONS = {
    'pdf', 'jpg', 'jpeg', 'png', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'txt',
}


def is_allowed_document(filename):
    """True only for document types the app is willing to store and serve."""
    name = (filename or '').strip().lower()
    if '.' not in name:
        return False
    return name.rsplit('.', 1)[1] in ALLOWED_DOCUMENT_EXTENSIONS


def _member_score(member_id):
    loans = rows("SELECT * FROM loan_accounts WHERE member_id=? ORDER BY disbursed_date", (member_id,))
    schedules = rows("""
        SELECT s.*, la.status AS loan_status
        FROM loan_schedule s JOIN loan_accounts la ON la.id=s.loan_id
        WHERE la.member_id=?
    """, (member_id,))
    writeoffs = sum(1 for l in loans if int(l.get('status') or 0) == 3)
    closed = sum(1 for l in loans if int(l.get('status') or 0) == 2)
    active_overdue = sum(float(l.get('overdue_amount') or 0) for l in loans if int(l.get('status') or 0) == 1)
    paid = [s for s in schedules if int(s.get('status') or 0) == 1]
    on_time = 0
    late = 0
    for s in paid:
        pd = s.get('paid_date')
        dd = s.get('due_date')
        if pd and dd and pd <= dd:
            on_time += 1
        elif pd:
            late += 1
    missed = sum(1 for s in schedules if int(s.get('status') or 0) != 1 and s.get('due_date') and s['due_date'] < date.today())
    total_paid = max(1, len(paid))
    on_time_pct = round(on_time / total_paid * 100, 1)
    score = 100
    score -= min(35, missed * 4)
    score -= min(25, late * 2)
    score -= 40 if writeoffs else 0
    score += min(15, closed * 5)
    score -= 15 if active_overdue > 0 else 0
    score = max(0, min(100, score))
    grade = 'A' if score >= 85 else 'B' if score >= 70 else 'C' if score >= 55 else 'D'
    return dict(score=score, grade=grade, loans=len(loans), closed=closed,
                writeoffs=writeoffs, missed=missed, late=late,
                on_time=on_time, on_time_pct=on_time_pct,
                active_overdue=active_overdue)


@app.route('/controls')
@login_required
@manager_required
def controls_home():
    pending_cheques = scalar("SELECT COUNT(*) FROM cheque_register WHERE status IN ('PREPARED','APPROVED')") or 0
    pending_messages = scalar("SELECT COUNT(*) FROM message_queue WHERE status='PENDING'") or 0
    members_without_consent = scalar("SELECT COUNT(*) FROM members WHERE status=1 AND consent_date IS NULL") or 0
    pending_approvals = scalar("SELECT COUNT(*) FROM approval_requests WHERE status='PENDING'") or 0
    pending_cashups = scalar("""
        SELECT COUNT(*)
        FROM working_days wd
        WHERE wd.status=1
          AND NOT EXISTS (
              SELECT 1 FROM cash_consolidations cc
              WHERE cc.trans_date=wd.date
          )
    """) or 0
    return render_template('controls_home.html',
                           pending_cheques=pending_cheques,
                           pending_messages=pending_messages,
                           members_without_consent=members_without_consent,
                           pending_approvals=pending_approvals,
                           pending_cashups=pending_cashups)


@app.route('/controls/approvals')
@login_required
@manager_required
def approval_requests():
    status = request.args.get('status', 'PENDING')
    data = rows("""
        SELECT * FROM approval_requests
        WHERE (?='' OR status=?)
        ORDER BY CASE WHEN status='PENDING' THEN 0 ELSE 1 END, requested_at DESC, id DESC
    """, (status, status))
    counts = {
        'PENDING': scalar("SELECT COUNT(*) FROM approval_requests WHERE status='PENDING'") or 0,
        'APPROVED': scalar("SELECT COUNT(*) FROM approval_requests WHERE status='APPROVED' AND used_at IS NULL") or 0,
        'USED': scalar("SELECT COUNT(*) FROM approval_requests WHERE status='APPROVED' AND used_at IS NOT NULL") or 0,
        'REJECTED': scalar("SELECT COUNT(*) FROM approval_requests WHERE status='REJECTED'") or 0,
    }
    return render_template('approval_requests.html', data=data, status=status, counts=counts)


@app.route('/controls/approvals/<int:id>/review', methods=['POST'])
@login_required
@manager_required
def approval_review(id):
    req = row("SELECT * FROM approval_requests WHERE id=?", (id,))
    if not req:
        flash('Approval request not found.', 'danger')
        return redirect(url_for('approval_requests'))
    if req['status'] != 'PENDING':
        flash('This request has already been reviewed.', 'warning')
        return redirect(url_for('approval_requests'))
    if req['requested_by'] == session.get('username'):
        flash('Maker-checker blocked: you cannot approve your own request.', 'danger')
        return redirect(url_for('approval_requests'))
    if req['action_type'] in ('USER_ROLE_CHANGE', 'USER_CREATE_SENSITIVE') and session.get('role') != 'admin':
        flash('Only another administrator can approve sensitive user access changes.', 'danger')
        return redirect(url_for('approval_requests'))
    action = request.form.get('action')
    note = request.form.get('review_note', '').strip()
    if action == 'approve':
        execute("""
            UPDATE approval_requests
            SET status='APPROVED', reviewed_by=?, reviewed_at=GETDATE(), review_note=?
            WHERE id=?
        """, (session['username'], note, id))
        log_action('approval_approved', f'{req["action_type"]} #{id}')
        flash('Request approved. The maker may now complete the action.', 'success')
    elif action == 'reject':
        execute("""
            UPDATE approval_requests
            SET status='REJECTED', reviewed_by=?, reviewed_at=GETDATE(), review_note=?
            WHERE id=?
        """, (session['username'], note, id))
        log_action('approval_rejected', f'{req["action_type"]} #{id}')
        flash('Request rejected.', 'warning')
    else:
        flash('Invalid review action.', 'danger')
    return redirect(url_for('approval_requests'))


@app.route('/controls/cheques', methods=['GET', 'POST'])
@login_required
@manager_required
def cheque_register():
    if request.method == 'POST':
        loan_id = request.form.get('loan_id', type=int)
        status = request.form.get('status', 'PREPARED')
        remarks = request.form.get('remarks', '').strip()
        chq = row("SELECT * FROM cheque_register WHERE loan_id=?", (loan_id,)) if loan_id else None
        loan = row("SELECT * FROM loan_accounts WHERE id=?", (loan_id,)) if loan_id else None
        if not loan:
            flash('Loan not found.', 'danger')
            return redirect(url_for('cheque_register'))
        if chq:
            execute("""
                UPDATE cheque_register SET status=?, remarks=?,
                  approved_by=CASE WHEN ?='APPROVED' THEN ? ELSE approved_by END,
                  issued_by=CASE WHEN ?='ISSUED' THEN ? ELSE issued_by END,
                  cancelled_by=CASE WHEN ?='CANCELLED' THEN ? ELSE cancelled_by END
                WHERE id=?
            """, (status, remarks, status, session['username'], status, session['username'],
                  status, session['username'], chq['id']))
        else:
            insert("""
                INSERT INTO cheque_register
                  (loan_id, bank_entity_id, cheque_number, cheque_date, amount, status, prepared_by, remarks)
                VALUES(?,?,?,?,?,?,?,?)
            """, (loan_id, loan.get('bank_entity_id'), loan.get('cheque_number') or '',
                  loan.get('disbursed_date'), loan.get('disbursed_amount') or 0,
                  status, session['username'], remarks))
        log_action('cheque_register', f'Loan {loan_id}: {status}')
        flash('Cheque register updated.', 'success')
        return redirect(url_for('cheque_register'))

    data = rows("""
        SELECT la.id AS loan_id, la.disbursed_date, la.disbursed_amount, la.cheque_number,
               la.disbursement_method, m.name AS member_name, m.passbook_no,
               be.name AS bank_name, cr.id AS cheque_id, cr.status AS cheque_status,
               cr.prepared_by, cr.approved_by, cr.issued_by, cr.cancelled_by, cr.remarks
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN business_entities be ON be.id=la.bank_entity_id
        LEFT JOIN cheque_register cr ON cr.loan_id=la.id
        WHERE ISNULL(la.disbursement_method,'CHEQUE')='CHEQUE'
        ORDER BY la.disbursed_date DESC, la.id DESC
    """)
    return render_template('cheque_register.html', data=data)


def _cashup_expected(rdate):
    batches = rows("""
        SELECT cb.*, g.name AS group_name, po.name AS officer_name
        FROM collection_batches cb
        JOIN groups g ON g.id=cb.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE cb.collection_date=?
        ORDER BY po.name, g.name, cb.id
    """, (rdate,))
    expected = round(sum(float(b['total_amount'] or 0) for b in batches), 2)

    # Fallback for legacy direct entries not linked to a collection batch.
    legacy_loan = float(scalar("""
        SELECT ISNULL(SUM(credit),0)
        FROM loan_transactions
        WHERE trans_date=? AND credit>0 AND collection_batch_id IS NULL
    """, (rdate,)) or 0)
    legacy_savings = float(scalar("""
        SELECT ISNULL(SUM(credit),0)
        FROM savings_transactions
        WHERE trans_date=? AND credit>0 AND collection_batch_id IS NULL
    """, (rdate,)) or 0)
    legacy_gf = float(scalar("""
        SELECT ISNULL(SUM(amount),0)
        FROM group_fund_transactions
        WHERE trans_date=? AND collection_batch_id IS NULL
    """, (rdate,)) or 0)
    legacy_total = round(legacy_loan + legacy_savings + legacy_gf, 2)
    return batches, expected, legacy_total


@app.route('/controls/cashup', methods=['GET', 'POST'])
@login_required
@manager_required
def cash_consolidation():
    rdate = request.values.get('date') or date.today().isoformat()
    banks = rows("""
        SELECT be.id, be.name, be.account_number, ga.code AS gl_code, ga.name AS gl_name
        FROM business_entities be
        LEFT JOIN gl_accounts ga ON ga.id=be.gl_account_id
        WHERE be.is_active=1 AND be.entity_type IN ('BANK','RURAL_BANK')
        ORDER BY be.name
    """)
    batches, expected_batches, legacy_total = _cashup_expected(rdate)
    expected_amount = round(expected_batches + legacy_total, 2)

    if request.method == 'POST':
        counted = round(float(request.form.get('counted_amount') or 0), 2)
        deposit = round(float(request.form.get('deposit_amount') or counted), 2)
        bank_id = request.form.get('bank_entity_id', type=int)
        slip_no = request.form.get('deposit_slip_no', '').strip()
        notes = request.form.get('notes', '').strip()

        bank = row("""
            SELECT be.*, ga.code AS gl_code
            FROM business_entities be
            LEFT JOIN gl_accounts ga ON ga.id=be.gl_account_id
            WHERE be.id=? AND be.is_active=1
        """, (bank_id,)) if bank_id else None
        if not bank:
            flash('Select the bank where the money was deposited.', 'danger')
            return redirect(url_for('cash_consolidation', date=rdate))
        if counted <= 0 or deposit <= 0:
            flash('Counted amount and deposit amount must be greater than zero.', 'danger')
            return redirect(url_for('cash_consolidation', date=rdate))
        if deposit > counted:
            flash('Deposit amount cannot be more than the actual counted cash.', 'danger')
            return redirect(url_for('cash_consolidation', date=rdate))

        variance = round(counted - expected_amount, 2)
        seq = int(scalar("""
            SELECT COUNT(*) + 1 FROM cash_consolidations WHERE trans_date=?
        """, (rdate,)) or 1)
        cons_no = f"CASH-{rdate.replace('-', '')}-{seq:04d}"
        bank_gl = bank.get('gl_code') or '1002'
        status = 'VARIANCE' if abs(variance) >= 0.01 else 'POSTED'

        try:
            with db_transaction() as c:
                _insert_c(c, """
                    INSERT INTO cash_consolidations
                      (consolidation_no,trans_date,expected_amount,counted_amount,
                       variance_amount,bank_entity_id,deposit_amount,deposit_slip_no,
                       status,notes,created_by)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """, (cons_no, rdate, expected_amount, counted, variance, bank_id,
                      deposit, slip_no or None, status, notes or None, session['username']))
                _auto_post(bank_gl, '1001', deposit, rdate, cons_no,
                           f'Bank deposit from daily collections - {rdate}',
                           conn=c, strict=True)
        except Exception as e:
            flash(f'Cash consolidation failed. Nothing was saved: {e}', 'danger')
            return redirect(url_for('cash_consolidation', date=rdate))

        log_action('cash_consolidation', f'{cons_no}: expected {expected_amount}, counted {counted}, banked {deposit}, variance {variance}')
        if abs(variance) >= 0.01:
            flash(f'Cash consolidated with variance {variance:,.2f}. Review before day close.', 'warning')
        else:
            flash(f'Cash consolidated and bank deposit posted: {cons_no}.', 'success')
        return redirect(url_for('cash_consolidation', date=rdate))

    deposits = rows("""
        SELECT cc.*, be.name AS bank_name
        FROM cash_consolidations cc
        LEFT JOIN business_entities be ON be.id=cc.bank_entity_id
        WHERE cc.trans_date=?
        ORDER BY cc.created_at DESC, cc.id DESC
    """, (rdate,))
    return render_template('cash_consolidation.html',
                           rdate=rdate, batches=batches,
                           expected_batches=expected_batches,
                           legacy_total=legacy_total,
                           expected_amount=expected_amount,
                           banks=banks, deposits=deposits)


@app.route('/controls/member-score')
@login_required
@manager_required
def member_score():
    q = request.args.get('q', '').strip()
    member = None
    score = None
    if q:
        member = row("""
            SELECT TOP 1 * FROM members
            WHERE name LIKE ? OR CAST(passbook_no AS NVARCHAR)=? OR national_id=?
            ORDER BY status DESC, name
        """, (f'%{q}%', q, q))
        if member:
            score = _member_score(member['id'])
    return render_template('member_score.html', q=q, member=member, score=score)


@app.route('/members/<int:id>/documents', methods=['GET', 'POST'])
@login_required
@manager_required
def member_documents(id):
    m = row("SELECT * FROM members WHERE id=?", (id,))
    if not m:
        return redirect(url_for('members'))
    if request.method == 'POST':
        f = request.files.get('document')
        if not f or not f.filename:
            flash('Select a document to upload.', 'danger')
            return redirect(url_for('member_documents', id=id))
        doc_type = request.form.get('doc_type', 'OTHER')
        original = secure_filename(f.filename)
        if not is_allowed_document(f.filename) or not original:
            flash('That file type is not allowed. Upload a PDF, image, Word, Excel, CSV, or text file.', 'danger')
            return redirect(url_for('member_documents', id=id))
        folder = os.path.join(app.root_path, 'static', 'member_documents', str(id))
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d%H%M%S')
        stored = f'{stamp}_{original}'
        f.save(os.path.join(folder, stored))
        insert("""
            INSERT INTO member_documents(member_id, loan_id, doc_type, file_name, original_name, uploaded_by, notes)
            VALUES(?,?,?,?,?,?,?)
        """, (id, request.form.get('loan_id') or None, doc_type,
              f'member_documents/{id}/{stored}', original,
              session['username'], request.form.get('notes', '')))
        log_action('member_document', f'Member {id}: {doc_type}')
        flash('Document uploaded.', 'success')
        return redirect(url_for('member_documents', id=id))
    docs = rows("SELECT * FROM member_documents WHERE member_id=? ORDER BY uploaded_at DESC", (id,))
    loans = rows("SELECT id, disbursed_date, disbursed_amount FROM loan_accounts WHERE member_id=? ORDER BY id DESC", (id,))
    return render_template('member_documents.html', m=m, docs=docs, loans=loans)


@app.route('/members/<int:id>/consent', methods=['POST'])
@login_required
@manager_required
def member_consent(id):
    consent_date = request.form.get('consent_date') or date.today().isoformat()
    notes = request.form.get('consent_notes', '').strip()
    execute("UPDATE members SET consent_date=?, consent_by=?, consent_notes=? WHERE id=?",
            (consent_date, session['username'], notes, id))
    log_action('member_consent', f'Member {id}')
    flash('Consent record saved.', 'success')
    return redirect(url_for('member_view', id=id))


@app.route('/controls/day-close')
@login_required
@manager_required
def day_close_checklist():
    rdate = request.args.get('date', date.today().isoformat())
    loan_cash = float(scalar("SELECT ISNULL(SUM(credit),0) FROM loan_transactions WHERE trans_date=?", (rdate,)) or 0)
    sav_deposits = float(scalar("SELECT ISNULL(SUM(credit),0) FROM savings_transactions WHERE trans_date=?", (rdate,)) or 0)
    sav_withdrawals = float(scalar("SELECT ISNULL(SUM(debit),0) FROM savings_transactions WHERE trans_date=?", (rdate,)) or 0)
    gf = float(scalar("SELECT ISNULL(SUM(amount),0) FROM group_fund_transactions WHERE trans_date=?", (rdate,)) or 0)
    cheque_disb = float(scalar("""
        SELECT ISNULL(SUM(disbursed_amount),0) FROM loan_accounts
        WHERE disbursed_date=? AND ISNULL(disbursement_method,'CHEQUE')='CHEQUE'
    """, (rdate,)) or 0)
    cash_disb = float(scalar("""
        SELECT ISNULL(SUM(disbursed_amount),0) FROM loan_accounts
        WHERE disbursed_date=? AND disbursement_method='CASH'
    """, (rdate,)) or 0)
    pending_overdue = int(scalar("""
        SELECT COUNT(*) FROM loan_schedule
        WHERE due_date<=? AND status!=1 AND ISNULL(comments,'')=''
    """, (rdate,)) or 0)
    expected_cash = loan_cash + sav_deposits + gf - sav_withdrawals - cash_disb
    cashup = row("""
        SELECT TOP 1 * FROM cash_consolidations
        WHERE trans_date=?
        ORDER BY created_at DESC, id DESC
    """, (rdate,))
    return render_template('day_close_checklist.html', rdate=rdate,
                           loan_cash=loan_cash, sav_deposits=sav_deposits,
                           sav_withdrawals=sav_withdrawals, gf=gf,
                           cheque_disb=cheque_disb, cash_disb=cash_disb,
                           expected_cash=expected_cash,
                           pending_overdue=pending_overdue,
                           cashup=cashup)


@app.route('/controls/messages', methods=['GET', 'POST'])
@login_required
@manager_required
def message_queue():
    if request.method == 'POST':
        member_id = request.form.get('member_id', type=int)
        member = row("SELECT * FROM members WHERE id=?", (member_id,)) if member_id else None
        if not member:
            flash('Member not found.', 'danger')
            return redirect(url_for('message_queue'))
        msg = request.form.get('message', '').strip()
        if not msg:
            flash('Enter a message.', 'danger')
            return redirect(url_for('message_queue'))
        insert("""
            INSERT INTO message_queue(member_id, phone, channel, message_type, message, created_by)
            VALUES(?,?,?,?,?,?)
        """, (member_id, member.get('phone'), request.form.get('channel', 'SMS'),
              request.form.get('message_type', 'NOTICE'), msg, session['username']))
        flash('Message queued. Connect an SMS/WhatsApp provider later to send automatically.', 'success')
        return redirect(url_for('message_queue'))
    q = request.args.get('q', '').strip()
    members = rows("""
        SELECT TOP 20 id, name, passbook_no, phone FROM members
        WHERE ?='' OR name LIKE ? OR CAST(passbook_no AS NVARCHAR)=?
        ORDER BY name
    """, (q, f'%{q}%', q))
    messages = rows("SELECT TOP 100 * FROM message_queue ORDER BY created_at DESC, id DESC")
    return render_template('message_queue.html', q=q, members=members, messages=messages)
