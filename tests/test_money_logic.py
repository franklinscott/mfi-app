from decimal import Decimal

from utils import split_flat_repayment, allocate_fifo_repayment, calculate_loan_metrics


def test_flat_20_percent_24_week_installment():
    metrics = calculate_loan_metrics(8000, 20, 24)
    assert metrics['total_due'] == Decimal('9600')
    assert metrics['total_interest'] == Decimal('1600')
    assert metrics['installment_amount'] == Decimal('400')


def test_repayment_split_flat_interest_partial_payment():
    split = split_flat_repayment(8000, 20, 400)
    assert split['principal'] == Decimal('333.33')
    assert split['interest'] == Decimal('66.67')


def test_repayment_split_flat_interest_full_payment():
    split = split_flat_repayment(8000, 20, 9600)
    assert split['principal'] == Decimal('8000.00')
    assert split['interest'] == Decimal('1600.00')


def test_fifo_repayment_fills_earliest_installments_first():
    schedule = [
        {'id': 1, 'installment_no': 1, 'installment_amount': 400, 'paid_amount': 100},
        {'id': 2, 'installment_no': 2, 'installment_amount': 400, 'paid_amount': 0},
        {'id': 3, 'installment_no': 3, 'installment_amount': 400, 'paid_amount': 0},
    ]
    allocations = allocate_fifo_repayment(schedule, 650)
    assert allocations == [
        {'id': 1, 'installment_no': 1, 'applied': Decimal('300.00'), 'new_paid': Decimal('400.00'), 'status': 1},
        {'id': 2, 'installment_no': 2, 'applied': Decimal('350.00'), 'new_paid': Decimal('350.00'), 'status': 2},
    ]


def test_fifo_repayment_ignores_fully_paid_rows():
    schedule = [
        {'id': 1, 'installment_no': 1, 'installment_amount': 400, 'paid_amount': 400},
        {'id': 2, 'installment_no': 2, 'installment_amount': 400, 'paid_amount': 0},
    ]
    allocations = allocate_fifo_repayment(schedule, 100)
    assert allocations == [
        {'id': 2, 'installment_no': 2, 'applied': Decimal('100.00'), 'new_paid': Decimal('100.00'), 'status': 2},
    ]
