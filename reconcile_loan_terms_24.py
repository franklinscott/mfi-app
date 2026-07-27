r"""Recalculate weekly loan schedules to 20% flat interest over 24 weeks.

Use this after importing legacy loans if their weekly installment was created from
26 or 46 weeks instead of the correct 24-week term.

Preview only:
    .\.venv\Scripts\python.exe reconcile_loan_terms_24.py

Apply changes:
    .\.venv\Scripts\python.exe reconcile_loan_terms_24.py --apply

Optional single loan:
    .\.venv\Scripts\python.exe reconcile_loan_terms_24.py --loan-id 123 --apply
"""
import argparse
from datetime import timedelta
from db import _open_connection


def as_float(v):
    return float(v or 0)


def fetch_all(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true', help='Write changes to the database')
    parser.add_argument('--rate', type=float, default=20.0, help='Flat interest rate percent')
    parser.add_argument('--weeks', type=int, default=24, help='Weekly installment count')
    parser.add_argument('--loan-id', type=int, default=None, help='Repair one loan only')
    args = parser.parse_args()

    conn = _open_connection()
    conn.autocommit = False
    cur = conn.cursor()
    where = ["ISNULL(repayment_frequency,'WEEKLY')='WEEKLY'"]
    params = []
    if args.loan_id:
        where.append('id=?')
        params.append(args.loan_id)
    else:
        where.append("""(
            total_installments<>?
            OR ABS(ISNULL(interest_rate,0)-?)>0.001
            OR ABS(ISNULL(installment_amount,0) - ROUND(ISNULL(disbursed_amount,0) * (1 + ? / 100.0) / ?, 2)) > 0.01
        )""")
        params.extend([args.weeks, args.rate, args.rate, args.weeks])
    cur.execute(f"""
        SELECT * FROM loan_accounts
        WHERE {' AND '.join(where)}
        ORDER BY id
    """, params)
    loans = fetch_all(cur)

    changed = 0
    total_old_due = total_new_due = 0.0
    for loan in loans:
        loan_id = loan['id']
        principal = as_float(loan['disbursed_amount'])
        total_due = round(principal * (1 + args.rate / 100.0), 2)
        inst = round(total_due / args.weeks, 2)
        cur.execute("SELECT ISNULL(SUM(credit),0) FROM loan_transactions WHERE loan_id=?", loan_id)
        paid_total = min(as_float(cur.fetchone()[0]), total_due)
        cur.execute("SELECT MIN(due_date) FROM loan_schedule WHERE loan_id=?", loan_id)
        first_due = cur.fetchone()[0]
        if not first_due:
            first_due = loan['disbursed_date'] + timedelta(weeks=1)
        old_due = as_float(loan['installment_amount']) * int(loan['total_installments'] or 0)
        total_old_due += old_due
        total_new_due += total_due
        outstanding = round(max(0.0, total_due - paid_total), 2)
        status = 2 if outstanding <= 0 else 1
        print(f"Loan {loan_id}: old {loan['total_installments']} x {as_float(loan['installment_amount']):,.2f} = {old_due:,.2f}; "
              f"new {args.weeks} x {inst:,.2f} = {total_due:,.2f}; paid {paid_total:,.2f}; outstanding {outstanding:,.2f}")
        changed += 1

        if not args.apply:
            continue

        cur.execute("DELETE FROM loan_schedule WHERE loan_id=?", loan_id)
        remaining_paid = paid_total
        due = first_due
        for n in range(1, args.weeks + 1):
            sched_amt = inst if n < args.weeks else round(total_due - inst * (args.weeks - 1), 2)
            paid = round(min(remaining_paid, sched_amt), 2)
            remaining_paid = round(max(0.0, remaining_paid - paid), 2)
            sched_status = 1 if paid >= sched_amt else (2 if paid > 0 else 0)
            paid_date = due if sched_status == 1 else None
            cur.execute("""
                INSERT INTO loan_schedule(loan_id,installment_no,due_date,installment_amount,paid_amount,status,paid_date)
                VALUES(?,?,?,?,?,?,?)
            """, loan_id, n, due, sched_amt, paid, sched_status, paid_date)
            due = due + timedelta(weeks=1)
        cur.execute("""
            UPDATE loan_accounts
            SET interest_rate=?, total_installments=?, installment_amount=?, outstanding=?, status=?, overdue_amount=(
                SELECT ISNULL(SUM(installment_amount-paid_amount),0)
                FROM loan_schedule
                WHERE loan_id=? AND due_date<GETDATE() AND status<>1
            )
            WHERE id=?
        """, args.rate, args.weeks, inst, outstanding, status, loan_id, loan_id)

    if args.apply:
        conn.commit()
        print(f"Applied repair to {changed} loan(s).")
    else:
        conn.rollback()
        print(f"Preview only. {changed} loan(s) would be repaired. Add --apply to write changes.")
    print(f"Old scheduled total: {total_old_due:,.2f}")
    print(f"New scheduled total: {total_new_due:,.2f}")
    conn.close()


if __name__ == '__main__':
    main()
