# -*- coding: utf-8 -*-
"""Offline checks for the Designation & Team History logic (no Odoo needed):

    python3 -I vif_sales_incentive/docs/odoo_online/test_designation_history.py

It runs the code that is pasted into Odoo:
  * the history helpers (team_segments / team_stats / history_gap_days /
    team_on / emp_teams) are cut out of actions/sa_engine_calculate.py;
  * actions/sa_cascade_preview.py is executed whole against a tiny fake
    environment (the domains are ignored by the fake search; the code's own
    team filter does the selecting).
"""
import datetime
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
D = datetime.date


class RS(list):
    """Minimal recordset: list with | , mapped and truthiness by length."""

    def __or__(self, other):
        res = RS(self)
        if isinstance(other, Rec):      # a single record
            other = [other]
        for x in other:
            if not any(x is y for y in res):
                res.append(x)
        return res

    def mapped(self, name):
        res = RS()
        for x in self:
            v = getattr(x, name)
            if isinstance(v, list):
                for y in v:
                    if not any(y is z for z in res):
                        res.append(y)
            elif not any(v is z for z in res):
                res.append(v)
        return res


class Rec:
    _n = 0

    def __init__(self, **kw):
        Rec._n += 1
        self.id = Rec._n
        self.__dict__.update(kw)

    def __getitem__(self, k):
        return getattr(self, k)

    def __bool__(self):
        return True


class Empty:
    id = False
    x_name = False
    name = False

    def __bool__(self):
        return False

    def __getitem__(self, k):
        return 0.0


EMPTY = Empty()
TEAM = Rec(x_name='Team', x_fte_individual=1.0, x_fte_branch=1.0)
LEAD = Rec(x_name='Lead', x_fte_individual=1.5, x_fte_branch=1.5)
JKT = Rec(x_name='Jakarta')
BDG = Rec(x_name='Bandung')


def row(des, br, f, t=False, bt='b2b'):
    return Rec(x_designation_id=des, x_branch_id=br, x_business_type=bt,
               x_date_from=f, x_date_to=t)


def emp(name, hist, br, des, start=D(2025, 1, 1), end=False, bt='b2b'):
    return Rec(name=name, x_incentive_history_ids=hist, x_incentive_branch_id=br,
               x_incentive_business_type=bt, x_incentive_designation_id=des,
               x_incentive_date_start=start, x_incentive_date_end=end,
               x_is_vacant_slot=False)


def check(label, got, want, tol=1e-6):
    ok = abs(got - want) < tol
    print('%-58s %s  (got %.4f, want %.4f)' % (label, 'OK  ' if ok else 'FAIL', got, want))
    assert ok, label


# ---------------------------------------------------------------- helpers
eng = open(os.path.join(HERE, 'actions', 'sa_engine_calculate.py')).read()
block = eng[eng.index('def team_segments'):eng.index('def team_candidates')]
period = Rec(x_date_start=D(2026, 4, 1), x_date_end=D(2026, 4, 30))
ns = {'period': period}
exec(block, ns)
stats, gap, team_on, teams = ns['team_stats'], ns['history_gap_days'], ns['team_on'], ns['emp_teams']

print('--- A: Jakarta Jan-Mar, Bandung from April (move on 1 April)')
a = emp('A', [row(TEAM, JKT, D(2025, 1, 1), D(2026, 3, 31)), row(TEAM, BDG, D(2026, 4, 1))],
        BDG, TEAM)
mar = (D(2026, 3, 1), D(2026, 3, 31))
apr = (D(2026, 4, 1), D(2026, 4, 30))
check('March days in Jakarta', stats(a, JKT, 'b2b', *mar, 'x_fte_branch')[0], 31)
check('March days in Bandung', stats(a, BDG, 'b2b', *mar, 'x_fte_branch')[0], 0)
check('April days in Bandung', stats(a, BDG, 'b2b', *apr, 'x_fte_branch')[0], 30)
check('April days in Jakarta', stats(a, JKT, 'b2b', *apr, 'x_fte_branch')[0], 0)

print('--- B: moves 16 April (Jakarta -> Bandung), promoted to Lead on 20 April')
b = emp('B', [row(TEAM, JKT, D(2025, 1, 1), D(2026, 4, 15)),
              row(TEAM, BDG, D(2026, 4, 16), D(2026, 4, 19)),
              row(LEAD, BDG, D(2026, 4, 20))], BDG, LEAD)
check('Days in Jakarta', stats(b, JKT, 'b2b', *apr, 'x_fte_branch')[0], 15)
check('Days in Bandung', stats(b, BDG, 'b2b', *apr, 'x_fte_branch')[0], 15)
check('Average FTE in Bandung (4 x 1.0 + 11 x 1.5) / 15',
      stats(b, BDG, 'b2b', *apr, 'x_fte_branch')[1], (4 * 1.0 + 11 * 1.5) / 15)
check('Average FTE in Jakarta', stats(b, JKT, 'b2b', *apr, 'x_fte_branch')[1], 1.0)
check('Average FTE over any team', stats(b, False, False, *apr, 'x_fte_branch')[1],
      (15 * 1.0 + 4 * 1.0 + 11 * 1.5) / 30)
check('Team on 10 April is Jakarta', 1.0 if team_on(b, D(2026, 4, 10))[0] is JKT else 0.0, 1.0)
check('Team on 25 April is Bandung', 1.0 if team_on(b, D(2026, 4, 25))[0] is BDG else 0.0, 1.0)
check('Teams worked in April', len(teams(b, *apr)), 2)
check('No gap', gap(b, *apr), 0)

print('--- C: no history -> current team, whole window')
c = emp('C', [], JKT, TEAM)
check('Days in Jakarta', stats(c, JKT, 'b2b', *apr, 'x_fte_branch')[0], 30)
check('Days in Bandung', stats(c, BDG, 'b2b', *apr, 'x_fte_branch')[0], 0)

print('--- D: gap of 4 days')
d = emp('D', [row(TEAM, JKT, D(2025, 1, 1), D(2026, 4, 10)), row(TEAM, BDG, D(2026, 4, 15))],
        BDG, TEAM)
check('Gap days', gap(d, *apr), 4)

# ---------------------------------------------------------- full preview run
print('--- Cascade Preview, April 2026 (30 days), target 100,000,000 per team')


class Wiz:
    id = 1

    def __init__(self, branch):
        self.x_period_id = Rec(x_date_start=D(2026, 4, 1), x_date_end=D(2026, 4, 30),
                               x_rule_id=False, x_name='Apr 2026')
        self.x_branch_ids = RS([branch])
        self.x_business_type = 'b2b'
        self.x_scope = 'individual'
        self.x_redistribute_vacant = True
        self.x_carry_forward_total = 0.0
        self.x_line_ids = Unlinker()
        self.lines = []

    def write(self, vals):
        self.x_carry_forward_total = vals['x_carry_forward_total']


class Unlinker:
    def unlink(self):
        pass


class Model:
    def __init__(self, rows=None, on_create=None):
        self.rows = RS(rows or [])
        self.on_create = on_create

    def search(self, domain, limit=None):
        return RS(self.rows)

    def __or__(self, other):          # an empty model |= a record set
        return RS(other)

    def create(self, vals):
        self.on_create(vals)
        return Rec(**vals)


def run_preview(branch, bt_amount):
    lines = []
    A = emp('A', [row(TEAM, JKT, D(2025, 1, 1), D(2026, 4, 15)),
                  row(TEAM, BDG, D(2026, 4, 16))], BDG, TEAM)
    Bm = emp('B', [], JKT, TEAM)     # Jakarta, whole month
    Cm = emp('C', [], BDG, TEAM)     # Bandung, whole month
    bt = Rec(x_branch_id=branch, x_amount=bt_amount, x_state='draft')
    hist_rows = RS()
    for e in (A,):
        for h in e.x_incentive_history_ids:
            h.x_employee_id = e
            hist_rows.append(h)

    class Env(dict):
        pass

    env = {
        'hr.employee': Model([A, Bm, Cm]),
        'x_incentive_designation_history': Model(hist_rows),
        'x_incentive_branch_target': Model([bt]),
        'x_incentive_target': Model([]),
        'x_incentive_cascade_line': Model([], on_create=lines.append),
    }
    wiz = Wiz(branch)
    code = open(os.path.join(HERE, 'actions', 'sa_cascade_preview.py')).read()
    g = {'env': env, 'record': wiz, 'datetime': datetime, 'UserError': Exception}
    exec(code, g)
    names = {A.id: 'A', Bm.id: 'B', Cm.id: 'C'}
    return {names[l['x_employee_id']]: l for l in lines}


jk = run_preview(JKT, 100_000_000)
print('  Jakarta rows:', {k: round(v['x_incentive_amount']) for k, v in jk.items()})
check('Jakarta: A (15 days) base', jk['A']['x_base_amount'], 25_000_000)
check('Jakarta: B (full) base', jk['B']['x_base_amount'], 50_000_000)
check('Jakarta: B gets the bonus pool of A\'s empty half', jk['B']['x_bonus_amount'], 25_000_000)
check('Jakarta: A proration', jk['A']['x_proration'], 0.5)
check('Jakarta: whole team = branch target',
      sum(v['x_incentive_amount'] for v in jk.values()), 100_000_000)
bd = run_preview(BDG, 100_000_000)
print('  Bandung rows:', {k: round(v['x_incentive_amount']) for k, v in bd.items()})
check('Bandung: A (15 days) base', bd['A']['x_base_amount'], 25_000_000)
check('Bandung: C (full) base', bd['C']['x_base_amount'], 50_000_000)
check('Bandung: A proration', bd['A']['x_proration'], 0.5)
check('A: Jakarta part + Bandung part',
      jk['A']['x_base_amount'] + bd['A']['x_base_amount'], 50_000_000)
print('ALL OK')
