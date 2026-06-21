from app import app, row, rows, scalar, execute, insert, get_db, log_action, login_required, admin_required, get_company_settings
from config import Config
from flask import render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash
from datetime import datetime
from validators import validate_password_strength, ValidationError
import os

VALID_ROLES = {'admin', 'manager', 'accountant', 'cashier', 'officer', 'staff'}


def _validate_user_role(role, officer_id=None):
    if role not in VALID_ROLES:
        return 'Select a valid system role.'
    if role == 'officer' and not officer_id:
        return 'Program Officer users must be linked to a Program Officer record.'
    return None


@app.route('/admin/company', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_company():
    if request.method == 'POST':
        existing = row("SELECT TOP 1 id FROM company_settings ORDER BY id")
        values = (
            request.form.get('company_name', '').strip() or 'MicroFinance',
            request.form.get('short_name', '').strip() or 'MFI',
            request.form.get('license_no', '').strip() or None,
            request.form.get('address', '').strip() or None,
            request.form.get('phone', '').strip() or None,
            request.form.get('email', '').strip() or None,
            request.form.get('report_footer', '').strip() or None,
        )
        if existing:
            execute("""
                UPDATE company_settings
                SET company_name=?, short_name=?, license_no=?, address=?,
                    phone=?, email=?, report_footer=?, updated_at=GETDATE()
                WHERE id=?
            """, values + (existing['id'],))
        else:
            insert("""
                INSERT INTO company_settings
                  (company_name,short_name,license_no,address,phone,email,report_footer)
                VALUES(?,?,?,?,?,?,?)
            """, values)
        log_action('company_settings', values[0])
        flash('Company profile updated.', 'success')
        return redirect(url_for('admin_company'))
    return render_template('admin_company.html', company_settings=get_company_settings())


@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    data = rows("""
        SELECT u.id, u.username, u.full_name, u.role, u.is_active, u.created_at,
               po.name AS officer_name
        FROM users u
        LEFT JOIN program_officers po ON po.id=u.officer_id
        ORDER BY u.username
    """)
    return render_template('admin_users.html', users=data)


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
            return render_template('admin_user_form.html', u=None, officers=officers)
        role = request.form['role']
        oid = request.form.get('officer_id') or None
        role_err = _validate_user_role(role, oid)
        if role_err:
            flash(role_err, 'danger')
            return render_template('admin_user_form.html', u=None, officers=officers)
        pw  = generate_password_hash(request.form['password'])
        insert("INSERT INTO users(username,password_hash,full_name,role,officer_id) VALUES(?,?,?,?,?)",
               (request.form['username'], pw, request.form.get('full_name', ''),
                role, oid))
        flash('User created.', 'success')
        return redirect(url_for('admin_users'))
    return render_template('admin_user_form.html', u=None, officers=officers)


@app.route('/admin/users/<int:id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_user_edit(id):
    u        = row("SELECT * FROM users WHERE id=?", (id,))
    officers = rows("SELECT id, name FROM program_officers WHERE status=1 ORDER BY name")
    if not u: return redirect(url_for('admin_users'))
    if request.method == 'POST':
        oid       = request.form.get('officer_id') or None
        role      = request.form['role']
        role_err = _validate_user_role(role, oid)
        if role_err:
            flash(role_err, 'danger')
            return render_template('admin_user_form.html', u=u, officers=officers)
        is_active = int(request.form.get('is_active', 1))
        if request.form.get('password'):
            try:
                validate_password_strength(request.form['password'])
            except ValidationError as e:
                flash(e.message, 'danger')
                return render_template('admin_user_form.html', u=u, officers=officers)
            ph = generate_password_hash(request.form['password'])
            execute("UPDATE users SET username=?,password_hash=?,full_name=?,role=?,is_active=?,officer_id=? WHERE id=?",
                    (request.form['username'], ph, request.form.get('full_name', ''),
                     role, is_active, oid, id))
        else:
            execute("UPDATE users SET username=?,full_name=?,role=?,is_active=?,officer_id=? WHERE id=?",
                    (request.form['username'], request.form.get('full_name', ''),
                     role, is_active, oid, id))
        flash('User updated.', 'success')
        return redirect(url_for('admin_users'))
    return render_template('admin_user_form.html', u=u, officers=officers)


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
            c.execute(f"BACKUP DATABASE [{db_name}] TO DISK = N'{backup_path}' WITH FORMAT, INIT, NAME = N'{db_name} Full Backup'")
        flash(f'Backup created: backups/{db_name}_{timestamp}.bak', 'success')
    except Exception as e:
        flash(f'Backup failed: {e}', 'danger')
    return redirect(request.referrer or url_for('admin_users'))
