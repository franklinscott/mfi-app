from app import app, log_action, row, rows, scalar, execute, insert, login_required, MONTHS, DatabaseError
from flask import render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import date, datetime, timezone
from validators import validate_password_strength, ValidationError
from collections import defaultdict
from time import time
from urllib.parse import urlparse, urljoin
import logging

logger = logging.getLogger(__name__)

# In-memory login rate limiter: ip → list of failure timestamps
_fail_log = defaultdict(list)
_MAX_ATTEMPTS = 5
_WINDOW_SECS  = 600   # 10 minutes

# Pre-computed dummy hash to prevent timing attacks / username enumeration
_DUMMY_HASH = generate_password_hash('__mfi_timing_mitigation_dummy_password__')


def _is_safe_url(target):
    """Ensure redirect target is a safe relative path on the same host."""
    if not target:
        return False
    # Disallow protocol-relative URLs (//attacker.com) and backslash tricks
    if target.startswith('//') or target.startswith('\\\\') or '\\' in target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc


def _is_locked(ip):
    now = time()
    recent = [t for t in _fail_log[ip] if now - t < _WINDOW_SECS]
    _fail_log[ip] = recent
    return len(recent) >= _MAX_ATTEMPTS


def _record_fail(ip):
    _fail_log[ip].append(time())


@app.route('/login', methods=['GET', 'POST'])
def login():
    ip = request.remote_addr
    if request.method == 'POST':
        if _is_locked(ip):
            flash('Too many failed attempts. Please wait 10 minutes before trying again.', 'danger')
            return render_template('login.html')
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        try:
            u = row("SELECT * FROM users WHERE username=? AND is_active=1", (username,))
        except Exception:
            logger.exception('Login failed: database unavailable')
            flash('The system is temporarily unavailable. Please try again in a moment or contact the administrator.', 'danger')
            return render_template('login.html'), 503
        if u and u.get('locked_until') and u['locked_until'] > datetime.now():
            flash(f'Account is locked until {u["locked_until"]}. Ask an administrator to reset the password if urgent.', 'danger')
            return render_template('login.html')

        # Constant-time password check: prevent username enumeration via timing discrepancy
        if u:
            is_valid_pw = check_password_hash(u['password_hash'], password)
        else:
            check_password_hash(_DUMMY_HASH, password)
            is_valid_pw = False

        if u and is_valid_pw:
            _fail_log.pop(ip, None)   # clear failures on success
            try:
                execute("UPDATE users SET failed_login_count=0, locked_until=NULL, last_login_at=GETDATE() WHERE id=?", (u['id'],))
            except Exception:
                pass
            session.clear()
            session.permanent     = bool(request.form.get('remember_me'))
            session['user_id']    = u['id']
            session['username']   = u['username']
            session['full_name']  = u['full_name'] or u['username']
            session['role']       = u['role']
            session['officer_id'] = u.get('officer_id')
            session['company_id'] = int(u.get('company_id') or 1)
            session['_last_active'] = datetime.now(timezone.utc).isoformat()
            log_action('USER_LOGIN', f"User '{u['username']}' logged in from IP {ip}")

            force_change = bool(u.get('force_password_change')) or check_password_hash(u['password_hash'], 'admin123')
            if force_change:
                session['force_password_change'] = True
                flash('Change the initial password before using the system.', 'warning')
                return redirect(url_for('profile'))

            next_url = request.args.get('next')
            if next_url and _is_safe_url(next_url):
                return redirect(next_url)
            return redirect(url_for('dashboard'))

        _record_fail(ip)
        remaining = _MAX_ATTEMPTS - len(_fail_log[ip])
        log_action('LOGIN_FAILED', f"Failed login attempt for user '{username}' from IP {ip}")
        if u:
            try:
                new_count = int(u.get('failed_login_count') or 0) + 1
                if new_count >= _MAX_ATTEMPTS:
                    execute("UPDATE users SET failed_login_count=?, locked_until=DATEADD(minute,10,GETDATE()) WHERE id=?", (new_count, u['id']))
                    log_action('ACCOUNT_LOCKED', f"Account '{username}' locked for 10 minutes due to {new_count} consecutive failed attempts from IP {ip}")
                else:
                    execute("UPDATE users SET failed_login_count=? WHERE id=?", (new_count, u['id']))
            except Exception:
                pass
        flash(f'Invalid username or password. {remaining} attempt(s) remaining before lockout.', 'danger')
    return render_template('login.html')


@app.route('/logout')
def logout():
    uname = session.get('username')
    if uname:
        log_action('USER_LOGOUT', f"User '{uname}' logged out")
    session.clear()
    return redirect(url_for('login'))


@app.route('/')
@login_required
def dashboard():
    import json
    from app import my_officer_id, DAYS

    role = session.get('role')
    # Re-fetch officer_id fresh from DB every time (in case session is stale)
    u_fresh = row("SELECT officer_id FROM users WHERE id=?", (session['user_id'],))
    oid = u_fresh['officer_id'] if u_fresh else None
    if role in ('admin', 'manager'):
        oid = None
    officer_unlinked = (role == 'officer' and oid is None)

    if oid:
        stats = {
            'members'     : scalar("SELECT COUNT(*) FROM members WHERE status=1 AND group_id IN (SELECT id FROM groups WHERE program_officer_id=?)", (oid,)) or 0,
            'groups'      : scalar("SELECT COUNT(*) FROM groups WHERE status=1 AND program_officer_id=?", (oid,)) or 0,
            'active_loans': scalar("SELECT COUNT(*) FROM loan_accounts WHERE status=1 AND group_id IN (SELECT id FROM groups WHERE program_officer_id=?)", (oid,)) or 0,
            'portfolio'   : scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1 AND group_id IN (SELECT id FROM groups WHERE program_officer_id=?)", (oid,)) or 0,
            'savings'     : scalar("SELECT ISNULL(SUM(balance),0) FROM savings_accounts WHERE status=1 AND member_id IN (SELECT id FROM members WHERE group_id IN (SELECT id FROM groups WHERE program_officer_id=?))", (oid,)) or 0,
            'overdue'     : scalar("SELECT ISNULL(SUM(overdue_amount),0) FROM loan_accounts WHERE status=1 AND overdue_amount>0 AND group_id IN (SELECT id FROM groups WHERE program_officer_id=?)", (oid,)) or 0,
        }
        recent_loans = rows("""
            SELECT TOP 5 la.id, m.name AS member_name, la.disbursed_amount,
                   la.disbursed_date, la.outstanding
            FROM loan_accounts la
            JOIN members m ON m.id=la.member_id
            JOIN groups g ON g.id=la.group_id
            WHERE g.program_officer_id=?
            ORDER BY la.created_at DESC
        """, (oid,))
        monthly = rows("""
            SELECT MONTH(la.disbursed_date) AS mo, SUM(la.disbursed_amount) AS total
            FROM loan_accounts la
            JOIN groups g ON g.id=la.group_id
            WHERE YEAR(la.disbursed_date)=YEAR(GETDATE()) AND g.program_officer_id=?
            GROUP BY MONTH(la.disbursed_date) ORDER BY mo
        """, (oid,))
    else:
        stats = {
            'members'     : scalar("SELECT COUNT(*) FROM members WHERE status=1") or 0,
            'groups'      : scalar("SELECT COUNT(*) FROM groups WHERE status=1") or 0,
            'active_loans': scalar("SELECT COUNT(*) FROM loan_accounts WHERE status=1") or 0,
            'portfolio'   : scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0,
            'savings'     : scalar("SELECT ISNULL(SUM(balance),0) FROM savings_accounts WHERE status=1") or 0,
            'overdue'     : scalar("SELECT ISNULL(SUM(overdue_amount),0) FROM loan_accounts WHERE status=1 AND overdue_amount>0") or 0,
        }
        recent_loans = rows("""
            SELECT TOP 5 la.id, m.name AS member_name, la.disbursed_amount,
                   la.disbursed_date, la.outstanding
            FROM loan_accounts la JOIN members m ON m.id=la.member_id
            ORDER BY la.created_at DESC
        """)
        monthly = rows("""
            SELECT MONTH(disbursed_date) AS mo, SUM(disbursed_amount) AS total
            FROM loan_accounts
            WHERE YEAR(disbursed_date)=YEAR(GETDATE())
            GROUP BY MONTH(disbursed_date) ORDER BY mo
        """)

    chart_data = {m['mo']: float(m['total']) for m in monthly}

    # PAR trend: overdue amount by month for the last 6 months
    par_months_raw = rows("""
        SELECT YEAR(s.due_date) AS yr, MONTH(s.due_date) AS mo,
               ISNULL(SUM(s.installment_amount - s.paid_amount), 0) AS overdue_amt
        FROM loan_schedule s
        WHERE s.status != 1 AND s.due_date < GETDATE()
          AND s.due_date >= DATEADD(month, -5,
              DATEFROMPARTS(YEAR(GETDATE()), MONTH(GETDATE()), 1))
        GROUP BY YEAR(s.due_date), MONTH(s.due_date)
        ORDER BY yr, mo
    """)
    _MONTH_ABB = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']
    par_labels = [f"{_MONTH_ABB[r['mo']-1]} {str(r['yr'])[2:]}" for r in par_months_raw]
    par_values = [float(r['overdue_amt']) for r in par_months_raw]

    wd = row("SELECT * FROM working_days WHERE status=1")

    today_groups = []
    if wd:
        oid_filt = "AND g.program_officer_id=?" if oid else ""
        params = [str(wd['date']), str(wd['date']), wd['date'].weekday() + 1] + ([oid] if oid else [])
        today_groups = rows(f"""
            SELECT g.id, g.name, po.name AS officer_name,
                   COUNT(DISTINCT m.id)  AS member_count,
                   COUNT(DISTINCT la.id) AS loan_count,
                   ISNULL(col.collected_amt, 0) AS collected_amt,
                   ISNULL(exp.expected_amt,  0) AS expected_amt,
                   CASE WHEN ISNULL(col.collected_amt,0) > 0 THEN 1 ELSE 0 END AS collected_today
            FROM groups g
            JOIN program_officers po ON po.id=g.program_officer_id
            LEFT JOIN members m  ON m.group_id=g.id AND m.status=1
            LEFT JOIN loan_accounts la ON la.group_id=g.id AND la.status=1
            LEFT JOIN (
                SELECT la2.group_id, SUM(lt.credit) AS collected_amt
                FROM loan_transactions lt
                JOIN loan_accounts la2 ON la2.id=lt.loan_id
                WHERE lt.trans_date=? AND lt.credit>0
                GROUP BY la2.group_id
            ) col ON col.group_id=g.id
            LEFT JOIN (
                SELECT la3.group_id, SUM(s.installment_amount - s.paid_amount) AS expected_amt
                FROM loan_schedule s JOIN loan_accounts la3 ON la3.id=s.loan_id
                WHERE s.due_date=? AND s.status!=1
                GROUP BY la3.group_id
            ) exp ON exp.group_id=g.id
            WHERE g.meeting_day=? AND g.status=1 {oid_filt}
            GROUP BY g.id, g.name, po.name, col.collected_amt, exp.expected_amt
            ORDER BY col.collected_amt, g.name
        """, params)
        for g in today_groups:
            exp = float(g['expected_amt'] or 0)
            col = float(g['collected_amt'] or 0)
            g['expected_amt']  = exp
            g['collected_amt'] = col
            g['pct'] = min(100, round(col / exp * 100) if exp > 0 else (100 if col > 0 else 0))

    today_collected = 0
    today_transactions = 0
    owner_profit = None
    overdue_members = []
    if role in ('admin', 'manager'):
        profit_date = wd['date'] if wd else date.today().isoformat()
        income_today = float(scalar("""
            SELECT ISNULL(SUM(jl.credit - jl.debit), 0)
            FROM journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
            JOIN gl_accounts a ON a.id=jl.account_id
            WHERE je.entry_date=? AND a.type='INCOME'
        """, (profit_date,)) or 0)
        expense_today = float(scalar("""
            SELECT ISNULL(SUM(jl.debit - jl.credit), 0)
            FROM journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
            JOIN gl_accounts a ON a.id=jl.account_id
            WHERE je.entry_date=? AND a.type='EXPENSE'
        """, (profit_date,)) or 0)
        owner_profit = {
            'date': str(profit_date)[:10],
            'income': round(income_today, 2),
            'expense': round(expense_today, 2),
            'profit': round(income_today - expense_today, 2),
        }
        gl_missing_today = int((scalar("""
            SELECT COUNT(*) FROM loan_transactions lt
            WHERE lt.trans_date=? AND NOT EXISTS (
                SELECT 1 FROM journal_entries je
                WHERE je.reference LIKE CONCAT('LN', lt.loan_id, '%') AND je.entry_date=lt.trans_date
            )
        """, (profit_date,)) or 0))
        pending_approvals = int(scalar("SELECT COUNT(*) FROM approval_requests WHERE status='PENDING'") or 0)
        cashup_done = bool(row("SELECT TOP 1 id FROM cash_consolidations WHERE trans_date=?", (profit_date,)))
        glp = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)
        par30 = float(scalar("""
            SELECT ISNULL(SUM(la.outstanding),0)
            FROM loan_accounts la
            WHERE la.status=1 AND EXISTS (
                SELECT 1 FROM loan_schedule s
                WHERE s.loan_id=la.id AND s.status!=1 AND (s.installment_amount-s.paid_amount)>0
                  AND DATEDIFF(day, s.due_date, ?) >= 30
            )
        """, (profit_date,)) or 0)
        owner_profit['pending_approvals'] = pending_approvals
        owner_profit['gl_missing_today'] = gl_missing_today
        owner_profit['cashup_done'] = cashup_done
        owner_profit['par30_pct'] = round(par30 / glp * 100, 2) if glp else 0.0
    if oid and wd:
        today_collected = scalar("""
            SELECT ISNULL(SUM(lt.credit),0)
            FROM loan_transactions lt
            JOIN loan_accounts la ON la.id=lt.loan_id
            JOIN groups g ON g.id=la.group_id
            WHERE lt.trans_date=? AND lt.credit>0 AND g.program_officer_id=?
        """, (wd['date'], oid)) or 0
        today_transactions = scalar("""
            SELECT COUNT(DISTINCT lt.id)
            FROM loan_transactions lt
            JOIN loan_accounts la ON la.id=lt.loan_id
            JOIN groups g ON g.id=la.group_id
            WHERE lt.trans_date=? AND lt.credit>0 AND g.program_officer_id=?
        """, (wd['date'], oid)) or 0
        overdue_members = rows("""
            SELECT TOP 10 m.name AS member_name, g.name AS group_name,
                   la.overdue_amount, la.id AS loan_id
            FROM loan_accounts la
            JOIN members m ON m.id=la.member_id
            JOIN groups g ON g.id=la.group_id
            WHERE la.status=1 AND la.overdue_amount>0 AND g.program_officer_id=?
            ORDER BY la.overdue_amount DESC
        """, (oid,))

    return render_template('dashboard.html', stats=stats, wd=wd,
                           recent_loans=recent_loans, chart_data=json.dumps(chart_data),
                           months_abbr=MONTHS, today_groups=today_groups,
                           is_officer=bool(oid),
                           today_collected=today_collected,
                           today_transactions=today_transactions,
                           overdue_members=overdue_members,
                           owner_profit=owner_profit,
                           officer_unlinked=officer_unlinked,
                           par_labels=json.dumps(par_labels),
                           par_values=json.dumps(par_values))


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        user_row = row("SELECT password_hash FROM users WHERE id=?", (session['user_id'],))
        current_password = request.form.get('current_password', '')
        if not user_row or not check_password_hash(user_row['password_hash'], current_password):
            flash('Current password is wrong.', 'danger')
        else:
            new_pw = request.form.get('new_password', '').strip()
            confirm_pw = request.form.get('confirm_password', '').strip()
            if new_pw:
                if new_pw != confirm_pw:
                    flash('New password and confirmation do not match.', 'danger')
                    u = row("SELECT id, username, full_name, role FROM users WHERE id=?", (session['user_id'],))
                    return render_template('profile.html', u=u)
                if check_password_hash(user_row['password_hash'], new_pw):
                    flash('New password must be different from the current password.', 'danger')
                    u = row("SELECT id, username, full_name, role FROM users WHERE id=?", (session['user_id'],))
                    return render_template('profile.html', u=u)
                try:
                    validate_password_strength(new_pw, 'New password')
                except ValidationError as e:
                    flash(e.message, 'danger')
                    u = row("SELECT id, username, full_name, role FROM users WHERE id=?", (session['user_id'],))
                    return render_template('profile.html', u=u)
                execute("""
                    UPDATE users
                    SET full_name=?, password_hash=?, force_password_change=0,
                        password_changed_at=GETDATE()
                    WHERE id=?
                """, (request.form.get('full_name', session.get('full_name', '')),
                      generate_password_hash(new_pw), session['user_id']))
                session.pop('force_password_change', None)
            else:
                if session.get('force_password_change'):
                    flash('You must set a new password before continuing.', 'danger')
                    u = row("SELECT id, username, full_name, role FROM users WHERE id=?", (session['user_id'],))
                    return render_template('profile.html', u=u)
                execute("UPDATE users SET full_name=? WHERE id=?",
                        (request.form.get('full_name', session.get('full_name', '')), session['user_id']))
            session['full_name'] = request.form.get('full_name', session.get('full_name', ''))
            flash('Profile updated.', 'success')
    u = row("SELECT id, username, full_name, role FROM users WHERE id=?", (session['user_id'],))
    return render_template('profile.html', u=u)
