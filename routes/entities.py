from app import app, row, rows, scalar, execute, insert, log_action, login_required, admin_required, manager_required
from flask import render_template, request, redirect, url_for, session, flash

ENTITY_TYPES = [
    ('BANK',         'Bank'),
    ('RURAL_BANK',   'Rural / Community Bank'),
    ('MOBILE_MONEY', 'Mobile Money Provider'),
    ('INSURANCE',    'Insurance Company'),
    ('REGULATOR',    'Regulator / Government Body'),
    ('AUDITOR',      'Audit Firm'),
    ('ASSOCIATION',  'Microfinance Association'),
    ('SUPPLIER',     'Supplier / Vendor'),
    ('OTHER',        'Other'),
]

ENTITY_ICONS = {
    'BANK':         'bi-bank',
    'RURAL_BANK':   'bi-building',
    'MOBILE_MONEY': 'bi-phone',
    'INSURANCE':    'bi-shield-check',
    'REGULATOR':    'bi-shield-lock',
    'AUDITOR':      'bi-search',
    'ASSOCIATION':  'bi-people',
    'SUPPLIER':     'bi-box-seam',
    'OTHER':        'bi-grid',
}


@app.route('/entities')
@login_required
@manager_required
def entities():
    type_filter = request.args.get('type', '')
    q           = request.args.get('q', '').strip()

    where_parts = []
    params = []
    if type_filter:
        where_parts.append("entity_type=?")
        params.append(type_filter)
    if q:
        where_parts.append("(name LIKE ? OR contact_person LIKE ? OR account_number LIKE ?)")
        params += [f'%{q}%', f'%{q}%', f'%{q}%']

    where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

    data = rows(f"""
        SELECT be.*, ga.code AS gl_code, ga.name AS gl_name
        FROM business_entities be
        LEFT JOIN gl_accounts ga ON ga.id=be.gl_account_id
        {where_sql}
        ORDER BY be.entity_type, be.name
    """, params)

    counts = {t[0]: 0 for t in ENTITY_TYPES}
    for d in rows("SELECT entity_type, COUNT(*) AS n FROM business_entities GROUP BY entity_type"):
        counts[d['entity_type']] = d['n']

    return render_template('entities.html', data=data, entity_types=ENTITY_TYPES,
                           entity_icons=ENTITY_ICONS, counts=counts,
                           type_filter=type_filter, q=q)


@app.route('/entities/new', methods=['GET', 'POST'])
@login_required
@manager_required
def entity_new():
    gl_accs = rows("SELECT id, code, name FROM gl_accounts WHERE is_active=1 ORDER BY code")
    if request.method == 'POST':
        eid = insert("""
            INSERT INTO business_entities
              (name, entity_type, account_number, account_name, branch, swift_code,
               contact_person, phone, email, address, notes, gl_account_id, created_by)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            request.form['name'].strip(),
            request.form['entity_type'],
            request.form.get('account_number', '').strip() or None,
            request.form.get('account_name',   '').strip() or None,
            request.form.get('branch',         '').strip() or None,
            request.form.get('swift_code',     '').strip() or None,
            request.form.get('contact_person', '').strip() or None,
            request.form.get('phone',          '').strip() or None,
            request.form.get('email',          '').strip() or None,
            request.form.get('address',        '').strip() or None,
            request.form.get('notes',          '').strip() or None,
            int(request.form['gl_account_id']) if request.form.get('gl_account_id') else None,
            session['username'],
        ))
        log_action('add_entity', request.form['name'])
        flash(f'{request.form["name"]} added.', 'success')
        return redirect(url_for('entity_view', id=eid))
    return render_template('entity_form.html', e=None, entity_types=ENTITY_TYPES, gl_accs=gl_accs)


@app.route('/entities/<int:id>')
@login_required
@manager_required
def entity_view(id):
    e = row("""
        SELECT be.*, ga.code AS gl_code, ga.name AS gl_name
        FROM business_entities be
        LEFT JOIN gl_accounts ga ON ga.id=be.gl_account_id
        WHERE be.id=?
    """, (id,))
    if not e:
        flash('Entity not found.', 'danger')
        return redirect(url_for('entities'))
    icon = ENTITY_ICONS.get(e['entity_type'], 'bi-grid')
    label = dict(ENTITY_TYPES).get(e['entity_type'], e['entity_type'])
    return render_template('entity_view.html', e=e, icon=icon, label=label)


@app.route('/entities/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@manager_required
def entity_edit(id):
    e = row("SELECT * FROM business_entities WHERE id=?", (id,))
    if not e:
        flash('Entity not found.', 'danger')
        return redirect(url_for('entities'))
    gl_accs = rows("SELECT id, code, name FROM gl_accounts WHERE is_active=1 ORDER BY code")
    if request.method == 'POST':
        execute("""
            UPDATE business_entities SET
              name=?, entity_type=?, account_number=?, account_name=?, branch=?,
              swift_code=?, contact_person=?, phone=?, email=?, address=?,
              notes=?, gl_account_id=?
            WHERE id=?
        """, (
            request.form['name'].strip(),
            request.form['entity_type'],
            request.form.get('account_number', '').strip() or None,
            request.form.get('account_name',   '').strip() or None,
            request.form.get('branch',         '').strip() or None,
            request.form.get('swift_code',     '').strip() or None,
            request.form.get('contact_person', '').strip() or None,
            request.form.get('phone',          '').strip() or None,
            request.form.get('email',          '').strip() or None,
            request.form.get('address',        '').strip() or None,
            request.form.get('notes',          '').strip() or None,
            int(request.form['gl_account_id']) if request.form.get('gl_account_id') else None,
            id,
        ))
        log_action('edit_entity', request.form['name'])
        flash('Entity updated.', 'success')
        return redirect(url_for('entity_view', id=id))
    return render_template('entity_form.html', e=e, entity_types=ENTITY_TYPES, gl_accs=gl_accs)


@app.route('/entities/<int:id>/toggle', methods=['POST'])
@login_required
@manager_required
def entity_toggle(id):
    e = row("SELECT id, name, is_active FROM business_entities WHERE id=?", (id,))
    if e:
        new_status = 0 if e['is_active'] else 1
        execute("UPDATE business_entities SET is_active=? WHERE id=?", (new_status, id))
        state = 'activated' if new_status else 'deactivated'
        log_action('toggle_entity', f'{e["name"]} {state}')
        flash(f'{e["name"]} {state}.', 'success')
    return redirect(url_for('entity_view', id=id))


@app.route('/entities/<int:id>/delete', methods=['POST'])
@login_required
@admin_required
def entity_delete(id):
    e = row("SELECT name FROM business_entities WHERE id=?", (id,))
    if e:
        execute("DELETE FROM business_entities WHERE id=?", (id,))
        log_action('delete_entity', e['name'])
        flash(f'{e["name"]} deleted.', 'info')
    return redirect(url_for('entities'))
