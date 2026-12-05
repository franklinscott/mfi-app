from app import app, row, rows, scalar, execute, insert, get_db, log_action, login_required, admin_required, get_company_settings, request_or_consume_approval
from config import Config
from flask import render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash
from datetime import datetime
from validators import validate_password_strength, ValidationError
import os
import secrets

VALID_ROLES = {'admin', 'manager', 'accountant', 'cashier', 'officer', 'staff'}
ROLE_LABELS = {
    'staff': 'Staff',
    'officer': 'Program Officer',
    'cashier': 'Cashier / Teller',
    'accountant': 'Accountant',
    'manager': 'Branch Manager',
    'admin': 'Administrator',
}
ROLE_DESCRIPTIONS = {
    'staff': 'Read-only/back-office support access where permitted.',
    'officer': 'Field user linked to one loan officer; can work assigned groups and collections.',
    'cashier': 'Office cash user for receipts, withdrawals, and cash consolidation support.',
    'accountant': 'Finance user for journals, GL reports, reconciliations, and posting controls.',
    'manager': 'Branch control user for approvals, overrides, reports, and operational review.',
    'admin': 'System owner with user management, setup, imports, backups, and all privileges.',
}
SENSITIVE_ROLES = {'admin', 'manager', 'accountant'}
ROLE_PERMISSIONS = {
    'staff': ['View permitted member and report screens'],
    'officer': ['View assigned groups', 'Register field collections', 'View assigned member history'],
    'cashier': ['Record office cash receipts', 'Record savings transactions', 'Support cash consolidation'],
    'accountant': ['Post manual journals after approval', 'Reverse journals after approval', 'Run GL reports', 'Lock accounting periods'],
    'manager': ['Approve loans and sensitive actions', 'Open/close working day', 'Review operational controls', 'Override group qualification where allowed'],
    'admin': ['Manage users and roles after approval', 'Configure company/profile', 'Run imports after approval', 'Back up database', 'Unlock accounting periods'],
}


def _active_admin_count(exclude_id=None):
    if exclude_id:
        return int(scalar("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1 AND id<>?", (exclude_id,)) or 0)
    return int(scalar("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1") or 0)


def _user_form_context(u, officers, companies=None):
    return {
        'u': u,
        'officers': officers,
        'companies': companies or rows("SELECT id, company_code, company_name FROM companies WHERE is_active=1 ORDER BY company_name"),
        'role_labels': ROLE_LABELS,
        'role_descriptions': ROLE_DESCRIPTIONS,
        'sensitive_roles': SENSITIVE_ROLES,
    }


def _validate_user_role(role, officer_id=None):
    if role not in VALID_ROLES:
        return 'Select a valid system role.'
    if role == 'officer' and not officer_id:
        return 'Program Officer users must be linked to a Program Officer record.'
    return None


def _temporary_password():
    """Generate a strong password suitable for one-time account recovery."""
    return f"Tmp-{secrets.token_urlsafe(9)}-A1"


@app.route('/admin/company', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_company():
    if request.method == 'POST':
        existing = row("SELECT TOP 1 id FROM company_settings WHERE ISNULL(company_id,1)=? ORDER BY id", (session.get('company_id') or 1,))
        values = (
            request.form.get('company_name', '').strip() or 'MicroFinance',
            request.form.get('short_name', '').strip() or 'MFI',
            request.form.get('license_no', '').strip() or None,
            request.form.get('address', '').strip() or None,
            request.form.get('phone', '').strip() or None,
            request.form.get('email', '').strip() or None,
            request.form.get('logo_file', '').strip() or None,
            request.form.get('report_footer', '').strip() or None,
        )
        if existing:
            execute("""
                UPDATE company_settings
                SET company_name=?, short_name=?, license_no=?, address=?,
                    phone=?, email=?, logo_file=?, report_footer=?, updated_at=GETDATE()
                WHERE id=?
            """, values + (existing['id'],))
        else:
            insert("""
                INSERT INTO company_settings
                  (company_name,short_name,license_no,address,phone,email,logo_file,report_footer)
                VALUES(?,?,?,?,?,?,?,?)
            """, values)
        log_action('company_settings', values[0])
        flash('Company profile updated.', 'success')
        return redirect(url_for('admin_company'))
    return render_template('admin_company.html', company_settings=get_company_settings())


@app.route('/admin/companies', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_companies():
    if request.method == 'POST':
        code = request.form.get('company_code', '').strip().lower()
        name = request.form.get('company_name', '').strip()
        if not code or not name:
            flash('Company code and name are required.', 'danger')
            return redirect(url_for('admin_companies'))
        if row("SELECT id FROM companies WHERE company_code=?", (code,)):
            flash('Company code already exists.', 'danger')
            return redirect(url_for('admin_companies'))
        insert("INSERT INTO companies(company_code,company_name,database_name,is_active) VALUES(?,?,DB_NAME(),1)", (code, name))
        log_action('company_create', f'{code}: {name}')
        flash('Company tenant created.', 'success')
        return redirect(url_for('admin_companies'))
    data = rows("SELECT * FROM companies ORDER BY company_name")
    return render_template('admin_companies.html', companies=data)


@app.route('/admin/roles')
@login_required
@admin_required
def admin_roles():
    return render_template('admin_roles.html', role_labels=ROLE_LABELS,
                           role_descriptions=ROLE_DESCRIPTIONS,
                           role_permissions=ROLE_PERMISSIONS,
                           sensitive_roles=SENSITIVE_ROLES)


@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    data = rows("""
        SELECT u.id, u.username, u.full_name, u.role, u.is_active, u.created_at,
               po.name AS officer_name, c.company_name
        FROM users u
        LEFT JOIN program_officers po ON po.id=u.officer_id
        LEFT JOIN companies c ON c.id=ISNULL(u.company_id,1)
        ORDER BY c.company_name, u.username
    """)
    return render_template('admin_users.html', users=data, role_labels=ROLE_LABELS, role_descriptions=ROLE_DESCRIPTIONS)


@app.route('/admin/users/new', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_user_new():
    officers = rows("SELECT id, name FROM program_officers WHERE status=1 ORDER BY name")
    if request.method == 'POST':
        try:
            validate_password_strength(request.form.get('password', ''))
        except ValidationError as e:
            flash(e.message, 'danger')
            return render_template('admin_user_form.html', **_user_form_context(None, officers))
        role = request.form['role']
        oid = request.form.get('officer_id') or None
        company_id = int(request.form.get('company_id') or session.get('company_id') or 1)
        role_err = _validate_user_role(role, oid)
        if role_err:
            flash(role_err, 'danger')
            return render_template('admin_user_form.html', **_user_form_context(None, officers))
        username = request.form['username'].strip()
        full_name = request.form.get('full_name', '')
        if role in SENSITIVE_ROLES:
            payload = {'username': username, 'full_name': full_name, 'role': role, 'officer_id': oid, 'company_id': company_id}
            if not request_or_consume_approval('USER_CREATE_SENSITIVE', 'user', 0,
                                               f'Create {username} as {ROLE_LABELS.get(role, role)}', payload):
                return redirect(url_for('admin_users'))
        pw  = generate_password_hash(request.form['password'])
        insert("INSERT INTO users(company_id,username,password_hash,full_name,role,officer_id) VALUES(?,?,?,?,?,?)",
               (company_id, username, pw, full_name,
                role, oid))
        log_action('user_create', f'{username} created as {role} by {session.get("username", "?")}')
        flash('User created.', 'success')
        return redirect(url_for('admin_users'))
    return render_template('admin_user_form.html', **_user_form_context(None, officers))


@app.route('/admin/users/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_user_edit(id):
    u        = row("SELECT * FROM users WHERE id=?", (id,))
    officers = rows("SELECT id, name FROM program_officers WHERE status=1 ORDER BY name")
    if not u: return redirect(url_for('admin_users'))
    if request.method == 'POST':
        oid       = request.form.get('officer_id') or None
        company_id = int(request.form.get('company_id') or u.get('company_id') or 1)
        role      = request.form['role']
        role_err = _validate_user_role(role, oid)
        if role_err:
            flash(role_err, 'danger')
            return render_template('admin_user_form.html', **_user_form_context(u, officers))
        is_active = int(request.form.get('is_active', 1))
        old_role = u['role']
        old_active = int(u['is_active'] or 0)
        if old_role == 'admin' and (role != 'admin' or not is_active) and _active_admin_count(exclude_id=id) == 0:
            flash('This is the last active administrator. Create another active admin before demoting or disabling this user.', 'danger')
            return render_template('admin_user_form.html', **_user_form_context(u, officers))
        sensitive_change = (old_role != role) or (old_active != is_active)
        if sensitive_change:
            payload = {
                'user_id': id,
                'username': request.form['username'].strip(),
                'old_role': old_role,
                'new_role': role,
                'old_active': old_active,
                'new_active': is_active,
                'officer_id': oid,
                'company_id': company_id,
            }
            if not request_or_consume_approval('USER_ROLE_CHANGE', 'user', id,
                                               f'Change {u["username"]}: {old_role} -> {role}', payload):
                return redirect(url_for('admin_users'))
        if request.form.get('password'):
            try:
                validate_password_strength(request.form['password'])
            except ValidationError as e:
                flash(e.message, 'danger')
                return render_template('admin_user_form.html', **_user_form_context(u, officers))
            ph = generate_password_hash(request.form['password'])
            execute("""UPDATE users
                       SET username=?,password_hash=?,full_name=?,role=?,is_active=?,
                           officer_id=?,company_id=?,force_password_change=1,password_changed_at=NULL
                       WHERE id=?""",
                    (request.form['username'], ph, request.form.get('full_name', ''),
                     role, is_active, oid, company_id, id))
        else:
            execute("UPDATE users SET username=?,full_name=?,role=?,is_active=?,officer_id=?,company_id=? WHERE id=?",
                    (request.form['username'], request.form.get('full_name', ''),
                     role, is_active, oid, company_id, id))
        if old_role != role:
            log_action('user_role_change', f'{u["username"]}: {old_role} -> {role} by {session.get("username", "?")}')
        if old_active != is_active:
            log_action('user_status_change', f'{u["username"]}: {"active" if old_active else "inactive"} -> {"active" if is_active else "inactive"}')
        if old_role == role and old_active == is_active:
            log_action('user_update', f'{u["username"]} updated by {session.get("username", "?")}')
        flash('User updated.', 'success')
        return redirect(url_for('admin_users'))
    return render_template('admin_user_form.html', **_user_form_context(u, officers))


@app.route('/admin/users/<int:id>/reset-password', methods=['POST'])
@login_required
@admin_required
def admin_user_reset_password(id):
    user = row("SELECT id, username, full_name, is_active FROM users WHERE id=?", (id,))
    if not user:
        flash('User account not found.', 'danger')
        return redirect(url_for('admin_users'))

    temporary_password = _temporary_password()
    execute("""
        UPDATE users
        SET password_hash=?, force_password_change=1, password_changed_at=NULL
        WHERE id=?
    """, (generate_password_hash(temporary_password), id))
    log_action('reset_user_password', f"Password reset for {user['username']}")

    response = app.make_response(render_template(
        'admin_password_reset.html',
        user=user,
        temporary_password=temporary_password,
    ))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
    response.headers['Pragma'] = 'no-cache'
    return response


@app.route('/admin/audit')
@login_required
@admin_required
def admin_audit():
    q_user   = request.args.get('user', '').strip()
    q_action = request.args.get('action', '').strip()
    q_from   = request.args.get('from', '')
    q_to     = request.args.get('to', '')
    page     = max(1, int(request.args.get('page', 1) or 1))
    per_page = 50

    where, params = ['1=1'], []
    if q_user:   where.append("username LIKE ?"); params.append(f'%{q_user}%')
    if q_action: where.append("action=?");        params.append(q_action)
    if q_from:   where.append("CAST(created_at AS DATE)>=?"); params.append(q_from)
    if q_to:     where.append("CAST(created_at AS DATE)<=?"); params.append(q_to)

    where_sql   = ' AND '.join(where)
    total       = scalar(f"SELECT COUNT(*) FROM audit_log WHERE {where_sql}", params) or 0
    data        = rows(f"""
        SELECT * FROM audit_log WHERE {where_sql}
        ORDER BY created_at DESC
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
    """, params + [(page - 1) * per_page, per_page])
    action_list = [r['action'] for r in rows("SELECT DISTINCT action FROM audit_log ORDER BY action")]
    pages       = max(1, (total + per_page - 1) // per_page)
    return render_template('admin_audit.html', log=data,
                           total=total, page=page, pages=pages, per_page=per_page,
                           q_user=q_user, q_action=q_action,
                           q_from=q_from, q_to=q_to, action_list=action_list)


@app.route('/admin/backup', methods=['POST'])
@login_required
@admin_required
def admin_backup():
    backup_dir = os.path.join(os.path.dirname(__file__), '..', 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    timestamp   = datetime.now().strftime('%Y%m%d_%H%M%S')
    db_name = Config.DB_DATABASE
    backup_path = os.path.abspath(os.path.join(backup_dir, f'{db_name}_{timestamp}.bak')).replace('\\', '\\\\')
    try:
        with get_db() as c:
            c.autocommit = True
            safe_db = db_name.replace(']', ']]')
            safe_path = backup_path.replace("'", "''")
            c.execute(f"BACKUP DATABASE [{safe_db}] TO DISK = N'{safe_path}' WITH FORMAT, INIT, NAME = N'{safe_db} Full Backup'")
        flash(f'Backup created: backups/{db_name}_{timestamp}.bak', 'success')
    except Exception as e:
        flash(f'Backup failed: {e}', 'danger')
    return redirect(request.referrer or url_for('admin_users'))
