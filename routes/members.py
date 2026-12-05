from app import app, row, rows, scalar, execute, insert, log_action, login_required, admin_required, manager_required, my_officer_id, DAYS, _auto_post, scoped, can_access, deny_access
from flask import render_template, request, redirect, url_for, session, flash, send_from_directory, abort
from datetime import date, datetime
import os
import re


_PHOTO_FILENAME_RE = re.compile(r'^member_(\d+)\.(?:jpg|jpeg|png)$', re.IGNORECASE)
_DOC_RELATIVE_RE = re.compile(r'^member_documents/(\d+)/[^/\\]+$')


def _image_extension(img_bytes):
    """Return the real image extension from file signatures, or None."""
    if img_bytes.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if img_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    return None


def _member_fields(form):
    """Extract extended member fields from a form POST."""
    def _s(k): return form.get(k, '') or ''
    def _i(k): return int(form[k]) if form.get(k, '').strip().isdigit() else None
    return dict(
        father_name=_s('father_name'),
        father_husband_age=_i('father_husband_age'),
        is_husband=1 if form.get('is_husband') else 0,
        mother_name=_s('mother_name'),
        nid_type_1=_s('nid_type_1'),
        nid_type_2=_s('nid_type_2'),
        nid_number_2=_s('nid_number_2'),
        tin_number=_s('tin_number'),
        date_of_birth=form.get('date_of_birth') or None,
        sex=form.get('sex', 'Female'),
        marital_status=_s('marital_status'),
        religion=_s('religion'),
        education=_s('education'),
        profession=_s('profession'),
        phone=_s('phone'),
        address=_s('address'),
        notes=_s('notes'),
        proof_of_age=_s('proof_of_age'),
        residence_type=_s('residence_type'),
        land_lord_name=_s('land_lord_name'),
        location_type=_s('location_type'),
        poverty_level=_s('poverty_level'),
        present_region=_s('present_region'),
        present_police_station=_s('present_police_station'),
        present_post=_s('present_post'),
        present_village=_s('present_village'),
        present_road=_s('present_road'),
        present_house=_s('present_house'),
        present_cell_phone=_s('present_cell_phone'),
        present_nearest_location=_s('present_nearest_location'),
        present_post_code=_s('present_post_code'),
        permanent_region=_s('permanent_region'),
        permanent_police_station=_s('permanent_police_station'),
        permanent_post=_s('permanent_post'),
        permanent_village=_s('permanent_village'),
        permanent_road=_s('permanent_road'),
        permanent_house=_s('permanent_house'),
        permanent_phone=_s('permanent_phone'),
        permanent_nearest_location=_s('permanent_nearest_location'),
        permanent_post_code=_s('permanent_post_code'),
        guarantor_name=_s('guarantor_name'),
        guarantor_relation=_s('guarantor_relation'),
        guarantor_address=_s('guarantor_address'),
        guarantor_phone=_s('guarantor_phone'),
        guarantor_age=_i('guarantor_age'),
        comaker_name=_s('comaker_name'),
        comaker_address=_s('comaker_address'),
        comaker_phone=_s('comaker_phone'),
        comaker_age=_i('comaker_age'),
        dropout_reason=_s('dropout_reason'),
        is_from_other_branch=1 if form.get('is_from_other_branch') else 0,
    )


# ── Program Officers ──────────────────────────────────────────────────────────

@app.route('/officers')
@login_required
@admin_required
def officers():
    data = rows("""
        SELECT
            po.id,
            po.name,
            po.code,
            po.phone,
            po.status,
            po.email,
            po.is_active,
            ISNULL(gc.group_count, 0) AS group_count
        FROM program_officers po
        LEFT JOIN (
            SELECT program_officer_id, COUNT(*) AS group_count
            FROM groups
            WHERE status = 1
            GROUP BY program_officer_id
        ) gc ON gc.program_officer_id = po.id
        ORDER BY po.name
    """)
    return render_template('officers.html', officers=data)


@app.route('/officers/new', methods=['GET', 'POST'])
@login_required
@admin_required
def officer_new():
    if request.method == 'POST':
        insert("INSERT INTO program_officers(name,code,phone) VALUES(?,?,?)",
               (request.form['name'], request.form['code'], request.form.get('phone', '')))
        flash('Program officer added.', 'success')
        return redirect(url_for('officers'))
    return render_template('officer_form.html', o=None)


@app.route('/officers/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def officer_edit(id):
    o = row("SELECT * FROM program_officers WHERE id=?", (id,))
    if not o: return redirect(url_for('officers'))
    if request.method == 'POST':
        execute("UPDATE program_officers SET name=?,code=?,phone=?,status=? WHERE id=?",
                (request.form['name'], request.form['code'],
                 request.form.get('phone', ''), request.form.get('status', 1), id))
        flash('Program officer updated.', 'success')
        return redirect(url_for('officers'))
    return render_template('officer_form.html', o=o)


# ── Groups ────────────────────────────────────────────────────────────────────

PER_PAGE = 50

@app.route('/groups')
@login_required
def groups():
    q    = request.args.get('q', '')
    page = max(1, request.args.get('page', 1, type=int))
    oid  = my_officer_id()
    officer_clause = "AND g.program_officer_id = ?" if oid else ""
    where_params = [f'%{q}%'] + ([oid] if oid else [])
    total = scalar(f"""
        SELECT COUNT(DISTINCT g.id)
        FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.name LIKE ? {officer_clause}
    """, where_params) or 0
    pages  = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page   = min(page, pages)
    offset = (page - 1) * PER_PAGE
    data = rows(f"""
        SELECT
            g.id,
            g.name,
            g.meeting_day,
            g.meeting_time,
            g.meeting_place,
            g.min_members,
            g.program_officer_id,
            g.formation_date,
            g.status,
            po.name AS officer_name,
            ISNULL(mc.member_count, 0) AS member_count
        FROM groups g
        JOIN program_officers po ON po.id = g.program_officer_id
        LEFT JOIN (
            SELECT group_id, COUNT(*) AS member_count
            FROM members
            WHERE status = 1
            GROUP BY group_id
        ) mc ON mc.group_id = g.id
        WHERE g.name LIKE ? {officer_clause}
        ORDER BY g.name
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
    """, where_params + [offset, PER_PAGE])
    for d in data:
        d['meeting_day_name'] = DAYS.get(d['meeting_day'], '')
    return render_template('groups.html', groups=data, q=q, DAYS=DAYS,
                           page=page, pages=pages, total=total)


@app.route('/groups/new', methods=['GET', 'POST'])
@login_required
@manager_required
def group_new():
    officers = rows("SELECT * FROM program_officers WHERE status=1 ORDER BY name")
    if request.method == 'POST':
        if int(request.form['meeting_day']) in (6, 7):
            flash('Meeting day cannot be Saturday or Sunday.', 'danger')
            return render_template('group_form.html', g=None, officers=officers, DAYS=DAYS)
        insert("""
            INSERT INTO groups(name,meeting_day,meeting_time,meeting_place,min_members,program_officer_id,formation_date)
            VALUES(?,?,?,?,?,?,?)
        """, (request.form['name'], request.form['meeting_day'],
              request.form.get('meeting_time', ''), request.form.get('meeting_place', ''),
              int(request.form.get('min_members') or 10),
              request.form['program_officer_id'], request.form['formation_date']))
        flash('Group created.', 'success')
        return redirect(url_for('groups'))
    return render_template('group_form.html', g=None, officers=officers, DAYS=DAYS)


@app.route('/groups/<int:id>', methods=['GET'])
@login_required
@scoped('group')
def group_view(id):
    g = row("""
        SELECT g.*, po.name AS officer_name
        FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.id=?
    """, (id,))
    if not g: return redirect(url_for('groups'))
    g['meeting_day_name'] = DAYS.get(g['meeting_day'], '')
    members = rows("""
        SELECT m.*, ISNULL(la.cnt,0) AS loan_count
        FROM members m
        LEFT JOIN (SELECT member_id, COUNT(*) cnt FROM loan_accounts WHERE status=1 GROUP BY member_id) la
          ON la.member_id=m.id
        WHERE m.group_id=? ORDER BY m.passbook_no
    """, (id,))
    return render_template('group_view.html', g=g, members=members)


@app.route('/groups/<int:id>/qualify')
@login_required
@scoped('group')
def group_qualify(id):
    g = row("""
        SELECT g.*, po.name AS officer_name
        FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.id=?
    """, (id,))
    if not g:
        return redirect(url_for('groups'))
    oid = my_officer_id()
    if oid and int(g['program_officer_id']) != int(oid):
        flash('You can only review groups assigned to you.', 'danger')
        return redirect(url_for('groups'))
    g['meeting_day_name'] = DAYS.get(g['meeting_day'], '')
    min_members = int(g.get('min_members') or 10)
    active_count = int(scalar("SELECT COUNT(*) FROM members WHERE group_id=? AND status=1", (id,)) or 0)
    data = rows("""
        SELECT m.id, m.name, m.passbook_no, m.admission_date, m.phone,
               ISNULL(la_active.active_count,0) AS active_loan_count,
               ISNULL(la_hist.last_cycle,0) AS last_cycle,
               ISNULL(la_hist.last_amount,0) AS last_amount,
               ISNULL(la_over.overdue_amount,0) AS overdue_amount,
               ISNULL(sec.balance,0) AS security_balance
        FROM members m
        LEFT JOIN (
            SELECT member_id, COUNT(*) AS active_count
            FROM loan_accounts WHERE status=1 GROUP BY member_id
        ) la_active ON la_active.member_id=m.id
        LEFT JOIN (
            SELECT member_id, MAX(cycle) AS last_cycle, MAX(disbursed_amount) AS last_amount
            FROM loan_accounts GROUP BY member_id
        ) la_hist ON la_hist.member_id=m.id
        LEFT JOIN (
            SELECT member_id, SUM(overdue_amount) AS overdue_amount
            FROM loan_accounts WHERE status=1 GROUP BY member_id
        ) la_over ON la_over.member_id=m.id
        LEFT JOIN (
            SELECT sa.member_id, SUM(sa.balance) AS balance
            FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
            WHERE sa.status=1 AND p.type='SECURITY'
            GROUP BY sa.member_id
        ) sec ON sec.member_id=m.id
        WHERE m.group_id=? AND m.status=1
        ORDER BY m.passbook_no
    """, (id,))
    today_s = date.today().isoformat()
    for m in data:
        admitted = str(m['admission_date'])[:10] if m['admission_date'] else ''
        days_old = 0
        if admitted:
            days_old = (date.today() - datetime.strptime(admitted, '%Y-%m-%d').date()).days
        m['days_registered'] = days_old
        m['eligible'] = (
            int(m['active_loan_count'] or 0) == 0 and
            float(m['overdue_amount'] or 0) <= 0 and
            days_old >= 14
        )
        reasons = []
        if active_count < min_members:
            reasons.append(f'Group has {active_count}/{min_members}; manager override required')
        if int(m['active_loan_count'] or 0) > 0:
            reasons.append('Has active loan')
        if float(m['overdue_amount'] or 0) > 0:
            reasons.append('Has overdue balance')
        if days_old < 14:
            reasons.append('Registered less than 2 weeks')
        m['reason'] = '; '.join(reasons) if reasons else 'Qualified'
    return render_template('group_qualify.html', g=g, members=data,
                           active_count=active_count, min_members=min_members,
                           today=today_s)


@app.route('/groups/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@manager_required
def group_edit(id):
    g        = row("SELECT * FROM groups WHERE id=?", (id,))
    officers = rows("SELECT * FROM program_officers WHERE status=1 ORDER BY name")
    if not g: return redirect(url_for('groups'))
    if request.method == 'POST':
        if int(request.form['meeting_day']) in (6, 7):
            flash('Meeting day cannot be Saturday or Sunday.', 'danger')
            return render_template('group_form.html', g=g, officers=officers, DAYS=DAYS)
        execute("""
            UPDATE groups
            SET name=?,meeting_day=?,meeting_time=?,meeting_place=?,min_members=?,
                program_officer_id=?,formation_date=?,status=?
            WHERE id=?
        """, (request.form['name'], request.form['meeting_day'],
              request.form.get('meeting_time', ''), request.form.get('meeting_place', ''),
              int(request.form.get('min_members') or 10),
              request.form['program_officer_id'], request.form['formation_date'],
              request.form.get('status', 1), id))
        flash('Group updated.', 'success')
        return redirect(url_for('group_view', id=id))
    return render_template('group_form.html', g=g, officers=officers, DAYS=DAYS)


# ── Members ───────────────────────────────────────────────────────────────────

@app.route('/members')
@login_required
def members():
    q      = request.args.get('q', '')
    status = request.args.get('status', '1')
    page   = max(1, request.args.get('page', 1, type=int))
    oid    = my_officer_id()
    officer_clause = "AND g.program_officer_id = ?" if oid else ""
    where_params = [f'%{q}%', f'%{q}%', f'%{q}%', status, status] + ([oid] if oid else [])
    total = scalar(f"""
        SELECT COUNT(*)
        FROM members m JOIN groups g ON g.id=m.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE m.group_id IS NOT NULL
          AND (m.name LIKE ? OR m.national_id LIKE ? OR CAST(m.passbook_no AS NVARCHAR) LIKE ?)
          AND (? = '' OR m.status = ?)
          {officer_clause}
    """, where_params) or 0
    pages  = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page   = min(page, pages)
    offset = (page - 1) * PER_PAGE
    data = rows(f"""
        SELECT m.*, g.name AS group_name, po.name AS officer_name
        FROM members m
        JOIN groups g ON g.id=m.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE m.group_id IS NOT NULL
          AND (m.name LIKE ? OR m.national_id LIKE ? OR CAST(m.passbook_no AS NVARCHAR) LIKE ?)
          AND (? = '' OR m.status = ?)
          {officer_clause}
        ORDER BY g.name, m.passbook_no
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
    """, where_params + [offset, PER_PAGE])
    return render_template('members.html', members=data, q=q, status=status,
                           page=page, pages=pages, total=total)


@app.route('/members/new', methods=['GET', 'POST'])
@login_required
@scoped('group', arg='group_id')
def member_new():
    oid = my_officer_id()
    groups   = rows(f"SELECT g.*, po.name AS officer_name FROM groups g JOIN program_officers po ON po.id=g.program_officer_id WHERE g.status=1 {'AND g.program_officer_id=?' if oid else ''} ORDER BY g.name",
                    (oid,) if oid else ())
    programs = rows("SELECT id, name, type FROM programs WHERE is_active=1 ORDER BY type, name")
    if request.method == 'POST':
        gid = request.form['group_id']
        pno = scalar("SELECT ISNULL(MAX(passbook_no),0)+1 FROM members WHERE group_id=?", (gid,))
        f = _member_fields(request.form)
        dpid = request.form.get('default_program_id') or None
        mid = insert("""
            INSERT INTO members(
              group_id,passbook_no,name,national_id,admission_date,default_program_id,
              father_name,father_husband_age,is_husband,mother_name,
              nid_type_1,nid_type_2,nid_number_2,tin_number,
              date_of_birth,sex,marital_status,religion,education,profession,
              phone,address,notes,proof_of_age,
              residence_type,land_lord_name,location_type,poverty_level,
              present_region,present_police_station,present_post,present_village,
              present_road,present_house,present_cell_phone,present_nearest_location,present_post_code,
              permanent_region,permanent_police_station,permanent_post,permanent_village,
              permanent_road,permanent_house,permanent_phone,permanent_nearest_location,permanent_post_code,
              guarantor_name,guarantor_relation,guarantor_address,guarantor_phone,guarantor_age,
              comaker_name,comaker_address,comaker_phone,comaker_age,
              dropout_reason,is_from_other_branch
            ) VALUES(
              ?,?,?,?,?,?,
              ?,?,?,?,
              ?,?,?,?,
              ?,?,?,?,?,?,
              ?,?,?,?,
              ?,?,?,?,
              ?,?,?,?,?,?,?,?,?,
              ?,?,?,?,?,?,?,?,?,
              ?,?,?,?,?,
              ?,?,?,?,
              ?,?
            )
        """, (gid, pno, request.form['name'], request.form['national_id'], request.form['admission_date'], dpid,
              f['father_name'], f['father_husband_age'], f['is_husband'], f['mother_name'],
              f['nid_type_1'], f['nid_type_2'], f['nid_number_2'], f['tin_number'],
              f['date_of_birth'], f['sex'], f['marital_status'], f['religion'], f['education'], f['profession'],
              f['phone'], f['address'], f['notes'], f['proof_of_age'],
              f['residence_type'], f['land_lord_name'], f['location_type'], f['poverty_level'],
              f['present_region'], f['present_police_station'], f['present_post'], f['present_village'],
              f['present_road'], f['present_house'], f['present_cell_phone'], f['present_nearest_location'], f['present_post_code'],
              f['permanent_region'], f['permanent_police_station'], f['permanent_post'], f['permanent_village'],
              f['permanent_road'], f['permanent_house'], f['permanent_phone'], f['permanent_nearest_location'], f['permanent_post_code'],
              f['guarantor_name'], f['guarantor_relation'], f['guarantor_address'], f['guarantor_phone'], f['guarantor_age'],
              f['comaker_name'], f['comaker_address'], f['comaker_phone'], f['comaker_age'],
              f['dropout_reason'], f['is_from_other_branch']))
        adate = request.form['admission_date']
        for fee_type, field in [('PASSBOOK', 'passbook_fee'), ('ADMISSION', 'admission_fee')]:
            amt = float(request.form.get(field) or 0)
            if amt > 0:
                insert("INSERT INTO fee_transactions(member_id,fee_type,amount,trans_date,created_by) VALUES(?,?,?,?,?)",
                       (mid, fee_type, amt, adate, session['username']))
                acct = '4103' if fee_type == 'PASSBOOK' else '4104'
                _auto_post('1001', acct, amt, adate, f'MEM{mid}',
                           f'{"Passbook" if fee_type=="PASSBOOK" else "Admission"} fee — {request.form["name"]}')
        log_action('add_member', request.form['name'])
        flash('Member added.', 'success')
        return redirect(url_for('member_view', id=mid))
    return render_template('member_form.html', m=None, groups=groups, programs=programs)


@app.route('/members/<int:id>')
@login_required
@scoped('member')
def member_view(id):
    m = row("""
        SELECT m.*, g.name AS group_name, g.meeting_day,
               po.name AS officer_name
        FROM members m
        JOIN groups g ON g.id=m.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE m.id=?
    """, (id,))
    if not m: return redirect(url_for('members'))
    m['meeting_day_name'] = DAYS.get(m['meeting_day'], '')
    loans = rows("""
        SELECT la.*, p.name AS program_name
        FROM loan_accounts la JOIN programs p ON p.id=la.program_id
        WHERE la.member_id=? ORDER BY la.disbursed_date DESC
    """, (id,))
    savings = rows("""
        SELECT sa.*, p.name AS program_name
        FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
        WHERE sa.member_id=? ORDER BY sa.opened_date DESC
    """, (id,))
    fees = rows("SELECT * FROM fee_transactions WHERE member_id=? ORDER BY trans_date DESC, id DESC", (id,))
    status_history = rows("""
        SELECT h.*, gf.name AS group_from_name, gt.name AS group_to_name
        FROM member_status_history h
        LEFT JOIN groups gf ON gf.id=h.group_from
        LEFT JOIN groups gt ON gt.id=h.group_to
        WHERE h.member_id=?
        ORDER BY h.action_date DESC, h.id DESC
    """, (id,))
    return render_template('member_view.html', m=m, loans=loans, savings=savings,
                           fees=fees, status_history=status_history, DAYS=DAYS)


@app.route('/members/<int:id>/statement')
@login_required
@scoped('member')
def member_statement(id):
    m = row("""
        SELECT m.*, ISNULL(g.name, '') AS group_name
        FROM members m LEFT JOIN groups g ON g.id=m.group_id
        WHERE m.id=?
    """, (id,))
    if not m: return redirect(url_for('members'))

    loans = rows("""
        SELECT la.*, p.name AS program_name
        FROM loan_accounts la JOIN programs p ON p.id=la.program_id
        WHERE la.member_id=? ORDER BY la.disbursed_date, la.id
    """, (id,))
    for loan in loans:
        txns = rows("SELECT * FROM loan_transactions WHERE loan_id=? ORDER BY trans_date, id", (loan['id'],))
        bal = float(loan['disbursed_amount'])
        for t in txns:
            t['debit']  = float(t['debit']  or 0)
            t['credit'] = float(t['credit'] or 0)
            bal -= t['credit']
            t['balance'] = bal
        loan['txns'] = txns

    sav_accts = rows("""
        SELECT sa.*, p.name AS program_name, p.type AS program_type
        FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
        WHERE sa.member_id=? ORDER BY sa.opened_date, sa.id
    """, (id,))
    for sa in sav_accts:
        txns = rows("SELECT * FROM savings_transactions WHERE account_id=? ORDER BY trans_date, id", (sa['id'],))
        bal = 0.0
        for t in txns:
            t['debit']  = float(t['debit']  or 0)
            t['credit'] = float(t['credit'] or 0)
            bal = bal - t['debit'] + t['credit']
            t['balance'] = bal
        sa['txns'] = txns

    fees    = rows("SELECT * FROM fee_transactions WHERE member_id=? ORDER BY trans_date, id", (id,))
    gf_txns = rows("""
        SELECT gft.*, ISNULL(la.cycle,0) AS cycle
        FROM group_fund_transactions gft
        LEFT JOIN loan_accounts la ON la.id=gft.loan_id
        WHERE gft.member_id=? ORDER BY gft.trans_date, gft.id
    """, (id,))

    return render_template('member_statement.html',
                           m=m, loans=loans, sav_accts=sav_accts,
                           fees=fees, gf_txns=gf_txns)


@app.route('/members/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@scoped('member')
@scoped('group', arg='group_id')
def member_edit(id):
    m      = row("SELECT * FROM members WHERE id=?", (id,))
    groups = rows("""
        SELECT g.*, po.name AS officer_name
        FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.status=1 ORDER BY g.name
    """)
    if not m: return redirect(url_for('members'))
    if request.method == 'POST':
        f = _member_fields(request.form)
        dpid = request.form.get('default_program_id') or None
        new_status = int(request.form.get('status', 1) or 1)
        closing_date = request.form.get('closing_date') or None
        if new_status == 0:
            if not f['dropout_reason']:
                flash('Select a dropout reason before closing this member.', 'danger')
                programs = rows("SELECT id, name, type FROM programs WHERE is_active=1 ORDER BY type, name")
                return render_template('member_form.html', m=m, groups=groups, programs=programs)
            if not closing_date:
                closing_date = date.today().isoformat()
        else:
            closing_date = None
            f['dropout_reason'] = ''
        execute("""
            UPDATE members SET
              group_id=?,name=?,national_id=?,admission_date=?,status=?,closing_date=?,
              default_program_id=?,father_name=?,father_husband_age=?,is_husband=?,mother_name=?,
              nid_type_1=?,nid_type_2=?,nid_number_2=?,tin_number=?,
              date_of_birth=?,sex=?,marital_status=?,religion=?,education=?,profession=?,
              phone=?,address=?,notes=?,proof_of_age=?,
              residence_type=?,land_lord_name=?,location_type=?,poverty_level=?,
              present_region=?,present_police_station=?,present_post=?,present_village=?,
              present_road=?,present_house=?,present_cell_phone=?,present_nearest_location=?,present_post_code=?,
              permanent_region=?,permanent_police_station=?,permanent_post=?,permanent_village=?,
              permanent_road=?,permanent_house=?,permanent_phone=?,permanent_nearest_location=?,permanent_post_code=?,
              guarantor_name=?,guarantor_relation=?,guarantor_address=?,guarantor_phone=?,guarantor_age=?,
              comaker_name=?,comaker_address=?,comaker_phone=?,comaker_age=?,
              dropout_reason=?,is_from_other_branch=?
            WHERE id=?
        """, (request.form['group_id'], request.form['name'], request.form['national_id'],
              request.form['admission_date'], new_status,
              closing_date,
              dpid, f['father_name'], f['father_husband_age'], f['is_husband'], f['mother_name'],
              f['nid_type_1'], f['nid_type_2'], f['nid_number_2'], f['tin_number'],
              f['date_of_birth'], f['sex'], f['marital_status'], f['religion'], f['education'], f['profession'],
              f['phone'], f['address'], f['notes'], f['proof_of_age'],
              f['residence_type'], f['land_lord_name'], f['location_type'], f['poverty_level'],
              f['present_region'], f['present_police_station'], f['present_post'], f['present_village'],
              f['present_road'], f['present_house'], f['present_cell_phone'], f['present_nearest_location'], f['present_post_code'],
              f['permanent_region'], f['permanent_police_station'], f['permanent_post'], f['permanent_village'],
              f['permanent_road'], f['permanent_house'], f['permanent_phone'], f['permanent_nearest_location'], f['permanent_post_code'],
              f['guarantor_name'], f['guarantor_relation'], f['guarantor_address'], f['guarantor_phone'], f['guarantor_age'],
              f['comaker_name'], f['comaker_address'], f['comaker_phone'], f['comaker_age'],
              f['dropout_reason'], f['is_from_other_branch'],
              id))
        if int(m['status']) != new_status:
            insert("""
                INSERT INTO member_status_history
                  (member_id, old_status, new_status, action_date, group_from, group_to, reason, created_by)
                VALUES(?,?,?,?,?,?,?,?)
            """, (id, int(m['status']), new_status, closing_date or date.today().isoformat(),
                  m['group_id'], request.form.get('group_id'), f['dropout_reason'], session['username']))
        log_action('edit_member', request.form['name'])
        flash('Member updated.', 'success')
        return redirect(url_for('member_view', id=id))
    programs = rows("SELECT id, name, type FROM programs WHERE is_active=1 ORDER BY type, name")
    return render_template('member_form.html', m=m, groups=groups, programs=programs)


@app.route('/members/<int:id>/reactivate', methods=['GET', 'POST'])
@login_required
@manager_required
def member_reactivate(id):
    m = row("""
        SELECT m.*, ISNULL(g.name, '') AS group_name
        FROM members m LEFT JOIN groups g ON g.id=m.group_id
        WHERE m.id=?
    """, (id,))
    if not m:
        return redirect(url_for('members'))
    if int(m['status']) == 1:
        flash('Member is already active.', 'info')
        return redirect(url_for('member_view', id=id))

    groups = rows("""
        SELECT g.*, po.name AS officer_name
        FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.status=1 ORDER BY g.name
    """)

    if request.method == 'POST':
        new_gid = int(request.form['group_id'])
        rdate = request.form.get('reactivation_date') or date.today().isoformat()
        reason = request.form.get('reason', '').strip() or 'Reactivated'
        new_pno = m['passbook_no']
        if not m['group_id'] or int(m['group_id']) != new_gid:
            new_pno = scalar("SELECT ISNULL(MAX(passbook_no),0)+1 FROM members WHERE group_id=?", (new_gid,))

        execute("""
            UPDATE members
            SET status=1, group_id=?, passbook_no=?, closing_date=NULL,
                dropout_reason='', last_reactivation_date=?
            WHERE id=?
        """, (new_gid, new_pno, rdate, id))
        insert("""
            INSERT INTO member_status_history
              (member_id, old_status, new_status, action_date, group_from, group_to, reason, created_by)
            VALUES(?,?,?,?,?,?,?,?)
        """, (id, int(m['status']), 1, rdate, m['group_id'], new_gid, reason, session['username']))
        log_action('reactivate_member', f'{m["name"]} reactivated into group {new_gid}')
        flash('Member reactivated. All previous loans, savings, and payment history remain attached.', 'success')
        return redirect(url_for('member_view', id=id))

    return render_template('member_reactivate.html', m=m, groups=groups,
                           today=date.today().isoformat())


@app.route('/members/<int:id>/move', methods=['GET', 'POST'])
@login_required
@scoped('member')
@scoped('group', arg='new_group_id')
def member_move(id):
    m = row("""
        SELECT m.*, g.name AS group_name
        FROM members m JOIN groups g ON g.id=m.group_id
        WHERE m.id=?
    """, (id,))
    if not m:
        return redirect(url_for('members'))
    if int(m['status']) != 1:
        flash('Closed members must be reactivated before they can be moved.', 'warning')
        return redirect(url_for('member_view', id=id))
    if request.method == 'POST':
        new_gid = int(request.form['new_group_id'])
        new_pno = scalar("SELECT ISNULL(MAX(passbook_no),0)+1 FROM members WHERE group_id=?", (new_gid,))
        old_group = row("SELECT name FROM groups WHERE id=?", (m['group_id'],))
        new_group = row("SELECT name FROM groups WHERE id=?", (new_gid,))
        execute("UPDATE members SET group_id=?, passbook_no=? WHERE id=?", (new_gid, new_pno, id))
        log_action('move_member',
                   f"{m['name']} moved from {old_group['name']} to {new_group['name']}")
        flash('Member moved successfully.', 'success')
        return redirect(url_for('member_view', id=id))
    oid = my_officer_id()
    groups = rows(f"""
        SELECT g.*, po.name AS officer_name
        FROM groups g JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.status=1 AND g.id!=? {"AND g.program_officer_id=?" if oid else ""}
        ORDER BY g.name
    """, (m['group_id'], oid) if oid else (m['group_id'],))
    return render_template('member_move.html', m=m, groups=groups)


@app.route('/members/<int:id>/photo', methods=['POST'])
@login_required
@scoped('member')
def member_photo(id):
    import base64
    data_url = request.form.get('photo_data', '')
    if not data_url.startswith('data:image/') or ',' not in data_url:
        flash('Invalid photo data.', 'danger')
        return redirect(url_for('member_view', id=id))
    try:
        _header, encoded = data_url.split(',', 1)
        img_bytes = base64.b64decode(encoded)
    except Exception:
        flash('Photo could not be decoded. Please capture or upload again.', 'danger')
        return redirect(url_for('member_view', id=id))
    ext = _image_extension(img_bytes)
    if not ext:
        flash('That file is not a JPEG or PNG image.', 'danger')
        return redirect(url_for('member_view', id=id))
    filename = f'member_{id}.{ext}'
    photo_dir = os.path.join(app.root_path, 'static', 'member_photos')
    os.makedirs(photo_dir, exist_ok=True)
    path = os.path.join(photo_dir, filename)
    with open(path, 'wb') as f:
        f.write(img_bytes)
    execute("UPDATE members SET photo=? WHERE id=?", (filename, id))
    log_action('member_photo', f'Member {id} photo updated')
    flash('Photo saved.', 'success')
    return redirect(url_for('member_view', id=id))


@app.route('/member-photo/<path:filename>')
@login_required
def member_photo_file(filename):
    """Serve a member photo only to users who may see that member."""
    m = _PHOTO_FILENAME_RE.match(filename)
    if not m:
        abort(404)
    if not can_access('member', m.group(1)):
        return deny_access('member', m.group(1))
    resp = send_from_directory(
        os.path.join(app.root_path, 'static', 'member_photos'), filename)
    resp.headers['Cache-Control'] = 'private, max-age=300'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@app.route('/member-file/<path:filename>')
@login_required
def member_file(filename):
    """Serve a member document only to users who may see that member."""
    filename = filename.replace('\\', '/')
    m = _DOC_RELATIVE_RE.match(filename)
    if not m or '..' in filename.split('/'):
        abort(404)
    if not can_access('member', m.group(1)):
        return deny_access('member', m.group(1))
    resp = send_from_directory(os.path.join(app.root_path, 'static'), filename,
                               as_attachment=True)
    resp.headers['Cache-Control'] = 'private, no-store'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


# ── Programs ──────────────────────────────────────────────────────────────────

@app.route('/programs')
@login_required
def programs():
    data = rows("SELECT * FROM programs ORDER BY type, name")
    return render_template('programs.html', programs=data)


@app.route('/programs/new', methods=['GET', 'POST'])
@login_required
@admin_required
def program_new():
    if request.method == 'POST':
        insert("""INSERT INTO programs(name,short_name,type,interest_rate,duration_weeks,
                    insurance_rate,service_charge_pct,max_loan_amount) VALUES(?,?,?,?,?,?,?,?)""",
               (request.form['name'], request.form.get('short_name') or request.form['name'][:10],
                request.form['type'], request.form.get('interest_rate', 0),
                request.form.get('duration_weeks', 24),
                request.form.get('insurance_rate', 1),
                request.form.get('service_charge_pct', 0),
                request.form.get('max_loan_amount') or None))
        flash('Program added.', 'success')
        return redirect(url_for('programs'))
    return render_template('program_form.html', p=None)


@app.route('/programs/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def program_edit(id):
    p = row("SELECT * FROM programs WHERE id=?", (id,))
    if not p: return redirect(url_for('programs'))
    if request.method == 'POST':
        execute("""UPDATE programs SET name=?,short_name=?,type=?,interest_rate=?,
                     duration_weeks=?,insurance_rate=?,service_charge_pct=?,
                     max_loan_amount=?,is_active=? WHERE id=?""",
                (request.form['name'],
                 request.form.get('short_name') or request.form['name'][:10],
                 request.form['type'],
                 request.form.get('interest_rate', 0),
                 request.form.get('duration_weeks', 24),
                 request.form.get('insurance_rate', 1),
                 request.form.get('service_charge_pct', 0),
                 request.form.get('max_loan_amount') or None,
                 1 if 'is_active' in request.form else 0, id))
        flash('Program updated.', 'success')
        return redirect(url_for('programs'))
    return render_template('program_form.html', p=p)
