"""
Ledger reconciliation diagnostic (READ-ONLY).

Compares the operational sub-ledgers (savings balances, loan balances) with
their general-ledger control accounts and lists every account, loan and
journal entry that does not agree.  It never writes to the database.

Usage (from the app folder):

    python scripts\\ledger_reconcile.py --env companies\\lendme\\.env
    python scripts\\ledger_reconcile.py --env companies\\blissone\\.env --out reports\\blissone_recon

Output:
    * a summary on screen
    * a folder of CSV files (one per check) you can open in Excel
    * exit code 0 when everything agrees, 1 when differences were found

Control accounts assumed (same codes the app posts to):
    2001 savings, 2002 security deposits, 2003 group fund,
    1101 group loans receivable, 1102 individual loans receivable,
    5202 bad debts written off, 1001 cash.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

CENT = Decimal('0.01')
ZERO = Decimal('0.00')

SAVINGS_GL = '2001'
SECURITY_GL = '2002'
GROUP_FUND_GL = '2003'
GROUP_LOAN_GL = '1101'
INDIV_LOAN_GL = '1102'
BAD_DEBT_GL = '5202'
CASH_GL = '1001'

# Every account the app auto-posts to. After the integrity fix, a posting to a
# missing/inactive account makes the whole action refuse to save, so these
# must all exist and be active before go-live.
REQUIRED_GL_CODES = ['1001', '1002', '1101', '1102', '2001', '2002', '2003',
                     '4001', '4002', '4101', '4103', '4104', '4105', '5202']

LOAN_REF_RE = re.compile(r'^(LN|WO)(\d+)(?:-.*)?$', re.IGNORECASE)
SAV_REF_RE = re.compile(r'^SAV(\d+)(?:-.*)?$', re.IGNORECASE)


# ─────────────────────────────────────────────────────────────────────────────
# Pure helpers (unit-tested; no database needed)
# ─────────────────────────────────────────────────────────────────────────────

def D(v) -> Decimal:
    """Money as Decimal rounded to the cent."""
    if v is None or v == '':
        return ZERO
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


def loan_principal_remaining(ln) -> Decimal:
    """Principal a loan should still carry in 1101/1102.

    Repayments are split proportionally (principal share = disbursed / total due),
    so principal remaining = outstanding x disbursed / total due, where total due
    = disbursed + service_charge (the flat interest), falling back to the rate
    for rows without a service charge. Same basis as the app's
    Accounts > Reconciliation screen.
    """
    from utils import loan_total_due, principal_remaining
    total = loan_total_due(ln.get('disbursed_amount'), ln.get('service_charge'), ln.get('interest_rate'))
    return principal_remaining(ln.get('outstanding'), ln.get('disbursed_amount'), total)


def loan_gl_account(loan_type) -> str:
    return INDIV_LOAN_GL if str(loan_type or '').upper() == 'INDIVIDUAL' else GROUP_LOAN_GL


def parse_loan_ref(reference):
    m = LOAN_REF_RE.match(str(reference or '').strip())
    return int(m.group(2)) if m else None


def parse_savings_ref(reference):
    m = SAV_REF_RE.match(str(reference or '').strip())
    return int(m.group(1)) if m else None


def gl_balances(lines):
    """lines: dicts with code, debit, credit -> {code: debit-credit}."""
    out = defaultdict(lambda: ZERO)
    for ln in lines:
        out[ln['code']] += D(ln['debit']) - D(ln['credit'])
    return out


def check_required_accounts(gl_accounts):
    by_code = {str(a['code']): a for a in gl_accounts}
    out = []
    for code in REQUIRED_GL_CODES:
        a = by_code.get(code)
        if a is None:
            out.append({'gl_code': code, 'problem': 'missing from chart of accounts'})
        elif not a.get('is_active'):
            out.append({'gl_code': code, 'problem': f"inactive ({a.get('name')})"})
    return out


def check_control_totals(savings, loans, group_fund_total, gl_lines, tol=CENT):
    """Sub-ledger total vs GL control account, one row per control."""
    bal = gl_balances(gl_lines)
    sav_total = sum((D(s['balance']) for s in savings if not s['is_security']), ZERO)
    sec_total = sum((D(s['balance']) for s in savings if s['is_security']), ZERO)

    grp_princ = ZERO
    ind_princ = ZERO
    for ln in loans:
        if int(ln['status'] or 0) != 1:
            continue
        p = loan_principal_remaining(ln)
        if loan_gl_account(ln['loan_type']) == INDIV_LOAN_GL:
            ind_princ += p
        else:
            grp_princ += p

    # Liabilities carry credit balances, assets debit balances.
    rows_ = [
        ('Savings balances', SAVINGS_GL, sav_total, -bal[SAVINGS_GL]),
        ('Security deposit balances', SECURITY_GL, sec_total, -bal[SECURITY_GL]),
        ('Group loans - principal remaining', GROUP_LOAN_GL, grp_princ, bal[GROUP_LOAN_GL]),
        ('Individual loans - principal remaining', INDIV_LOAN_GL, ind_princ, bal[INDIV_LOAN_GL]),
    ]
    if group_fund_total is not None:
        rows_.append(('Group fund (informational)', GROUP_FUND_GL, D(group_fund_total), -bal[GROUP_FUND_GL]))
    result = []
    for name, code, sub, gl in rows_:
        diff = (sub - gl).quantize(CENT)
        result.append({
            'control': name, 'gl_code': code,
            'subledger_total': sub, 'gl_balance': gl, 'difference': diff,
            'status': 'OK' if abs(diff) <= tol else 'MISMATCH',
        })
    return result


def check_unbalanced_entries(entries, lines_by_entry, tol=CENT):
    """Journal entries whose debits and credits do not agree, or with no lines."""
    out = []
    for e in entries:
        lines = lines_by_entry.get(e['id'], [])
        dr = sum((D(l['debit']) for l in lines), ZERO)
        cr = sum((D(l['credit']) for l in lines), ZERO)
        if not lines or abs(dr - cr) > tol:
            out.append({
                'entry_id': e['id'], 'entry_date': e.get('entry_date'),
                'reference': e.get('reference'), 'description': e.get('description'),
                'total_debit': dr, 'total_credit': cr, 'difference': dr - cr,
                'line_count': len(lines),
            })
    return out


def check_savings_internal(savings, txn_totals, tol=CENT):
    """Stored balance vs sum of the account's own transactions; negative balances."""
    out = []
    for s in savings:
        computed = D(txn_totals.get(s['id'], ZERO))
        stored = D(s['balance'])
        problems = []
        if abs(stored - computed) > tol:
            problems.append('balance != sum of transactions')
        if stored < 0:
            problems.append('negative balance')
        if problems:
            out.append({
                'account_id': s['id'], 'member_id': s.get('member_id'),
                'program': 'SECURITY' if s['is_security'] else 'SAVINGS',
                'stored_balance': stored, 'transactions_total': computed,
                'difference': stored - computed, 'problem': '; '.join(problems),
            })
    return out


def check_loan_internal(loans, schedule_remaining, tol=CENT):
    """Active loans: stored outstanding vs unpaid instalments in loan_schedule."""
    out = []
    for ln in loans:
        if int(ln['status'] or 0) != 1:
            continue
        sched = schedule_remaining.get(ln['id'])
        if sched is None:
            out.append({'loan_id': ln['id'], 'stored_outstanding': D(ln['outstanding']),
                        'schedule_unpaid': '', 'difference': '', 'problem': 'active loan has no schedule'})
            continue
        diff = D(ln['outstanding']) - D(sched)
        if abs(diff) > tol:
            out.append({'loan_id': ln['id'], 'stored_outstanding': D(ln['outstanding']),
                        'schedule_unpaid': D(sched), 'difference': diff,
                        'problem': 'outstanding != unpaid schedule'})
    return out


def check_loan_gl(loans, loan_gl_lines, tol=CENT):
    """Per loan: principal the GL still carries (lines on 1101/1102 whose reference
    is LN<id>, LN<id>-..., or WO<id>) vs principal the loan should still carry.
    Also returns the GL amount on loan accounts that could not be tied to a loan."""
    by_loan = defaultdict(lambda: ZERO)
    unattributed = ZERO
    for l in loan_gl_lines:
        lid = parse_loan_ref(l['reference'])
        amt = D(l['debit']) - D(l['credit'])
        if lid is None:
            unattributed += amt
        else:
            by_loan[(lid, l['code'])] += amt

    out = []
    seen = set()
    for ln in loans:
        code = loan_gl_account(ln['loan_type'])
        status = int(ln['status'] or 0)
        expected = loan_principal_remaining(ln) if status == 1 else ZERO
        gl = by_loan.get((ln['id'], code), ZERO)
        other_code = GROUP_LOAN_GL if code == INDIV_LOAN_GL else INDIV_LOAN_GL
        wrong_acct = by_loan.get((ln['id'], other_code), ZERO)
        seen.add((ln['id'], code)); seen.add((ln['id'], other_code))
        diff = (gl + wrong_acct - expected).quantize(CENT)
        if abs(diff) > tol or wrong_acct != 0:
            if status == 3:
                reason = 'written off: GL principal not cleared correctly (see write-off check)'
            elif status == 2:
                reason = 'closed loan still carries principal in GL (e.g. foreclosure discount, missing posting)'
            else:
                reason = 'active loan: GL principal differs from principal remaining'
            if wrong_acct != 0:
                reason += f'; {wrong_acct} posted to {other_code} instead of {code}'
            out.append({
                'loan_id': ln['id'], 'loan_type': ln['loan_type'], 'status': status,
                'gl_code': code, 'expected_principal': expected,
                'gl_principal': gl + wrong_acct, 'difference': diff, 'reason': reason,
            })
    orphan = [{'loan_id': lid, 'gl_code': code, 'gl_principal': amt}
              for (lid, code), amt in by_loan.items() if (lid, code) not in seen and amt != 0]
    return out, unattributed, orphan


def check_writeoffs(loans, bad_debt_lines):
    """Written-off loans: bad-debt expense actually posted (5202 under WO<id>)
    vs the principal that was really lost. The excess is unearned interest
    that was charged to bad debts (the old write-off logic)."""
    posted = defaultdict(lambda: ZERO)
    for l in bad_debt_lines:
        ref = str(l['reference'] or '').strip().upper()
        if ref.startswith('WO') and ref[2:].isdigit():
            posted[int(ref[2:])] += D(l['debit']) - D(l['credit'])
    out = []
    for ln in loans:
        if int(ln['status'] or 0) != 3:
            continue
        wo = D(ln.get('write_off_amount'))
        principal = loan_principal_remaining(dict(ln, outstanding=wo))
        gl = posted.get(ln['id'], ZERO)
        out.append({
            'loan_id': ln['id'], 'write_off_date': ln.get('write_off_date'),
            'written_off_amount': wo, 'principal_part': principal,
            'bad_debt_posted': gl,
            'interest_part_wrongly_expensed': (gl - principal).quantize(CENT),
        })
    return out


def check_savings_postings(sav_txns, sav_gl_lines, tol=CENT):
    """Per savings account and date: sub-ledger movement vs GL movement booked under
    reference SAV<id>. Catches postings dropped by the old duplicate check or by a
    failed/skipped _auto_post.  Transactions that are loan offsets (posted under the
    loan's reference) are excluded, so this list is a list of *candidates*."""
    sub = defaultdict(lambda: ZERO)
    cnt = defaultdict(int)
    for t in sav_txns:
        desc = str(t.get('description') or '').lower()
        if 'offset' in desc or 'foreclos' in desc:
            continue
        key = (t['account_id'], str(t['trans_date'])[:10])
        sub[key] += D(t['credit']) - D(t['debit'])
        cnt[key] += 1
    gl = defaultdict(lambda: ZERO)
    for l in sav_gl_lines:
        sid = parse_savings_ref(l['reference'])
        if sid is None:
            continue
        key = (sid, str(l['entry_date'])[:10])
        gl[key] += D(l['credit']) - D(l['debit'])   # liability: credit increases
    out = []
    for key in sorted(set(sub) | set(gl), key=lambda k: (k[0], k[1])):
        diff = (sub.get(key, ZERO) - gl.get(key, ZERO)).quantize(CENT)
        if abs(diff) > tol:
            out.append({'account_id': key[0], 'date': key[1],
                        'subledger_movement': sub.get(key, ZERO),
                        'gl_movement': gl.get(key, ZERO), 'difference': diff,
                        'subledger_txn_count': cnt.get(key, 0)})
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Database access (SELECT only)
# ─────────────────────────────────────────────────────────────────────────────

class Reader:
    def __init__(self, conn, company_id=None):
        self.conn = conn
        self.company_id = company_id
        self._cols = {}

    def q(self, sql, params=()):
        cur = self.conn.cursor()
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def has_col(self, table, col):
        key = (table, col)
        if key not in self._cols:
            r = self.q("SELECT COUNT(*) AS n FROM sys.columns WHERE object_id=OBJECT_ID(?) AND name=?", (table, col))
            self._cols[key] = bool(r and r[0]['n'])
        return self._cols[key]

    def has_table(self, table):
        r = self.q("SELECT COUNT(*) AS n FROM sys.tables WHERE name=?", (table,))
        return bool(r and r[0]['n'])

    def tenant(self, table, alias):
        if self.company_id is not None and self.has_col(table, 'company_id'):
            return f" AND {alias}.company_id = {int(self.company_id)}"
        return ''

    def savings(self):
        return self.q(f"""
            SELECT sa.id, sa.member_id, sa.balance, sa.status,
                   CASE WHEN p.type='SECURITY' THEN 1 ELSE 0 END AS is_security
            FROM savings_accounts sa JOIN programs p ON p.id=sa.program_id
            WHERE 1=1 {self.tenant('savings_accounts', 'sa')}
        """)

    def savings_txn_totals(self):
        r = self.q(f"""
            SELECT st.account_id, SUM(st.credit - st.debit) AS total
            FROM savings_transactions st WHERE 1=1 {self.tenant('savings_transactions', 'st')}
            GROUP BY st.account_id
        """)
        return {x['account_id']: x['total'] for x in r}

    def savings_txns(self):
        return self.q(f"""
            SELECT st.account_id, st.trans_date, st.debit, st.credit, st.description
            FROM savings_transactions st WHERE 1=1 {self.tenant('savings_transactions', 'st')}
        """)

    def loans(self):
        extra = ', la.write_off_amount, la.write_off_date' if self.has_col('loan_accounts', 'write_off_amount') else ''
        ltype = 'la.loan_type' if self.has_col('loan_accounts', 'loan_type') else "'GROUP' AS loan_type"
        return self.q(f"""
            SELECT la.id, la.status, la.outstanding, la.disbursed_amount, la.interest_rate,
                   la.service_charge,
                   {ltype} {extra}
            FROM loan_accounts la WHERE 1=1 {self.tenant('loan_accounts', 'la')}
        """)

    def schedule_remaining(self):
        r = self.q(f"""
            SELECT ls.loan_id, SUM(ls.installment_amount - ls.paid_amount) AS unpaid
            FROM loan_schedule ls WHERE 1=1 {self.tenant('loan_schedule', 'ls')}
            GROUP BY ls.loan_id
        """)
        return {x['loan_id']: x['unpaid'] for x in r}

    def group_fund_total(self):
        if not self.has_table('group_fund_transactions'):
            return None
        r = self.q(f"SELECT ISNULL(SUM(g.amount),0) AS t FROM group_fund_transactions g WHERE 1=1 {self.tenant('group_fund_transactions', 'g')}")
        return r[0]['t'] if r else None

    def gl_lines(self, codes=None):
        where = ''
        params = ()
        if codes:
            where = ' AND ga.code IN (' + ','.join('?' * len(codes)) + ')'
            params = tuple(codes)
        return self.q(f"""
            SELECT jl.entry_id, ga.code, jl.debit, jl.credit, je.reference, je.entry_date
            FROM journal_lines jl
            JOIN journal_entries je ON je.id = jl.entry_id
            JOIN gl_accounts ga ON ga.id = jl.account_id
            WHERE 1=1 {self.tenant('journal_entries', 'je')} {where}
        """, params)

    def gl_accounts(self):
        return self.q("SELECT code, name, is_active FROM gl_accounts")

    def entries(self):
        return self.q(f"""
            SELECT je.id, je.entry_date, je.reference, je.description
            FROM journal_entries je WHERE 1=1 {self.tenant('journal_entries', 'je')}
        """)


def write_csv(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        if not data:
            f.write('No differences found\n')
            return
        w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
        w.writeheader()
        for r in data:
            w.writerow({k: ('' if v is None else v) for k, v in r.items()})


def run(reader: Reader, out_dir: Path) -> int:
    print('Loading data (read-only)...')
    savings = reader.savings()
    loans = reader.loans()
    all_lines = reader.gl_lines()
    entries = reader.entries()
    lines_by_entry = defaultdict(list)
    for l in all_lines:
        lines_by_entry[l['entry_id']].append(l)

    results = {}
    results['0_required_gl_accounts'] = check_required_accounts(reader.gl_accounts())
    results['1_control_totals'] = check_control_totals(savings, loans, reader.group_fund_total(), all_lines)
    results['2_unbalanced_journals'] = check_unbalanced_entries(entries, lines_by_entry)
    results['3_savings_internal'] = check_savings_internal(savings, reader.savings_txn_totals())
    results['4_loan_internal'] = check_loan_internal(loans, reader.schedule_remaining())
    loan_lines = [l for l in all_lines if l['code'] in (GROUP_LOAN_GL, INDIV_LOAN_GL)]
    per_loan, unattributed, orphan = check_loan_gl(loans, loan_lines)
    results['5_loan_gl_principal'] = per_loan
    results['5b_loan_gl_orphans'] = orphan
    bd_lines = [l for l in all_lines if l['code'] == BAD_DEBT_GL]
    results['6_writeoff_overstatement'] = [r for r in check_writeoffs(loans, bd_lines)
                                           if r['interest_part_wrongly_expensed'] != 0]
    sav_lines = [l for l in all_lines if l['code'] in (SAVINGS_GL, SECURITY_GL)]
    results['7_savings_missing_gl_postings'] = check_savings_postings(reader.savings_txns(), sav_lines)

    for name, data in results.items():
        write_csv(out_dir / f'{name}.csv', data)

    # ── Summary ──────────────────────────────────────────────────────────────
    lines = []
    lines.append(f'Ledger reconciliation - {datetime.now():%Y-%m-%d %H:%M}')
    lines.append('=' * 72)
    lines.append(f'Records examined: {len(savings)} savings/security accounts, {len(loans)} loans '
                 f'({sum(1 for l in loans if int(l["status"] or 0) == 1)} active), '
                 f'{len(entries)} journal entries, {len(all_lines)} journal lines')
    if not savings and not loans and not entries:
        lines.append('NOTE: this database has no accounts, loans or journals yet - '
                     'an all-OK result here says nothing about live data.')
    lines.append('')
    lines.append('CONTROL TOTALS (sub-ledger vs general ledger)')
    for r in results['1_control_totals']:
        lines.append(f"  {r['status']:<9}{r['control']:<42}{r['gl_code']:>6}"
                     f"  sub {r['subledger_total']:>14,.2f}  GL {r['gl_balance']:>14,.2f}  diff {r['difference']:>12,.2f}")
    lines.append('')
    wo_total = sum((r['interest_part_wrongly_expensed'] for r in results['6_writeoff_overstatement']), ZERO)
    counts = [
        ('Required GL accounts missing or inactive', len(results['0_required_gl_accounts'])),
        ('Unbalanced journal entries', len(results['2_unbalanced_journals'])),
        ('Savings accounts: balance != transactions or negative', len(results['3_savings_internal'])),
        ('Active loans: outstanding != unpaid schedule', len(results['4_loan_internal'])),
        ('Loans whose GL principal is wrong', len(results['5_loan_gl_principal'])),
        ('GL loan postings for unknown loan IDs', len(results['5b_loan_gl_orphans'])),
        ('Written-off loans with interest charged to bad debts', len(results['6_writeoff_overstatement'])),
        ('Savings account-days with sub-ledger/GL mismatch', len(results['7_savings_missing_gl_postings'])),
    ]
    for label, n in counts:
        lines.append(f"  {'OK ' if n == 0 else '!! '}{label:<58}{n:>6}")
    lines.append(f"  GL loan-account amount with no loan reference (imports, manual journals): {unattributed:,.2f}")
    lines.append(f"  Interest wrongly charged to bad debts (5202) on write-offs:             {wo_total:,.2f}")
    lines.append('')
    lines.append(f'Detail CSVs written to: {out_dir}')
    summary = '\n'.join(lines)
    print(summary)
    (out_dir / 'SUMMARY.txt').write_text(summary, encoding='utf-8')

    problems = any(r['status'] != 'OK' for r in results['1_control_totals'] if 'informational' not in r['control']) \
        or any(n for _, n in counts)
    return 1 if problems else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='Read-only sub-ledger vs GL reconciliation.')
    ap.add_argument('--env', help='Company .env file (e.g. companies\\lendme\\.env)')
    ap.add_argument('--company-id', type=int, default=None,
                    help='Only needed when several companies share one database')
    ap.add_argument('--out', default=None, help='Output folder for CSVs')
    args = ap.parse_args(argv)

    if args.env:
        os.environ['MFI_ENV_FILE'] = str(Path(args.env).resolve())
    import pyodbc  # noqa: E402
    from config import Config  # noqa: E402  (reads MFI_ENV_FILE)

    out_dir = Path(args.out) if args.out else APP_DIR / 'reports' / f"reconcile_{Config.DB_DATABASE}_{datetime.now():%Y%m%d_%H%M}"
    print(f'Database: {Config.DB_DATABASE} on {Config.DB_SERVER}')
    conn = pyodbc.connect(Config.DB_CONNECTION_STRING, timeout=30, autocommit=True, readonly=True)
    try:
        return run(Reader(conn, args.company_id), out_dir)
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
