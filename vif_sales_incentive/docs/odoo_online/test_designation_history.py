# -*- coding: utf-8 -*-
"""Offline check of the FTE averaging used by the designation history.

No Odoo needed:   python3 -I vif_sales_incentive/docs/odoo_online/test_designation_history.py
It pulls fte_avg / history_gap_days straight out of actions/sa_cascade_preview.py,
so it tests the code that is pasted into Odoo.
"""
import datetime
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'actions', 'sa_cascade_preview.py')).read()
code = (re.search(r'def fte_avg.*?\n\n\n(?=def history_gap_days)', src, re.S).group(0)
        + re.search(r'def history_gap_days.*?\n\n\n(?=def carry_forward)', src, re.S).group(0))
ns = {}
exec(code, ns)
D = datetime.date


class R(dict):
    __getattr__ = dict.__getitem__

    def __bool__(self):
        return True


TEAM = R(x_fte_individual=1.0, x_fte_branch=1.0)
LEAD = R(x_fte_individual=1.5, x_fte_branch=1.5)


def emp(hist, start=D(2025, 6, 12), end=False, cur=LEAD):
    return R(x_incentive_designation_id=cur, x_incentive_date_start=start,
             x_incentive_date_end=end, x_incentive_history_ids=hist)


def row(des, f, t=False):
    return R(x_designation_id=des, x_date_from=f, x_date_to=t)


def check(label, got, want):
    ok = abs(got - want) < 1e-9
    print('%-48s %s  (got %.4f, want %.4f)' % (label, 'OK  ' if ok else 'FAIL', got, want))
    assert ok, label


promoted = emp([row(TEAM, D(2025, 6, 12), D(2026, 8, 14)), row(LEAD, D(2026, 8, 15))])
avg = ns['fte_avg']
gap = ns['history_gap_days']
check('July 2026 (Team all month)', avg(promoted, D(2026, 7, 1), D(2026, 7, 31), 'x_fte_branch'), 1.0)
check('August 2026 (Team 14 days, Lead 17 days)',
      avg(promoted, D(2026, 8, 1), D(2026, 8, 31), 'x_fte_branch'), (14 * 1.0 + 17 * 1.5) / 31)
check('September 2026 (Lead all month)', avg(promoted, D(2026, 9, 1), D(2026, 9, 30), 'x_fte_branch'), 1.5)
check('No history -> current designation', avg(emp([]), D(2026, 8, 1), D(2026, 8, 31), 'x_fte_branch'), 1.5)
check('Joins 20 Aug as Lead -> average over days worked',
      avg(emp([row(LEAD, D(2026, 8, 20))], start=D(2026, 8, 20)),
          D(2026, 8, 1), D(2026, 8, 31), 'x_fte_branch'), 1.5)
leaves = emp([row(TEAM, D(2025, 6, 12), D(2026, 8, 9)), row(LEAD, D(2026, 8, 10))],
             end=D(2026, 8, 20))
check('Promoted 10 Aug, resigns 20 Aug',
      avg(leaves, D(2026, 8, 1), D(2026, 8, 31), 'x_fte_branch'), (9 * 1.0 + 11 * 1.5) / 20)
check('No gap when history is continuous', gap(promoted, D(2026, 8, 1), D(2026, 8, 31)), 0)
check('Gap of 4 days detected',
      gap(emp([row(TEAM, D(2025, 6, 12), D(2026, 8, 10)), row(LEAD, D(2026, 8, 15))]),
          D(2026, 8, 1), D(2026, 8, 31)), 4)
print('ALL OK')
