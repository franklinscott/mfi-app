from app import app, row, rows, scalar, log_action, login_required, manager_required, accountant_required, MONTHS
from flask import render_template, request, Response
from datetime import date, timedelta
from calendar import monthrange
from collections import defaultdict
import io


def _pdf_response(filename, title, headers, data_rows, col_widths=None):
    """Return a Flask Response with a reportlab PDF table."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4),
                            leftMargin=1.5*cm, rightMargin=1.5*cm,
                            topMargin=1.5*cm, bottomMargin=1.5*cm)
    styles = getSampleStyleSheet()
    page_w = landscape(A4)[0] - 3*cm
    if col_widths is None:
        col_widths = [page_w / len(headers)] * len(headers)

    table_data = [headers] + [[str(v) if v is not None else '' for v in r] for r in data_rows]
    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND',     (0, 0), (-1, 0),  colors.HexColor('#1F3864')),
        ('TEXTCOLOR',      (0, 0), (-1, 0),  colors.white),
        ('FONTNAME',       (0, 0), (-1, 0),  'Helvetica-Bold'),
        ('FONTSIZE',       (0, 0), (-1, 0),  8),
        ('FONTSIZE',       (0, 1), (-1, -1), 7),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F0F2F5')]),
        ('GRID',           (0, 0), (-1, -1), 0.25, colors.HexColor('#CCCCCC')),
        ('VALIGN',         (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING',     (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING',  (0, 0), (-1, -1), 3),
    ]))
    elems = [Paragraph(title, styles['Title']), Spacer(1, 0.4*cm), t]
    doc.build(elems)
    buf.seek(0)
    return Response(buf.read(), mimetype='application/pdf',
                    headers={'Content-Disposition': f'inline; filename="{filename}"'})


def _xlsx_response(filename, headers, data_rows, col_widths=None):
    """Return a Flask Response with an openpyxl workbook as .xlsx attachment."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    hdr_fill = PatternFill('solid', fgColor='1F3864')
    hdr_font = Font(bold=True, color='FFFFFF')
    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal='center')
    for ri, row_data in enumerate(data_rows, 2):
        for ci, val in enumerate(row_data, 1):
            ws.cell(row=ri, column=ci, value=val)
    if col_widths:
        for ci, w in enumerate(col_widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=ci).column_letter].width = w
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return Response(
        buf.read(),
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )


@app.route('/reports')
@login_required
def reports():
    return render_template('reports.html')


@app.route('/reports/daily-collection')
@login_required
def report_daily_collection():
    rdate = request.args.get('date', date.today().isoformat())
    data  = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               s.installment_amount, s.paid_amount,
               s.installment_amount - s.paid_amount AS overdue,
               s.due_date, la.disbursed_amount, la.outstanding
        FROM loan_schedule s
        JOIN loan_accounts la ON la.id=s.loan_id
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE s.due_date=?
        ORDER BY po.name, g.name, m.passbook_no
    """, (rdate,))
    total_inst = sum(float(r['installment_amount']) for r in data)
    total_paid = sum(float(r['paid_amount']) for r in data)
    fmt = request.args.get('fmt')
    hdrs = ['Group','Officer','Member','Passbook','Installment','Paid','Overdue','Outstanding']
    if fmt == 'xlsx':
        rows_xl = [[r['group_name'],r['officer_name'],r['member_name'],r['passbook_no'],
                    float(r['installment_amount']),float(r['paid_amount']),
                    float(r['overdue']),float(r['outstanding'])] for r in data]
        return _xlsx_response(f'daily_collection_{rdate}.xlsx', hdrs, rows_xl,
                              [20,20,25,10,14,14,14,14])
    if fmt == 'pdf':
        from reportlab.lib.units import cm
        rows_pdf = [[r['group_name'],r['officer_name'],r['member_name'],r['passbook_no'],
                     f"{float(r['installment_amount']):,.2f}",f"{float(r['paid_amount']):,.2f}",
                     f"{float(r['overdue']):,.2f}",f"{float(r['outstanding']):,.2f}"] for r in data]
        return _pdf_response(f'daily_collection_{rdate}.pdf',
                             f'Daily Collection Report — {rdate}', hdrs, rows_pdf,
                             [3.8*cm,3.8*cm,4.5*cm,2*cm,2.8*cm,2.8*cm,2.8*cm,2.8*cm])
    return render_template('report_daily_collection.html', data=data, rdate=rdate,
                           total_inst=total_inst, total_paid=total_paid)


@app.route('/reports/monthly-loan')
@login_required
def report_monthly_loan():
    month = int(request.args.get('month', date.today().month))
    year  = int(request.args.get('year',  date.today().year))
    data  = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               la.disbursed_amount, la.outstanding, la.overdue_amount,
               la.disbursed_date, la.status, p.name AS program_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p ON p.id=la.program_id
        WHERE MONTH(la.disbursed_date)=? AND YEAR(la.disbursed_date)=?
        ORDER BY po.name, g.name, m.passbook_no
    """, (month, year))
    return render_template('report_monthly_loan.html', data=data, month=month, year=year,
                           months=MONTHS, years=range(2020, date.today().year + 2))


@app.route('/reports/overdue')
@login_required
def report_overdue():
    as_of = request.args.get('date', date.today().isoformat())
    data  = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               la.disbursed_amount, la.outstanding, la.overdue_amount,
               la.disbursed_date, p.name AS program_name,
               DATEDIFF(day, MIN(s.due_date), ?) AS days_overdue
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p ON p.id=la.program_id
        JOIN loan_schedule s ON s.loan_id=la.id AND s.status!=1
        WHERE la.overdue_amount>0 AND la.status=1 AND s.due_date<=?
        GROUP BY g.name, po.name, m.name, m.passbook_no,
                 la.disbursed_amount, la.outstanding, la.overdue_amount,
                 la.disbursed_date, p.name
        ORDER BY days_overdue DESC, g.name, m.passbook_no
    """, (as_of, as_of))
    total_overdue = sum(float(r['overdue_amount']) for r in data)
    fmt = request.args.get('fmt')
    hdrs = ['Group','Officer','Member','Passbook','Program','Disbursed','Outstanding','Overdue','Days Overdue']
    if fmt == 'xlsx':
        rows_xl = [[r['group_name'],r['officer_name'],r['member_name'],r['passbook_no'],
                    r['program_name'],float(r['disbursed_amount']),float(r['outstanding']),
                    float(r['overdue_amount']),r['days_overdue']] for r in data]
        return _xlsx_response(f'overdue_{as_of}.xlsx', hdrs, rows_xl,
                              [20,20,25,10,18,14,14,14,12])
    if fmt == 'pdf':
        from reportlab.lib.units import cm
        rows_pdf = [[r['group_name'],r['officer_name'],r['member_name'],r['passbook_no'],
                     r['program_name'],f"{float(r['disbursed_amount']):,.2f}",
                     f"{float(r['outstanding']):,.2f}",f"{float(r['overdue_amount']):,.2f}",
                     str(r['days_overdue'])] for r in data]
        return _pdf_response(f'overdue_{as_of}.pdf',
                             f'Overdue Loans Report — As at {as_of}', hdrs, rows_pdf,
                             [3.2*cm,3.2*cm,3.8*cm,1.8*cm,3.2*cm,2.5*cm,2.5*cm,2.5*cm,2*cm])
    return render_template('report_overdue.html', data=data, as_of=as_of, total_overdue=total_overdue)


@app.route('/reports/member-admission')
@login_required
def report_member_admission():
    month = int(request.args.get('month', date.today().month))
    year  = int(request.args.get('year',  date.today().year))
    data  = rows("""
        SELECT m.*, g.name AS group_name, po.name AS officer_name
        FROM members m
        JOIN groups g ON g.id=m.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE MONTH(m.admission_date)=? AND YEAR(m.admission_date)=?
        ORDER BY po.name, g.name, m.passbook_no
    """, (month, year))
    return render_template('report_member_admission.html', data=data, month=month, year=year,
                           months=MONTHS, years=range(2020, date.today().year + 2))


@app.route('/reports/par')
@login_required
def report_par():
    as_of = request.args.get('date', date.today().isoformat())
    data  = rows("""
        SELECT la.id AS loan_id,
               m.name AS member_name, m.passbook_no,
               ISNULL(g.name, 'Individual') AS group_name,
               ISNULL(po.name, '—')         AS officer_name,
               la.disbursed_amount, la.outstanding, la.overdue_amount,
               p.name AS program_name,
               DATEDIFF(day, MIN(s.due_date), ?) AS days_overdue
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        LEFT JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p ON p.id=la.program_id
        JOIN loan_schedule s ON s.loan_id=la.id AND s.status!=1 AND s.due_date<=?
        WHERE la.status=1 AND la.overdue_amount>0
        GROUP BY la.id, m.name, m.passbook_no, g.name, po.name,
                 la.disbursed_amount, la.outstanding, la.overdue_amount, p.name
        ORDER BY days_overdue DESC
    """, (as_of, as_of))

    total_portfolio = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)
    buckets = [('PAR 1–30', 1, 30), ('PAR 31–60', 31, 60), ('PAR 61–90', 61, 90), ('PAR >90', 91, 99999)]
    par_summary = []
    for label, lo, hi in buckets:
        loans = [r for r in data if lo <= (r['days_overdue'] or 0) <= hi]
        amt   = sum(float(r['outstanding']) for r in loans)
        pct   = round(amt / total_portfolio * 100, 2) if total_portfolio else 0
        par_summary.append({'label': label, 'count': len(loans), 'amount': amt, 'pct': pct})

    return render_template('report_par.html', data=data, as_of=as_of,
                           total_portfolio=total_portfolio, par_summary=par_summary)


@app.route('/reports/cash-collection')
@login_required
def report_cash_collection():
    from collections import defaultdict
    q_from      = request.args.get('from', (date.today() - timedelta(days=30)).isoformat())
    q_to        = request.args.get('to',   date.today().isoformat())
    q_group     = request.args.get('group_id', type=int)
    groups_list = rows("SELECT id, name FROM groups WHERE status=1 ORDER BY name")

    gp_filter_loan = " AND la.group_id=?"  if q_group else ""
    gp_filter_sav  = " AND m.group_id=?"   if q_group else ""
    gp_filter_gf   = " AND gft.group_id=?" if q_group else ""
    gp_param       = [q_group] if q_group else []

    loan_rows = rows(f"""
        SELECT ISNULL(la.group_id,0) AS gid, ISNULL(g.name,'Individual') AS gname,
               CAST(lt.trans_date AS DATE) AS cdate, SUM(lt.credit) AS amt
        FROM loan_transactions lt
        JOIN loan_accounts la ON la.id=lt.loan_id
        LEFT JOIN groups g ON g.id=la.group_id
        WHERE lt.credit>0 AND lt.trans_date BETWEEN ? AND ?{gp_filter_loan}
        GROUP BY la.group_id, g.name, CAST(lt.trans_date AS DATE)
    """, [q_from, q_to] + gp_param)

    sav_rows = rows(f"""
        SELECT ISNULL(m.group_id,0) AS gid, ISNULL(g.name,'Individual') AS gname,
               CAST(st.trans_date AS DATE) AS cdate, SUM(st.credit) AS amt
        FROM savings_transactions st
        JOIN savings_accounts sa ON sa.id=st.account_id
        JOIN members m ON m.id=sa.member_id
        LEFT JOIN groups g ON g.id=m.group_id
        WHERE st.credit>0 AND st.trans_date BETWEEN ? AND ?{gp_filter_sav}
        GROUP BY m.group_id, g.name, CAST(st.trans_date AS DATE)
    """, [q_from, q_to] + gp_param)

    gf_rows = rows(f"""
        SELECT gft.group_id AS gid, ISNULL(g.name,'Individual') AS gname,
               CAST(gft.trans_date AS DATE) AS cdate, SUM(gft.amount) AS amt
        FROM group_fund_transactions gft
        LEFT JOIN groups g ON g.id=gft.group_id
        WHERE gft.trans_date BETWEEN ? AND ?{gp_filter_gf}
        GROUP BY gft.group_id, g.name, CAST(gft.trans_date AS DATE)
    """, [q_from, q_to] + gp_param)

    combined = defaultdict(lambda: {'gname': '', 'loan': 0.0, 'savings': 0.0, 'gf': 0.0})
    for r in loan_rows:
        k = (r['gid'], str(r['cdate'])[:10])
        combined[k]['gname'] = r['gname']
        combined[k]['loan']  = float(r['amt'] or 0)
    for r in sav_rows:
        k = (r['gid'], str(r['cdate'])[:10])
        combined[k]['gname']   = combined[k]['gname'] or r['gname']
        combined[k]['savings'] = float(r['amt'] or 0)
    for r in gf_rows:
        k = (r['gid'], str(r['cdate'])[:10])
        combined[k]['gname'] = combined[k]['gname'] or r['gname']
        combined[k]['gf']    = float(r['amt'] or 0)

    summary = sorted([
        {'gid': k[0], 'gname': v['gname'], 'cdate': k[1],
         'loan': v['loan'], 'savings': v['savings'], 'gf': v['gf'],
         'total': v['loan'] + v['savings'] + v['gf']}
        for k, v in combined.items()
    ], key=lambda x: (x['cdate'], x['gname']), reverse=True)

    grand = {k: sum(r[k] for r in summary) for k in ('loan', 'savings', 'gf', 'total')}
    return render_template('report_cash_collection.html',
                           summary=summary, grand=grand,
                           q_from=q_from, q_to=q_to, q_group=q_group,
                           groups_list=groups_list)


@app.route('/reports/daily-profit')
@login_required
@accountant_required
def report_daily_profit():
    rdate = request.args.get('date', date.today().isoformat())

    income_rows = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(CASE WHEN je.entry_date=? AND ISNULL(je.reference,'') NOT LIKE '%YECLOSE-%' THEN jl.credit - jl.debit ELSE 0 END), 0) AS amount
        FROM gl_accounts a
        LEFT JOIN journal_lines jl ON jl.account_id=a.id
        LEFT JOIN journal_entries je ON je.id=jl.entry_id
        WHERE a.type='INCOME' AND a.is_active=1
        GROUP BY a.code, a.name
        ORDER BY a.code
    """, (rdate,))
    expense_rows = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(CASE WHEN je.entry_date=? AND ISNULL(je.reference,'') NOT LIKE '%YECLOSE-%' THEN jl.debit - jl.credit ELSE 0 END), 0) AS amount
        FROM gl_accounts a
        LEFT JOIN journal_lines jl ON jl.account_id=a.id
        LEFT JOIN journal_entries je ON je.id=jl.entry_id
        WHERE a.type='EXPENSE' AND a.is_active=1
        GROUP BY a.code, a.name
        ORDER BY a.code
    """, (rdate,))
    for r in income_rows:
        r['amount'] = float(r['amount'] or 0)
    for r in expense_rows:
        r['amount'] = float(r['amount'] or 0)

    posted_income = round(sum(r['amount'] for r in income_rows), 2)
    posted_expense = round(sum(r['amount'] for r in expense_rows), 2)
    posted_profit = round(posted_income - posted_expense, 2)

    fee_rows = rows("""
        SELECT fee_type, ISNULL(SUM(amount), 0) AS amount
        FROM fee_transactions
        WHERE trans_date=?
        GROUP BY fee_type
        ORDER BY fee_type
    """, (rdate,))
    for r in fee_rows:
        r['amount'] = float(r['amount'] or 0)

    interest_income = float(scalar("""
        SELECT ISNULL(SUM(
            CASE
              WHEN (ISNULL(la.disbursed_amount,0)
                    + CASE WHEN ISNULL(la.service_charge,0) > 0
                           THEN ISNULL(la.service_charge,0)
                           ELSE ISNULL(la.disbursed_amount,0) * ISNULL(la.interest_rate,0) / 100 END) = 0
              THEN 0
              ELSE lt.credit *
                   (CASE WHEN ISNULL(la.service_charge,0) > 0
                         THEN ISNULL(la.service_charge,0)
                         ELSE ISNULL(la.disbursed_amount,0) * ISNULL(la.interest_rate,0) / 100 END)
                   / (ISNULL(la.disbursed_amount,0)
                      + CASE WHEN ISNULL(la.service_charge,0) > 0
                             THEN ISNULL(la.service_charge,0)
                             ELSE ISNULL(la.disbursed_amount,0) * ISNULL(la.interest_rate,0) / 100 END)
            END
        ), 0)
        FROM loan_transactions lt
        JOIN loan_accounts la ON la.id=lt.loan_id
        WHERE lt.trans_date=? AND lt.credit>0
    """, (rdate,)) or 0)
    fee_income = round(sum(r['amount'] for r in fee_rows), 2)
    operational_income = round(interest_income + fee_income, 2)
    operational_profit = round(operational_income - posted_expense, 2)

    cash = {
        'loan_repayment': float(scalar("SELECT ISNULL(SUM(credit),0) FROM loan_transactions WHERE trans_date=? AND credit>0", (rdate,)) or 0),
        'loan_disbursed': float(scalar("SELECT ISNULL(SUM(debit),0) FROM loan_transactions WHERE trans_date=? AND debit>0", (rdate,)) or 0),
        'savings_deposit': float(scalar("SELECT ISNULL(SUM(credit),0) FROM savings_transactions WHERE trans_date=? AND credit>0", (rdate,)) or 0),
        'savings_withdrawal': float(scalar("SELECT ISNULL(SUM(debit),0) FROM savings_transactions WHERE trans_date=? AND debit>0", (rdate,)) or 0),
        'group_fund': float(scalar("SELECT ISNULL(SUM(amount),0) FROM group_fund_transactions WHERE trans_date=?", (rdate,)) or 0),
    }
    cash['net_cash_in'] = round(
        cash['loan_repayment'] + cash['savings_deposit'] + cash['group_fund']
        - cash['loan_disbursed'] - cash['savings_withdrawal'],
        2
    )

    loan_split_rows = rows("""
        SELECT ISNULL(la.loan_type, 'GROUP') AS loan_type,
               COUNT(DISTINCT lt.id) AS txn_count,
               ISNULL(SUM(lt.credit),0) AS collected,
               ISNULL(SUM(
                    CASE
                      WHEN (ISNULL(la.disbursed_amount,0)
                            + CASE WHEN ISNULL(la.service_charge,0) > 0
                                   THEN ISNULL(la.service_charge,0)
                                   ELSE ISNULL(la.disbursed_amount,0) * ISNULL(la.interest_rate,0) / 100 END) = 0
                      THEN 0
                      ELSE lt.credit *
                           (CASE WHEN ISNULL(la.service_charge,0) > 0
                                 THEN ISNULL(la.service_charge,0)
                                 ELSE ISNULL(la.disbursed_amount,0) * ISNULL(la.interest_rate,0) / 100 END)
                           / (ISNULL(la.disbursed_amount,0)
                              + CASE WHEN ISNULL(la.service_charge,0) > 0
                                     THEN ISNULL(la.service_charge,0)
                                     ELSE ISNULL(la.disbursed_amount,0) * ISNULL(la.interest_rate,0) / 100 END)
                    END), 0) AS interest_part
        FROM loan_transactions lt
        JOIN loan_accounts la ON la.id=lt.loan_id
        WHERE lt.trans_date=? AND lt.credit>0
        GROUP BY ISNULL(la.loan_type, 'GROUP')
    """, (rdate,))
    for r in loan_split_rows:
        r['collected'] = float(r['collected'] or 0)
        r['interest_part'] = float(r['interest_part'] or 0)
        r['principal_part'] = round(r['collected'] - r['interest_part'], 2)

    return render_template('report_daily_profit.html',
                           rdate=rdate,
                           income_rows=income_rows,
                           expense_rows=expense_rows,
                           fee_rows=fee_rows,
                           loan_split_rows=loan_split_rows,
                           posted_income=posted_income,
                           posted_expense=posted_expense,
                           posted_profit=posted_profit,
                           interest_income=round(interest_income, 2),
                           fee_income=fee_income,
                           operational_income=operational_income,
                           operational_profit=operational_profit,
                           cash=cash)


@app.route('/reports/transaction-summary')
@login_required
def report_transaction_summary():
    rdate = request.args.get('date', date.today().isoformat())

    # Loan disbursements
    disbursements = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               p.name AS program_name,
               la.disbursed_amount AS amount,
               la.disbursement_method, la.cheque_number,
               be.name AS bank_name
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p ON p.id=la.program_id
        LEFT JOIN business_entities be ON be.id=la.bank_entity_id
        WHERE CAST(la.disbursed_date AS DATE)=?
        ORDER BY po.name, g.name, m.passbook_no
    """, (rdate,))

    # Loan repayments
    repayments = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               p.name AS program_name,
               SUM(lt.credit) AS amount
        FROM loan_transactions lt
        JOIN loan_accounts la ON la.id=lt.loan_id
        JOIN members m ON m.id=la.member_id
        JOIN groups g ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p ON p.id=la.program_id
        WHERE lt.credit>0 AND CAST(lt.trans_date AS DATE)=?
        GROUP BY g.name, po.name, m.name, m.passbook_no, p.name
        ORDER BY po.name, g.name, m.passbook_no
    """, (rdate,))

    # Savings deposits
    sav_deposits = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               p.name AS account_type,
               SUM(st.credit) AS amount
        FROM savings_transactions st
        JOIN savings_accounts sa ON sa.id=st.account_id
        JOIN programs p ON p.id=sa.program_id
        JOIN members m ON m.id=sa.member_id
        JOIN groups g ON g.id=m.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE st.credit>0 AND CAST(st.trans_date AS DATE)=?
        GROUP BY g.name, po.name, m.name, m.passbook_no, p.name
        ORDER BY po.name, g.name, m.passbook_no
    """, (rdate,))

    # Savings withdrawals
    sav_withdrawals = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               p.name AS account_type,
               SUM(st.debit) AS amount
        FROM savings_transactions st
        JOIN savings_accounts sa ON sa.id=st.account_id
        JOIN programs p ON p.id=sa.program_id
        JOIN members m ON m.id=sa.member_id
        JOIN groups g ON g.id=m.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        WHERE st.debit>0 AND CAST(st.trans_date AS DATE)=?
        GROUP BY g.name, po.name, m.name, m.passbook_no, p.name
        ORDER BY po.name, g.name, m.passbook_no
    """, (rdate,))

    totals = {
        'disbursements': sum(float(r['amount']) for r in disbursements),
        'repayments':    sum(float(r['amount']) for r in repayments),
        'sav_deposits':  sum(float(r['amount']) for r in sav_deposits),
        'sav_withdrawals': sum(float(r['amount']) for r in sav_withdrawals),
    }
    totals['net_cash_in'] = totals['repayments'] + totals['sav_deposits'] - totals['sav_withdrawals'] - totals['disbursements']

    if request.args.get('fmt') == 'xlsx':
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook()

        def _sheet(ws, title, hdrs, data_rows):
            ws.title = title
            hf = PatternFill('solid', fgColor='1F3864')
            ff = Font(bold=True, color='FFFFFF')
            for ci, h in enumerate(hdrs, 1):
                c = ws.cell(row=1, column=ci, value=h); c.fill = hf; c.font = ff
            for ri, r in enumerate(data_rows, 2):
                for ci, v in enumerate(r, 1):
                    ws.cell(row=ri, column=ci, value=v)

        _sheet(wb.active, 'Disbursements',
               ['Group','Officer','Member','Passbook','Program','Amount'],
               [[r['group_name'],r['officer_name'],r['member_name'],r['passbook_no'],
                 r['program_name'],float(r['amount'])] for r in disbursements])
        for title, dataset, hdrs in [
            ('Repayments', repayments,
             ['Group','Officer','Member','Passbook','Program','Amount']),
            ('Sav Deposits', sav_deposits,
             ['Group','Officer','Member','Passbook','Acct Type','Amount']),
            ('Sav Withdrawals', sav_withdrawals,
             ['Group','Officer','Member','Passbook','Acct Type','Amount']),
        ]:
            ws2 = wb.create_sheet(title)
            _sheet(ws2, title, hdrs,
                   [[r['group_name'],r['officer_name'],r['member_name'],r['passbook_no'],
                     r.get('program_name', r.get('account_type','')),float(r['amount'])]
                    for r in dataset])
        import io as _io; buf = _io.BytesIO(); wb.save(buf); buf.seek(0)
        return Response(buf.read(),
                        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition': f'attachment; filename="txn_summary_{rdate}.xlsx"'})

    return render_template('report_transaction_summary.html',
                           rdate=rdate,
                           disbursements=disbursements,
                           repayments=repayments,
                           sav_deposits=sav_deposits,
                           sav_withdrawals=sav_withdrawals,
                           totals=totals)


@app.route('/reports/master-roll')
@login_required
def report_master_roll():
    group_id    = request.args.get('group_id', type=int)
    rdate       = request.args.get('date', date.today().isoformat())
    groups_list = rows("SELECT id, name FROM groups WHERE status=1 ORDER BY name")

    # No date submitted yet — just show the filter form
    if not request.args.get('date'):
        return render_template('report_master_roll.html',
                               groups_list=groups_list, rdate=rdate,
                               grp=None, members_data=[], totals={})

    grp = row("""SELECT g.*, ISNULL(po.name,'—') AS officer_name
                 FROM groups g
                 LEFT JOIN program_officers po ON po.id=g.program_officer_id
                 WHERE g.id=?""", (group_id,)) if group_id else None

    filter_group = "AND la.group_id=?" if group_id else ""
    params = [rdate]
    if group_id:
        params.append(group_id)

    members_data = rows(f"""
        SELECT m.passbook_no, m.name AS member_name,
               m.photo, m.national_id,
               ISNULL(g.name, 'Individual') AS group_name,
               la.id AS loan_id, la.disbursed_amount, la.disbursed_date,
               la.disbursement_method, la.cheque_number, la.laf_number,
               be.name AS bank_name, la.status AS loan_status
        FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=m.group_id
        LEFT JOIN business_entities be ON be.id=la.bank_entity_id
        WHERE la.disbursed_date=? {filter_group}
        ORDER BY g.name, m.passbook_no
    """, params)

    totals = {
        'disbursed': sum(float(r['disbursed_amount'] or 0) for r in members_data),
    }

    if request.args.get('fmt') == 'xlsx':
        grp_name = grp['name'] if grp else 'All'
        hdrs = ['#', 'Passbook', 'Name', 'ID Number', 'Group',
                'Amount Disbursed', 'Disbursed Date', 'Cheque / Ref #', 'Received', 'Remarks']
        rows_xl = [[
            i + 1, r['passbook_no'], r['member_name'],
            r['national_id'] or '',
            r['group_name'],
            float(r['disbursed_amount'] or 0),
            str(r['disbursed_date'] or ''),
            r['cheque_number'] or '',
            '', ''
        ] for i, r in enumerate(members_data)]
        return _xlsx_response(
            f'master_roll_{grp_name}_{rdate}.xlsx', hdrs, rows_xl,
            [5, 10, 28, 18, 20, 16, 14, 18, 14, 22])

    return render_template('report_master_roll.html',
                           groups_list=groups_list, rdate=rdate,
                           grp=grp, members_data=members_data, totals=totals)


@app.route('/reports/top-sheet')
@login_required
def report_top_sheet():
    as_of       = request.args.get('as_of', date.today().isoformat())
    officer_id  = request.args.get('officer_id', type=int)
    officers    = rows("SELECT id, name FROM program_officers WHERE is_active=1 ORDER BY name")

    where = "AND g.program_officer_id=?" if officer_id else ""
    params = [officer_id] if officer_id else []

    group_rows = rows(f"""
        SELECT g.id, g.name AS group_name,
               ISNULL(po.name, '—') AS officer_name,
               g.meeting_day,
               (SELECT COUNT(*) FROM members m
                WHERE m.group_id=g.id AND m.status=1)                           AS member_count,
               ISNULL((SELECT COUNT(*) FROM loan_accounts la
                WHERE la.group_id=g.id AND la.status=1), 0)                     AS active_loans,
               ISNULL((SELECT SUM(la.disbursed_amount) FROM loan_accounts la
                WHERE la.group_id=g.id AND la.status=1), 0)                     AS total_disbursed,
               ISNULL((SELECT SUM(la.outstanding) FROM loan_accounts la
                WHERE la.group_id=g.id AND la.status=1), 0)                     AS total_outstanding,
               ISNULL((SELECT SUM(la.overdue_amount) FROM loan_accounts la
                WHERE la.group_id=g.id AND la.status=1), 0)                     AS total_overdue,
               ISNULL((SELECT SUM(sa.balance) FROM savings_accounts sa
                JOIN members mx ON mx.id=sa.member_id
                WHERE mx.group_id=g.id AND sa.status=1), 0)                     AS total_savings
        FROM groups g
        LEFT JOIN program_officers po ON po.id=g.program_officer_id
        WHERE g.status=1 {where}
        ORDER BY po.name, g.name
    """, params)

    DAYS = {1: 'Mon', 2: 'Tue', 3: 'Wed', 4: 'Thu', 5: 'Fri'}
    for r in group_rows:
        r['day_label'] = DAYS.get(r['meeting_day'], '?')

    totals = {k: sum(float(r[k]) for r in group_rows)
              for k in ('member_count', 'active_loans', 'total_disbursed',
                        'total_outstanding', 'total_overdue', 'total_savings')}

    if request.args.get('fmt') == 'xlsx':
        hdrs = ['Group', 'Officer', 'Day', 'Members', 'Active Loans',
                'Disbursed', 'Outstanding', 'Overdue', 'Savings']
        rows_xl = [[r['group_name'], r['officer_name'], r['day_label'],
                    r['member_count'], r['active_loans'],
                    float(r['total_disbursed']), float(r['total_outstanding']),
                    float(r['total_overdue']),   float(r['total_savings'])]
                   for r in group_rows]
        return _xlsx_response(f'top_sheet_{as_of}.xlsx', hdrs, rows_xl,
                              [24, 22, 6, 10, 12, 16, 16, 14, 14])

    return render_template('report_top_sheet.html',
                           group_rows=group_rows, totals=totals,
                           as_of=as_of, officers=officers, officer_id=officer_id)


@app.route('/reports/closed-loans')
@login_required
def report_closed_loans():
    date_from = request.args.get('from', date(date.today().year, 1, 1).isoformat())
    date_to   = request.args.get('to',   date.today().isoformat())

    data = rows("""
        SELECT g.name AS group_name, po.name AS officer_name,
               m.name AS member_name, m.passbook_no,
               p.name AS program_name, la.cycle,
               la.disbursed_date, la.disbursed_amount,
               ISNULL((SELECT SUM(lt.credit) FROM loan_transactions lt
                WHERE lt.loan_id=la.id AND lt.credit>0), 0) AS total_repaid,
               (SELECT MAX(CAST(lt.trans_date AS DATE)) FROM loan_transactions lt
                WHERE lt.loan_id=la.id AND lt.credit>0)     AS last_payment_date
        FROM loan_accounts la
        JOIN members m  ON m.id=la.member_id
        JOIN groups g   ON g.id=la.group_id
        JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p ON p.id=la.program_id
        WHERE la.status=2
          AND CAST(la.disbursed_date AS DATE) BETWEEN ? AND ?
        ORDER BY last_payment_date DESC, g.name, m.passbook_no
    """, (date_from, date_to))

    total_disbursed = sum(float(r['disbursed_amount']) for r in data)
    total_repaid    = sum(float(r['total_repaid'])     for r in data)

    if request.args.get('fmt') == 'xlsx':
        hdrs = ['Group', 'Officer', 'Member', 'Passbook', 'Program', 'Cycle',
                'Disbursed Date', 'Loan Amount', 'Total Repaid', 'Last Payment']
        rows_xl = [[r['group_name'], r['officer_name'], r['member_name'], r['passbook_no'],
                    r['program_name'], r['cycle'],
                    str(r['disbursed_date'])[:10],
                    float(r['disbursed_amount']), float(r['total_repaid']),
                    str(r['last_payment_date'])[:10] if r['last_payment_date'] else '']
                   for r in data]
        return _xlsx_response(f'closed_loans_{date_from}_{date_to}.xlsx', hdrs, rows_xl,
                              [20, 20, 25, 10, 18, 7, 14, 14, 14, 14])

    return render_template('report_closed_loans.html',
                           data=data, date_from=date_from, date_to=date_to,
                           total_disbursed=total_disbursed, total_repaid=total_repaid)


@app.route('/reports/mcag')
@login_required
def report_mcag():
    _MONTH_NAMES = ['January','February','March','April','May','June',
                    'July','August','September','October','November','December']
    today   = date.today()
    cur_q   = (today.month - 1) // 3 + 1
    quarter = int(request.args.get('quarter', cur_q))
    year    = int(request.args.get('year', today.year))
    qsm     = (quarter - 1) * 3 + 1          # quarter start month (1-based)
    d_from  = date(year, qsm, 1)
    _, last = monthrange(year, qsm + 2)
    d_to    = date(year, qsm + 2, last)
    fr, to, as_of = d_from.isoformat(), d_to.isoformat(), d_to.isoformat()
    quarter_label = f'Q{quarter} {year}'
    period_label  = f'{_MONTH_NAMES[qsm-1]} – {_MONTH_NAMES[qsm+1]}, {year}'

    # ── 3. PORTFOLIO ACTIVITY, QUALITY AND AGING ──────────────────────────
    # 3.1 Loans disbursed in quarter
    disb_count  = int(scalar(
        "SELECT COUNT(*) FROM loan_accounts WHERE disbursed_date BETWEEN ? AND ?", (fr, to)) or 0)
    disb_amount = float(scalar(
        "SELECT ISNULL(SUM(disbursed_amount),0) FROM loan_accounts WHERE disbursed_date BETWEEN ? AND ?",
        (fr, to)) or 0)

    # 3.2 Loans outstanding (active)
    loans_out_count  = int(scalar("SELECT COUNT(*) FROM loan_accounts WHERE status=1") or 0)
    glp = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)

    # 3.3 Loans written off (accumulated total)
    written_off_count  = int(scalar("SELECT COUNT(*) FROM loan_accounts WHERE status=3") or 0)
    written_off_amount = float(scalar(
        "SELECT ISNULL(SUM(disbursed_amount),0) FROM loan_accounts WHERE status=3") or 0)

    # 3.4 Top 10 largest loans
    top10_rows   = rows("SELECT TOP 10 outstanding FROM loan_accounts WHERE status=1 ORDER BY outstanding DESC")
    top10_count  = len(top10_rows)
    top10_amount = sum(float(r['outstanding']) for r in top10_rows)

    # Aging — include all active loans; current = overdue_amount=0
    aging_data = rows("""
        SELECT la.id, la.outstanding,
               CASE WHEN la.overdue_amount = 0 THEN 0
                    WHEN sub.days_ov IS NULL    THEN 0
                    ELSE sub.days_ov
               END AS days_overdue
        FROM loan_accounts la
        LEFT JOIN (
            SELECT s.loan_id,
                   DATEDIFF(day, MIN(s.due_date), ?) AS days_ov
            FROM loan_schedule s
            WHERE s.status != 1 AND s.due_date <= ?
            GROUP BY s.loan_id
        ) sub ON sub.loan_id = la.id
        WHERE la.status = 1
    """, (as_of, as_of))

    # MCAG 9 aging buckets with min provision rates
    _BUCKETS = [
        ('3.5',  'Current',      0,   0,   0.01),
        ('3.6',  '1–30 days',   1,   30,  0.05),
        ('3.7',  '31–60 days',  31,  60,  0.20),
        ('3.8',  '61–90 days',  61,  90,  0.40),
        ('3.9',  '91–120 days', 91,  120, 0.60),
        ('3.10', '121–150 days',121, 150, 0.80),
        ('3.11', '151–180 days',151, 180, 1.00),
        ('3.12', '181–365 days',181, 365, 1.00),
        ('3.13', '> 365 days',   366, 99999, 1.00),
    ]
    aging_summary = []
    for code, label, lo, hi, prate in _BUCKETS:
        if lo == 0:
            subset = [r for r in aging_data if int(r['days_overdue'] or 0) == 0]
        else:
            subset = [r for r in aging_data if lo <= int(r['days_overdue'] or 0) <= hi]
        amt      = sum(float(r['outstanding']) for r in subset)
        min_prov = round(amt * prate, 2)
        aging_summary.append({'code': code, 'label': label, 'count': len(subset),
                               'amount': amt, 'prov_rate': prate * 100, 'min_prov': min_prov})
    total_min_prov = sum(b['min_prov'] for b in aging_summary)

    # PAR1 and PAR30
    par1_list   = [r for r in aging_data if int(r['days_overdue'] or 0) >= 1]
    par1_count  = len(par1_list)
    par1_amt    = sum(float(r['outstanding']) for r in par1_list)
    par1_pct    = round(par1_amt / glp * 100, 4) if glp else 0.0

    par30_list  = [r for r in aging_data if int(r['days_overdue'] or 0) >= 30]
    par30_count = len(par30_list)
    par30_amt   = sum(float(r['outstanding']) for r in par30_list)
    par30_pct   = round(par30_amt / glp * 100, 4) if glp else 0.0

    # Repayment metrics
    amount_due = float(scalar(
        "SELECT ISNULL(SUM(installment_amount),0) FROM loan_schedule WHERE due_date BETWEEN ? AND ?",
        (fr, to)) or 0)
    repayments = float(scalar(
        "SELECT ISNULL(SUM(credit),0) FROM loan_transactions WHERE trans_date BETWEEN ? AND ?",
        (fr, to)) or 0)
    repayment_rate = round(repayments / amount_due * 100, 1) if amount_due else None

    avg_loan_disbursed   = disb_amount / disb_count if disb_count else 0.0
    avg_loan_outstanding = glp / loans_out_count if loans_out_count else 0.0

    # ── 4. SECTORAL BREAKDOWN ─────────────────────────────────────────────
    sector_rows = rows("""
        SELECT ISNULL(NULLIF(LTRIM(RTRIM(purpose)), ''), 'Others') AS sector,
               COUNT(*)                    AS cnt,
               ISNULL(SUM(outstanding), 0) AS amt
        FROM loan_accounts WHERE status = 1
        GROUP BY ISNULL(NULLIF(LTRIM(RTRIM(purpose)), ''), 'Others')
        ORDER BY amt DESC
    """)

    # ── 5. OUTREACH & SOCIAL PERFORMANCE ─────────────────────────────────
    new_clients        = int(scalar(
        "SELECT COUNT(*) FROM members WHERE admission_date BETWEEN ? AND ?", (fr, to)) or 0)
    new_female_clients = int(scalar(
        "SELECT COUNT(*) FROM members WHERE admission_date BETWEEN ? AND ? AND LOWER(sex)='female'",
        (fr, to)) or 0)
    new_borrowers        = disb_count
    new_female_borrowers = int(scalar("""
        SELECT COUNT(*) FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        WHERE la.disbursed_date BETWEEN ? AND ? AND LOWER(m.sex)='female'""", (fr, to)) or 0)

    # Active clients = members with at least one active loan
    active_clients = int(scalar("""
        SELECT COUNT(DISTINCT member_id) FROM loan_accounts WHERE status=1""") or 0)
    active_female_clients = int(scalar("""
        SELECT COUNT(DISTINCT la.member_id) FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        WHERE la.status=1 AND LOWER(m.sex)='female'""") or 0)

    active_borrowers       = loans_out_count
    active_female_borrowers = int(scalar("""
        SELECT COUNT(*) FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        WHERE la.status=1 AND LOWER(m.sex)='female'""") or 0)

    savings_balance   = float(scalar(
        "SELECT ISNULL(SUM(balance),0) FROM savings_accounts WHERE status=1") or 0)
    value_loans_women = float(scalar("""
        SELECT ISNULL(SUM(la.disbursed_amount),0) FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        WHERE la.disbursed_date BETWEEN ? AND ? AND LOWER(m.sex)='female'""", (fr, to)) or 0)

    # Youth (18–35) — outstanding active loans
    youth_count = int(scalar("""
        SELECT COUNT(*) FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        WHERE la.status=1 AND m.date_of_birth IS NOT NULL
          AND DATEDIFF(year, m.date_of_birth, GETDATE()) BETWEEN 18 AND 35""") or 0)
    youth_value = float(scalar("""
        SELECT ISNULL(SUM(la.outstanding),0) FROM loan_accounts la
        JOIN members m ON m.id=la.member_id
        WHERE la.status=1 AND m.date_of_birth IS NOT NULL
          AND DATEDIFF(year, m.date_of_birth, GETDATE()) BETWEEN 18 AND 35""") or 0)

    active_staff   = int(scalar("SELECT COUNT(*) FROM users WHERE is_active=1") or 0)
    loan_officers  = int(scalar("SELECT COUNT(*) FROM program_officers WHERE is_active=1") or 0)

    # ── KEY RATIOS ────────────────────────────────────────────────────────
    p1 = round(active_borrowers / loan_officers, 1)  if loan_officers  else None
    p2 = round(active_borrowers / active_staff,  1)  if active_staff   else None
    o6 = round(active_female_borrowers / active_borrowers * 100, 1) if active_borrowers else 0.0
    o9 = round(youth_value / glp * 100, 2) if glp else 0.0

    return render_template('report_mcag.html',
        quarter=quarter, year=year, quarter_label=quarter_label, period_label=period_label,
        years=range(2020, today.year + 2),
        d_from=fr, d_to=to, as_of=as_of,
        # 3.x Portfolio
        disb_count=disb_count, disb_amount=disb_amount,
        loans_out_count=loans_out_count, glp=glp,
        written_off_count=written_off_count, written_off_amount=written_off_amount,
        top10_count=top10_count, top10_amount=top10_amount,
        aging_summary=aging_summary, total_min_prov=total_min_prov,
        par1_count=par1_count, par1_amt=par1_amt, par1_pct=par1_pct,
        par30_count=par30_count, par30_amt=par30_amt, par30_pct=par30_pct,
        avg_loan_disbursed=avg_loan_disbursed, avg_loan_outstanding=avg_loan_outstanding,
        amount_due=amount_due, repayments=repayments, repayment_rate=repayment_rate,
        # 4.x Sectoral
        sector_rows=sector_rows,
        # 5.x Outreach
        new_clients=new_clients, new_female_clients=new_female_clients,
        new_borrowers=new_borrowers, new_female_borrowers=new_female_borrowers,
        active_clients=active_clients, active_female_clients=active_female_clients,
        active_borrowers=active_borrowers, active_female_borrowers=active_female_borrowers,
        savings_balance=savings_balance, value_loans_women=value_loans_women,
        youth_count=youth_count, youth_value=youth_value,
        active_staff=active_staff, loan_officers=loan_officers,
        # Ratios
        p1=p1, p2=p2, o6=o6, o9=o9,
    )


# ── Business Sustainability & Profitability ───────────────────────────────────

@app.route('/reports/sustainability')
@login_required
@manager_required
def report_sustainability():
    yr_start  = date(date.today().year, 1, 1).isoformat()
    from_date = request.args.get('from', yr_start)
    to_date   = request.args.get('to',   date.today().isoformat())

    revenue_rows = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.credit - jl.debit), 0) AS amount
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date BETWEEN ? AND ?
                AND ISNULL(je.reference,'') NOT LIKE 'YECLOSE-%'
                AND ISNULL(je.reference,'') NOT LIKE 'REV-YECLOSE-%')
            ON jl.account_id=a.id
        WHERE a.type='INCOME' AND a.is_active=1
        GROUP BY a.code, a.name ORDER BY a.code
    """, (from_date, to_date))

    expense_rows = rows("""
        SELECT a.code, a.name,
               ISNULL(SUM(jl.debit - jl.credit), 0) AS amount
        FROM gl_accounts a
        LEFT JOIN (journal_lines jl
            JOIN journal_entries je ON je.id=jl.entry_id
                AND je.entry_date BETWEEN ? AND ?
                AND ISNULL(je.reference,'') NOT LIKE 'YECLOSE-%'
                AND ISNULL(je.reference,'') NOT LIKE 'REV-YECLOSE-%')
            ON jl.account_id=a.id
        WHERE a.type='EXPENSE' AND a.is_active=1
        GROUP BY a.code, a.name ORDER BY a.code
    """, (from_date, to_date))

    for r in revenue_rows: r['amount'] = float(r['amount'] or 0)
    for r in expense_rows:  r['amount'] = float(r['amount'] or 0)

    total_revenue  = sum(r['amount'] for r in revenue_rows)
    total_expenses = sum(r['amount'] for r in expense_rows)
    net_income     = total_revenue - total_expenses

    glp             = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)
    active_borrowers= int(scalar("SELECT COUNT(*) FROM loan_accounts WHERE status=1") or 0)
    total_members   = int(scalar("SELECT COUNT(*) FROM members WHERE status=1") or 0)
    total_savings   = float(scalar("SELECT ISNULL(SUM(balance),0) FROM savings_accounts WHERE status=1") or 0)

    total_assets = float(scalar("""
        SELECT ISNULL(SUM(jl.debit - jl.credit), 0)
        FROM gl_accounts a
        JOIN journal_lines jl ON jl.account_id=a.id
        JOIN journal_entries je ON je.id=jl.entry_id AND je.entry_date <= ?
        WHERE a.type='ASSET'
    """, (to_date,)) or 0)

    total_equity = float(scalar("""
        SELECT ISNULL(SUM(jl.credit - jl.debit), 0)
        FROM gl_accounts a
        JOIN journal_lines jl ON jl.account_id=a.id
        JOIN journal_entries je ON je.id=jl.entry_id AND je.entry_date <= ?
        WHERE a.type='EQUITY'
    """, (to_date,)) or 0)

    par_30_portfolio = float(scalar("""
        SELECT ISNULL(SUM(la.outstanding), 0)
        FROM loan_accounts la
        WHERE la.status=1 AND EXISTS (
            SELECT 1 FROM loan_schedule s
            WHERE s.loan_id=la.id AND s.status!=1
              AND DATEDIFF(day, s.due_date, ?) > 30 AND s.due_date <= ?
        )
    """, (to_date, to_date)) or 0)

    interest_income = sum(r['amount'] for r in revenue_rows if r['code'] in ('4001','4002'))
    fee_income      = sum(r['amount'] for r in revenue_rows if r['code'] not in ('4001','4002'))
    fin_expense     = sum(r['amount'] for r in expense_rows if r['code'] in ('5001','5002'))
    op_expense      = total_expenses - fin_expense

    oss              = round(total_revenue / total_expenses * 100, 1)     if total_expenses  > 0 else None
    roa              = round(net_income    / total_assets  * 100, 2)      if total_assets    > 0 else None
    roe              = round(net_income    / total_equity  * 100, 2)      if total_equity    > 0 else None
    par_30_pct       = round(par_30_portfolio / glp        * 100, 2)      if glp             > 0 else 0.0
    yield_portfolio  = round(interest_income  / glp        * 100, 2)      if glp             > 0 else 0.0
    oer              = round(op_expense        / glp        * 100, 2)      if glp             > 0 else 0.0
    cost_per_borrower= round(total_expenses / active_borrowers, 2)         if active_borrowers> 0 else 0.0
    debt_to_equity   = round((total_assets - total_equity) / total_equity, 2) if total_equity > 0 else None

    ratios = dict(oss=oss, roa=roa, roe=roe, par_30_pct=par_30_pct,
                  yield_portfolio=yield_portfolio, oer=oer,
                  cost_per_borrower=cost_per_borrower, debt_to_equity=debt_to_equity,
                  glp=glp, active_borrowers=active_borrowers, total_members=total_members,
                  total_savings=total_savings, total_assets=total_assets,
                  total_equity=total_equity, interest_income=interest_income,
                  fee_income=fee_income, fin_expense=fin_expense, op_expense=op_expense)

    return render_template('report_sustainability.html',
                           revenue_rows=revenue_rows, expense_rows=expense_rows,
                           total_revenue=total_revenue, total_expenses=total_expenses,
                           net_income=net_income, ratios=ratios,
                           from_date=from_date, to_date=to_date)


# ── Asset & Liability Management ──────────────────────────────────────────────

@app.route('/reports/alm')
@login_required
@manager_required
def report_alm():
    as_of = request.args.get('date', date.today().isoformat())

    def _gl_balances(acct_type, sign='dr'):
        expr = 'SUM(jl.debit - jl.credit)' if sign == 'dr' else 'SUM(jl.credit - jl.debit)'
        return rows(f"""
            SELECT a.code, a.name, a.sort_order,
                   ISNULL({expr}, 0) AS balance
            FROM gl_accounts a
            LEFT JOIN (journal_lines jl
                JOIN journal_entries je ON je.id=jl.entry_id
                    AND je.entry_date <= ?)
                ON jl.account_id=a.id
            WHERE a.type=? AND a.is_active=1
            GROUP BY a.code, a.name, a.sort_order ORDER BY a.sort_order
        """, (as_of, acct_type))

    assets      = _gl_balances('ASSET',     'dr')
    liabilities = _gl_balances('LIABILITY', 'cr')
    equity_rows = _gl_balances('EQUITY',    'cr')

    for r in assets:      r['balance'] = float(r['balance'] or 0)
    for r in liabilities: r['balance'] = float(r['balance'] or 0)
    for r in equity_rows: r['balance'] = float(r['balance'] or 0)

    total_assets      = sum(r['balance'] for r in assets)
    total_liabilities = sum(r['balance'] for r in liabilities)
    total_equity_gl   = sum(r['balance'] for r in equity_rows)

    for r in assets:
        r['pct'] = round(r['balance'] / total_assets * 100, 1) if total_assets > 0 else 0
    for r in liabilities:
        r['pct'] = round(r['balance'] / total_liabilities * 100, 1) if total_liabilities > 0 else 0

    # Operational supplements (more reliable than GL when GL is partly populated)
    glp           = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)
    total_savings = float(scalar("SELECT ISNULL(SUM(balance),0) FROM savings_accounts WHERE status=1") or 0)

    cash_accts    = [r for r in assets if r['code'] in ('1001','1002','1003','1004')]
    liquid_assets = sum(r['balance'] for r in cash_accts)

    loan_to_deposit  = round(glp / total_savings * 100, 1)       if total_savings      > 0 else None
    capital_adequacy = round(total_equity_gl / total_assets * 100, 2) if total_assets > 0 else None
    liquidity_ratio  = round(liquid_assets / total_liabilities * 100, 2) if total_liabilities > 0 else None
    leverage         = round(total_liabilities / total_equity_gl, 2) if total_equity_gl > 0 else None

    ratios = dict(loan_to_deposit=loan_to_deposit, capital_adequacy=capital_adequacy,
                  liquidity_ratio=liquidity_ratio, leverage=leverage,
                  liquid_assets=liquid_assets, glp=glp, total_savings=total_savings)

    return render_template('report_alm.html',
                           assets=assets, liabilities=liabilities, equity_rows=equity_rows,
                           total_assets=total_assets, total_liabilities=total_liabilities,
                           total_equity=total_equity_gl, ratios=ratios, as_of=as_of)


# ── Loans in Arrears ──────────────────────────────────────────────────────────

@app.route('/reports/arrears')
@login_required
def report_arrears():
    as_of      = request.args.get('date', date.today().isoformat())
    officer_id = request.args.get('officer_id', type=int)
    min_days   = request.args.get('min_days', 1, type=int)

    oid_filter = "AND g.program_officer_id=?" if officer_id else ""
    params     = [as_of, as_of] + ([officer_id] if officer_id else [])

    data = rows(f"""
        SELECT m.name AS member_name, m.passbook_no,
               ISNULL(g.name,'Individual') AS group_name,
               ISNULL(po.name,'—')         AS officer_name,
               la.id AS loan_id, p.name AS program_name,
               la.disbursed_amount, la.outstanding,
               ISNULL(SUM(s.installment_amount - s.paid_amount), 0) AS arrears_amount,
               COUNT(s.id) AS installments_overdue,
               MIN(s.due_date)             AS oldest_due_date,
               DATEDIFF(day, MIN(s.due_date), ?) AS days_in_arrears
        FROM loan_accounts la
        JOIN members m    ON m.id=la.member_id
        LEFT JOIN groups  g  ON g.id=la.group_id
        LEFT JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p   ON p.id=la.program_id
        JOIN loan_schedule s ON s.loan_id=la.id
             AND s.status != 1 AND s.due_date <= ?
             AND (s.installment_amount - s.paid_amount) > 0
        WHERE la.status=1 {oid_filter}
        GROUP BY m.name, m.passbook_no, g.name, po.name,
                 la.id, p.name, la.disbursed_amount, la.outstanding
        HAVING DATEDIFF(day, MIN(s.due_date), ?) >= ?
        ORDER BY days_in_arrears DESC, po.name, g.name, m.passbook_no
    """, params + [as_of, min_days])

    for r in data:
        r['arrears_amount']     = float(r['arrears_amount'] or 0)
        r['outstanding']        = float(r['outstanding'] or 0)
        r['disbursed_amount']   = float(r['disbursed_amount'] or 0)
        r['days_in_arrears']    = int(r['days_in_arrears'] or 0)
        r['installments_overdue']= int(r['installments_overdue'] or 0)

    officers       = rows("SELECT id, name FROM program_officers WHERE status=1 ORDER BY name")
    total_arrears  = sum(r['arrears_amount'] for r in data)
    total_outstanding = sum(r['outstanding'] for r in data)
    glp            = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)
    arrears_rate   = round(total_arrears / glp * 100, 2) if glp > 0 else 0

    fmt = request.args.get('fmt')
    if fmt == 'xlsx':
        hdrs = ['Officer','Group','Member','Passbook','Program',
                'Disbursed','Outstanding','Arrears Amount',
                'Installments Overdue','Oldest Due Date','Days in Arrears']
        rows_xl = [[r['officer_name'],r['group_name'],r['member_name'],r['passbook_no'],
                    r['program_name'],r['disbursed_amount'],r['outstanding'],
                    r['arrears_amount'],r['installments_overdue'],
                    str(r['oldest_due_date'])[:10] if r['oldest_due_date'] else '',
                    r['days_in_arrears']] for r in data]
        return _xlsx_response(f'arrears_{as_of}.xlsx', hdrs, rows_xl,
                              [20,18,22,10,18,14,14,14,12,14,12])
    if fmt == 'pdf':
        from reportlab.lib.units import cm
        hdrs_p = ['Officer','Group','Member','Passbook','Outstanding','Arrears','Days']
        rows_p = [[r['officer_name'],r['group_name'],r['member_name'],r['passbook_no'],
                   f"{r['outstanding']:,.2f}",f"{r['arrears_amount']:,.2f}",
                   str(r['days_in_arrears'])] for r in data]
        return _pdf_response(f'arrears_{as_of}.pdf',
                             f'Loans in Arrears — As at {as_of}', hdrs_p, rows_p,
                             [3.5*cm,3.5*cm,4*cm,2*cm,3*cm,3*cm,2*cm])

    return render_template('report_arrears.html',
                           data=data, as_of=as_of, officers=officers,
                           officer_id=officer_id, min_days=min_days,
                           total_arrears=total_arrears,
                           total_outstanding=total_outstanding,
                           arrears_rate=arrears_rate, glp=glp)


# ── Aging Analysis ────────────────────────────────────────────────────────────

@app.route('/reports/aging')
@login_required
@manager_required
def report_aging():
    as_of = request.args.get('date', date.today().isoformat())

    overdue_loans = rows("""
        SELECT la.id AS loan_id, la.outstanding,
               m.name AS member_name, m.passbook_no,
               ISNULL(g.name,'Individual') AS group_name,
               ISNULL(po.name,'—')         AS officer_name,
               p.name AS program_name,
               DATEDIFF(day, MIN(s.due_date), ?) AS days_overdue
        FROM loan_accounts la
        JOIN members m   ON m.id=la.member_id
        LEFT JOIN groups g ON g.id=la.group_id
        LEFT JOIN program_officers po ON po.id=g.program_officer_id
        JOIN programs p  ON p.id=la.program_id
        JOIN loan_schedule s ON s.loan_id=la.id
             AND (s.installment_amount - s.paid_amount) > 0
             AND s.status != 1 AND s.due_date <= ?
        WHERE la.status=1
        GROUP BY la.id, la.outstanding, m.name, m.passbook_no,
                 g.name, po.name, p.name
    """, (as_of, as_of))

    performing_amt = float(scalar("""
        SELECT ISNULL(SUM(outstanding), 0) FROM loan_accounts
        WHERE status=1 AND id NOT IN (
            SELECT DISTINCT loan_id FROM loan_schedule
            WHERE (installment_amount - paid_amount) > 0
              AND status != 1 AND due_date <= ?
        )
    """, (as_of,)) or 0)

    performing_count = int(scalar("""
        SELECT COUNT(*) FROM loan_accounts
        WHERE status=1 AND id NOT IN (
            SELECT DISTINCT loan_id FROM loan_schedule
            WHERE (installment_amount - paid_amount) > 0
              AND status != 1 AND due_date <= ?
        )
    """, (as_of,)) or 0)

    for r in overdue_loans:
        r['outstanding']  = float(r['outstanding'] or 0)
        r['days_overdue'] = int(r['days_overdue'] or 0)

    total_portfolio = float(scalar("SELECT ISNULL(SUM(outstanding),0) FROM loan_accounts WHERE status=1") or 0)

    BUCKETS = [
        ('Performing',    None, None,  0.01),
        ('1 – 30 days',   1,    30,   0.10),
        ('31 – 60 days',  31,   60,   0.25),
        ('61 – 90 days',  61,   90,   0.50),
        ('91 – 180 days', 91,   180,  0.75),
        ('181 – 365 days',181,  365,  1.00),
        ('Over 365 days', 366,  99999,1.00),
    ]

    buckets = []
    for label, lo, hi, rate in BUCKETS:
        if lo is None:
            loans = []
            amt   = performing_amt
            count = performing_count
        else:
            loans = [r for r in overdue_loans if lo <= r['days_overdue'] <= hi]
            amt   = sum(r['outstanding'] for r in loans)
            count = len(loans)
        pct       = round(amt / total_portfolio * 100, 2) if total_portfolio > 0 else 0
        provision = round(amt * rate, 2)
        buckets.append(dict(label=label, lo=lo, hi=hi, rate=rate,
                            loans=loans, count=count, amount=amt,
                            pct=pct, provision=provision))

    total_provision = sum(b['provision'] for b in buckets)

    fmt = request.args.get('fmt')
    if fmt == 'xlsx':
        hdrs = ['Aging Bucket','No. of Loans','Portfolio (GHS)',
                '% of Total','Provision Rate %','Required Provision (GHS)']
        rows_xl  = [[b['label'], b['count'], round(b['amount'],2),
                     b['pct'], f"{b['rate']*100:.0f}%",
                     round(b['provision'],2)] for b in buckets]
        rows_xl.append(['TOTAL', sum(b['count'] for b in buckets),
                        round(total_portfolio,2), 100.0, '', round(total_provision,2)])
        return _xlsx_response(f'aging_analysis_{as_of}.xlsx', hdrs, rows_xl,
                              [22,14,20,14,16,24])

    return render_template('report_aging.html',
                           buckets=buckets, total_portfolio=total_portfolio,
                           total_provision=total_provision, as_of=as_of)


# ── Historic Call Over ────────────────────────────────────────────────────────

@app.route('/reports/callover')
@login_required
def report_callover():
    rdate        = request.args.get('date', date.today().isoformat())
    group_id     = request.args.get('group_id', type=int)
    groups_list  = rows("SELECT g.id, g.name, po.name AS officer_name "
                        "FROM groups g JOIN program_officers po ON po.id=g.program_officer_id "
                        "WHERE g.status=1 ORDER BY g.name")
    group        = None
    data         = []
    summary      = {}

    if group_id:
        group = row("""
            SELECT g.*, po.name AS officer_name
            FROM groups g
            JOIN program_officers po ON po.id=g.program_officer_id
            WHERE g.id=?
        """, (group_id,))

        data = rows("""
            SELECT m.name AS member_name, m.passbook_no,
                   la.id AS loan_id, la.outstanding,
                   ISNULL(s.installment_amount, 0) AS installment_due,
                   ISNULL(s.paid_amount, 0)        AS paid_amount,
                   ISNULL(s.installment_amount - s.paid_amount, 0) AS shortfall,
                   s.status AS sched_status, s.paid_date,
                   la.overdue_amount
            FROM members m
            JOIN loan_accounts la ON la.member_id=m.id
                 AND la.status=1 AND la.group_id=?
            LEFT JOIN loan_schedule s ON s.loan_id=la.id AND s.due_date=?
            WHERE m.group_id=? AND m.status=1
            ORDER BY m.passbook_no
        """, (group_id, rdate, group_id))

        for r in data:
            r['installment_due'] = float(r['installment_due'] or 0)
            r['paid_amount']     = float(r['paid_amount'] or 0)
            r['shortfall']       = float(r['shortfall'] or 0)
            r['outstanding']     = float(r['outstanding'] or 0)
            r['overdue_amount']  = float(r['overdue_amount'] or 0)
            st = r['sched_status']
            r['status_label'] = ('Paid' if st == 1 else
                                 'Partial' if r['paid_amount'] > 0 else
                                 'Missed' if r['installment_due'] > 0 else '—')
            r['status_class'] = ('success' if st == 1 else
                                 'warning'  if r['paid_amount'] > 0 else
                                 'danger'   if r['installment_due'] > 0 else 'secondary')

        total_due       = sum(r['installment_due'] for r in data)
        total_collected = sum(r['paid_amount']     for r in data)
        total_shortfall = total_due - total_collected
        collection_rate = round(total_collected / total_due * 100, 1) if total_due > 0 else 0
        n_paid    = sum(1 for r in data if r['sched_status'] == 1)
        n_partial = sum(1 for r in data if r['paid_amount'] > 0 and r['sched_status'] != 1 and r['installment_due'] > 0)
        n_missed  = sum(1 for r in data if r['installment_due'] > 0 and r['paid_amount'] == 0)
        summary   = dict(total_due=total_due, total_collected=total_collected,
                         total_shortfall=total_shortfall, collection_rate=collection_rate,
                         n_paid=n_paid, n_partial=n_partial, n_missed=n_missed,
                         total_members=len(data))

        fmt = request.args.get('fmt')
        if fmt == 'xlsx':
            hdrs = ['Passbook','Member','Loan #','Due Amount','Amount Paid',
                    'Shortfall','Status','Payment Date','Cumulative Overdue']
            rows_xl = [[r['passbook_no'],r['member_name'],r['loan_id'],
                        r['installment_due'],r['paid_amount'],r['shortfall'],
                        r['status_label'],
                        str(r['paid_date'])[:10] if r['paid_date'] else '',
                        r['overdue_amount']] for r in data]
            rows_xl.append(['','TOTAL','',total_due,total_collected,total_shortfall,
                            f'{collection_rate}%','',''])
            return _xlsx_response(
                f'callover_{group["name"]}_{rdate}.xlsx', hdrs, rows_xl,
                [10,25,10,16,16,16,12,14,18])

    return render_template('report_callover.html',
                           data=data, rdate=rdate, group_id=group_id,
                           group=group, groups_list=groups_list, summary=summary)
