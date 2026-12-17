# =====================================================================
# VIF Sales Incentive -- ENGINE: Calculate
# ---------------------------------------------------------------------
# Server Action  : "VIF: Engine Calculate"      (name must match exactly --
#                  the Branch Target button looks it up by name)
# Model          : Incentive Period (x_incentive_period)
# Action To Do   : Execute Code
# Called by      : button Calculate on Incentive Period   -> whole period
#                  button Calculate on Branch Target      -> that branch only
#                  (context key vif_branch_target_id)
#                  button Recompute on Incentive Payout   -> that payout only
#                  (context key vif_recompute_payout_id)
#
# Port of: incentive.transaction._generate_for_period / _generate_pos_for_period,
#          incentive.period._check_credited_employees,
#          incentive.payout._compute_for_period / _run / _compute_branch_for_period
#
# SAFE_EVAL NOTE: Odoo refuses closures. Inside a `def`, never use a lambda /
# comprehension that reads a variable of that def. Top-level code is free to.
# =====================================================================

Period = env['x_incentive_period']
BranchTarget = env['x_incentive_branch_target']
Target = env['x_incentive_target']
Tx = env['x_incentive_transaction']
Payout = env['x_incentive_payout']
Tier = env['x_incentive_rule_tier']
Employee = env['hr.employee']
Hist = env['x_incentive_designation_history']
BLine = env['x_incentive_payout_branch']

period = record
if not period:
    raise UserError('Run this action from an Incentive Period.')
only_bt = BranchTarget.browse(env.context.get('vif_branch_target_id') or [])
# Recompute button on one payout (context vif_recompute_payout_id): re-runs
# that employee's individual stream only -- no transaction refresh, no
# branch stream, no state change. Same as incentive.payout.action_recompute.
only_payout = Payout.browse(env.context.get('vif_recompute_payout_id') or [])

# Project split: (role, user field on project, commission share field).
# The Salesperson 2/3 and share fields are the client's Studio fields.
PROJECT_SLOTS = [
    ('pm', 'user_id', 'x_studio_komisi_pm'),
    ('sp2', 'x_studio_salesperson_2', 'x_studio_komisi_salesperson_2'),
    ('sp3', 'x_studio_salesperson_3', 'x_studio_komisi_salesperson_3'),
]
MAXDATE = datetime.date.max
ONE_DAY = datetime.timedelta(days=1)


# ---------------------------------------------------------------------
# Helpers (no closures -- see note above)
# ---------------------------------------------------------------------
def is_closed(bt):
    return (bt.x_state in ('approved', 'locked')
            or bt.x_period_id.x_state in ('approved', 'locked'))


period_cache = {}


def period_for_date(d):
    if not d:
        return Period
    if d not in period_cache:
        period_cache[d] = Period.search([
            ('x_date_start', '<=', d), ('x_date_end', '>=', d),
            ('x_company_id', '=', company.id)], limit=1)
    return period_cache[d]


emp_by_user = {}


def employee_of(user):
    if not user:
        return Employee
    if user.id not in emp_by_user:
        emp_by_user[user.id] = Employee.search([('user_id', '=', user.id)], limit=1)
    return emp_by_user[user.id]


target_emps = {}


def has_target(emp, p):
    if not p:
        return True
    if p.id not in target_emps:
        target_emps[p.id] = set(
            Target.search([('x_period_id', '=', p.id)]).mapped('x_employee_id').ids)
    return emp.id in target_emps[p.id]


def in_scheme(emp, p):
    """SP2 / SP3 only keep their share when they can earn from it."""
    if not (emp.x_incentive_branch_id and emp.x_incentive_business_type):
        return False
    return has_target(emp, p)


def project_split(project, p):
    """[(employee, share, role)] for a project, shares summing to 1.
    Empty list -> nobody on the project is an employee (fall back to the
    invoice salesperson)."""
    pm = employee_of(project.user_id)
    shares = {}
    order = []
    orphan = 0.0
    for slot in PROJECT_SLOTS:
        role = slot[0]
        user_field = slot[1]
        share_field = slot[2]
        share = project[share_field] if share_field in project._fields else 0.0
        if not share or share <= 0:
            continue
        user = project[user_field] if user_field in project._fields else False
        emp = employee_of(user)
        # No employee, or an SP2/SP3 outside the scheme -> the share goes to PM
        if not emp or (emp != pm and not in_scheme(emp, p)):
            orphan += share
            continue
        if emp.id not in shares:
            shares[emp.id] = [emp, 0.0, role]
            order.append(emp.id)
        shares[emp.id][1] += share
    if not shares and not orphan:
        if pm:
            return [(pm, 1.0, 'pm')]
        return []
    assigned = 0.0
    for k in order:
        assigned += shares[k][1]
    orphan += max(1.0 - assigned - orphan, 0.0)
    if orphan and pm:
        if pm.id not in shares:
            shares[pm.id] = [pm, 0.0, 'pm']
            order.append(pm.id)
        shares[pm.id][1] += orphan
    total = 0.0
    for k in order:
        total += shares[k][1]
    if total <= 0:
        return []
    res = []
    for k in order:
        res.append((shares[k][0], shares[k][1] / total, shares[k][2]))
    return res


def move_project(move):
    project = move.invoice_line_ids.sale_line_ids.order_id.project_id[:1]
    if not project and move.reversed_entry_id:
        project = move.reversed_entry_id.invoice_line_ids.sale_line_ids.order_id.project_id[:1]
    return project


split_cache = {}


def line_split(line):
    """[(employee, share, role, project)] for one invoice line."""
    move = line.move_id
    project = line.sale_line_ids.order_id.project_id[:1] or move_project(move)
    if project:
        # Eligibility is judged in the period of the invoice -- for a credit
        # note, of the invoice it reverses, so the refund splits like the sale.
        src = move
        if move.move_type == 'out_refund' and move.reversed_entry_id:
            src = move.reversed_entry_id
        p = period_for_date(src.invoice_date)
        key = (project.id, p.id)
        if key not in split_cache:
            split_cache[key] = project_split(project, p)
        split = split_cache[key]
        if split:
            res = []
            for item in split:
                res.append((item[0], item[1], item[2], project))
            return res
    emp = move.x_incentive_employee_id
    if move.move_type == 'out_refund' and move.reversed_entry_id:
        emp = move.reversed_entry_id.x_incentive_employee_id or emp
    if emp:
        return [(emp, 1.0, 'salesperson', project)]
    return []


def full_paid_date(move):
    """Date the invoice became FULLY paid (last reconciliation), else False."""
    if move.move_type not in ('out_invoice', 'out_refund'):
        return False
    if move.payment_state not in ('paid', 'in_payment'):
        return False
    dates = []
    for ml in move.line_ids:
        if ml.account_id.account_type != 'asset_receivable':
            continue
        for part in ml.matched_credit_ids:
            dates.append(part.max_date)
        for part in ml.matched_debit_ids:
            dates.append(part.max_date)
    return max(dates) if dates else move.invoice_date


def get_tier(rule, ach, is_mixed):
    """Tier for an achievement fraction. min <= ach < max; top tier open."""
    tiers = rule.x_tier_ids.sorted('x_achievement_min')
    matched = Tier
    for tier in tiers:
        if ach >= tier.x_achievement_min and (
                tier.x_is_top_tier or ach < tier.x_achievement_max):
            matched = tier
    if not matched and tiers:
        matched = tiers[0]
    if (matched and is_mixed and rule.x_cap_tier_in_mixed
            and matched.x_level > rule.x_mixed_cap_tier_level):
        for tier in tiers:
            if tier.x_level == rule.x_mixed_cap_tier_level:
                matched = tier
                break
    return matched


def tier_rate(tier):
    if not tier:
        return 0.0
    return tier.x_allocation * tier.x_rule_id.x_base_rate


def net_alloc(t):
    """(incentive, bonus) portions of the base, net of linked refunds."""
    refunded = 0.0
    for r in t.x_reversal_ids:
        if r.x_state != 'reversed':
            refunded += r.x_base_amount
    base = max(t.x_base_amount + refunded, 0.0)
    if base <= 0 or not t.x_base_amount:
        return (0.0, 0.0)
    return (base * t.x_incentive_alloc / t.x_base_amount,
            base * t.x_bonus_alloc / t.x_base_amount)


def target_amount(emp, ttype):
    """Target of the month: one row per team the employee worked in, added up."""
    rows = Target.search([
        ('x_employee_id', '=', emp.id), ('x_period_id', '=', period.id),
        ('x_target_type', '=', ttype)])
    return sum(rows.mapped('x_amount'))


def is_active_on(emp, d):
    if emp.x_is_vacant_slot:
        return False
    if emp.x_incentive_date_start and d < emp.x_incentive_date_start:
        return False
    if emp.x_incentive_date_end and d > emp.x_incentive_date_end:
        return False
    return True


def team_segments(emp, d_from, d_to):
    """[(branch, btype, start, end, designation)]: one entry per history row,
    clipped to the days emp works inside [d_from, d_to]. No history: the
    current team and designation over the working window."""
    start = max(emp.x_incentive_date_start or d_from, d_from)
    end = min(emp.x_incentive_date_end or d_to, d_to)
    res = []
    if end < start:
        return res
    hist = emp.x_incentive_history_ids
    if not hist:
        res.append((emp.x_incentive_branch_id, emp.x_incentive_business_type,
                    start, end, emp.x_incentive_designation_id))
        return res
    for h in hist:
        s = max(h.x_date_from, start)
        e = min(h.x_date_to or end, end)
        if e >= s:
            res.append((h.x_branch_id or emp.x_incentive_branch_id,
                        h.x_business_type or emp.x_incentive_business_type,
                        s, e, h.x_designation_id))
    return res


def team_stats(emp, branch, btype, d_from, d_to, fte_field):
    """(days, average FTE, first day, last day) emp spends in team (branch,
    btype) inside [d_from, d_to]. branch / btype False = any team."""
    days = 0
    total = 0.0
    first = False
    last = False
    for seg in team_segments(emp, d_from, d_to):
        if branch and seg[0] != branch:
            continue
        if btype and seg[1] != btype:
            continue
        n = (seg[3] - seg[2]).days + 1
        days += n
        if seg[4]:
            total += seg[4][fte_field] * n
        if not first or seg[2] < first:
            first = seg[2]
        if not last or seg[3] > last:
            last = seg[3]
    if not days:
        return (0, 0.0, False, False)
    return (days, total / days, first, last)


def history_gap_days(emp, d_from, d_to):
    """Working days inside [d_from, d_to] that no history row covers."""
    start = max(emp.x_incentive_date_start or d_from, d_from)
    end = min(emp.x_incentive_date_end or d_to, d_to)
    hist = emp.x_incentive_history_ids
    if end < start or not hist:
        return 0
    covered = 0
    for h in hist:
        s = max(h.x_date_from, start)
        e = min(h.x_date_to or end, end)
        if e >= s:
            covered += (e - s).days + 1
    return ((end - start).days + 1) - covered


def team_on(emp, d):
    """(branch, btype) emp belongs to on date d. No history row for that day:
    the current team."""
    for h in emp.x_incentive_history_ids:
        if h.x_date_from <= d and (not h.x_date_to or h.x_date_to >= d):
            return (h.x_branch_id or emp.x_incentive_branch_id,
                    h.x_business_type or emp.x_incentive_business_type)
    return (emp.x_incentive_branch_id, emp.x_incentive_business_type)


def emp_teams(emp, d_from, d_to):
    """[(branch id, btype)] of every team emp works in inside [d_from, d_to]."""
    res = []
    for seg in team_segments(emp, d_from, d_to):
        key = (seg[0].id, seg[1])
        if key not in res:
            res.append(key)
    return res


def primary_team(emp):
    """(branch, btype) emp ends the period in (the current team if none)."""
    segs = team_segments(emp, period.x_date_start, period.x_date_end)
    if segs:
        return (segs[-1][0], segs[-1][1])
    return (emp.x_incentive_branch_id, emp.x_incentive_business_type)


def team_candidates(branch, btype):
    """Employees with a history row in this team during the period, plus those
    without history whose current team it is."""
    rows = Hist.search([
        ('x_branch_id', '=', branch.id), ('x_business_type', '=', btype),
        ('x_date_from', '<=', period.x_date_end),
        '|', ('x_date_to', '=', False), ('x_date_to', '>=', period.x_date_start)])
    emps = rows.mapped('x_employee_id')
    emps |= Employee.search([
        ('x_incentive_branch_id', '=', branch.id),
        ('x_incentive_business_type', '=', btype),
        ('x_incentive_history_ids', '=', False)])
    blank = Hist.search([
        ('x_branch_id', '=', False),
        ('x_date_from', '<=', period.x_date_end),
        '|', ('x_date_to', '=', False), ('x_date_to', '>=', period.x_date_start)])
    for e in blank.mapped('x_employee_id'):
        if e.x_incentive_branch_id == branch and e.x_incentive_business_type == btype:
            emps |= e
    return emps


def bt_for_employee(emp):
    if not (emp.x_incentive_branch_id and emp.x_incentive_business_type):
        return BranchTarget
    return BranchTarget.search([
        ('x_period_id', '=', period.id),
        ('x_branch_id', '=', emp.x_incentive_branch_id.id),
        ('x_business_type', '=', emp.x_incentive_business_type)], limit=1)


def bts_for_employee(emp):
    """Every Branch Target of this period whose team emp works in."""
    res = BranchTarget
    for key in emp_teams(emp, period.x_date_start, period.x_date_end):
        res |= BranchTarget.search([
            ('x_period_id', '=', period.id),
            ('x_branch_id', '=', key[0]),
            ('x_business_type', '=', key[1])], limit=1)
    return res


# --- Computation Log helpers: every figure lists the documents it came from
ROLE_LABEL = {'pm': 'PM', 'sp2': 'Salesperson 2', 'sp3': 'Salesperson 3',
              'salesperson': 'Salesperson/Kasir'}


def fmt(x):
    """1234567.8 -> '1.234.567,80' (Indonesian notation)."""
    s = '%.2f' % (x or 0.0)
    neg = s.startswith('-')
    if neg:
        s = s[1:]
    whole = s.split('.')[0]
    dec = s.split('.')[1]
    parts = []
    while len(whole) > 3:
        parts.insert(0, whole[-3:])
        whole = whole[:-3]
    parts.insert(0, whole)
    return ('-' if neg else '') + '.'.join(parts) + ',' + dec


def pct(x):
    return fmt((x or 0.0) * 100) + '%'


def num(x, digits=2):
    return (('%.' + str(digits) + 'f') % (x or 0.0)).replace('.', ',')


def rpct(x):
    """Payout rate: 0.007875 -> '0,7875%'."""
    s = '%.4f' % ((x or 0.0) * 100)
    while s.endswith('0') and not s.endswith('.0'):
        s = s[:-1]
    if s.endswith('.0'):
        s = s[:-2] + '.00'
    return s.replace('.', ',') + '%'


def dstr(d):
    return d.strftime('%d/%m/%Y') if d else '-'


def tx_ref(t):
    if t.x_source_type == 'pos':
        return t.x_pos_order_id.pos_reference or t.x_pos_order_id.name or '-'
    return t.x_move_id.name or '-'


def tx_who(t):
    who = '%s %s%%' % (ROLE_LABEL.get(t.x_split_role, t.x_split_role or '-'),
                       ('%.0f' % ((t.x_split_share or 0.0) * 100)))
    if t.x_project_id:
        who += ' - %s' % t.x_project_id.name
    return who


def grouped(txs, with_discount=False):
    """One log row per document (and role / discount), amounts summed, in
    invoice-date order."""
    keys = []
    rows = {}
    for t in txs.sorted('x_invoice_date'):
        key = (tx_ref(t), t.x_split_role, t.x_split_share, t.x_project_id.id,
               t.x_discount if with_discount else 0)
        if key not in rows:
            keys.append(key)
            rows[key] = [t, 0.0]
        rows[key][1] += t.x_base_amount
    res = []
    for key in keys:
        res.append((rows[key][0], rows[key][1]))
    return res


def doc_lines(txs, with_discount=False):
    out = []
    for item in grouped(txs, with_discount):
        t = item[0]
        extra = (' diskon %s%%' % num(t.x_discount, 1)) if with_discount else ''
        out.append('    %-16s %s  %-38s%s %18s' % (
            tx_ref(t), dstr(t.x_invoice_date), tx_who(t)[:38], extra, fmt(item[1])))
    if not out:
        out.append('    (tidak ada)')
    return out


def get_payout(emp):
    row = Payout.search([
        ('x_period_id', '=', period.id), ('x_employee_id', '=', emp.id)], limit=1)
    if not row:
        pt = primary_team(emp)
        row = Payout.create({
            'x_period_id': period.id, 'x_employee_id': emp.id,
            'x_branch_id': pt[0].id or False, 'x_business_type': pt[1] or False,
            'x_name': '%s - %s' % (emp.name, period.x_name)})
    return row


# ---------------------------------------------------------------------
# 0. Guards
# ---------------------------------------------------------------------
if period.x_state == 'locked':
    raise UserError('Period %s is locked. Approved payout figures must never '
                    'change. Create an adjustment in a later period instead.'
                    % period.x_name)
if period.x_state == 'draft':
    raise UserError('Open period %s before calculating.' % period.x_name)
rule = period.x_rule_id
if not rule:
    raise UserError('Period %s has no Rule Version.' % period.x_name)
company = period.x_company_id or env.company
max_discount = rule.x_max_discount
# Transaction / Payout "Branch" and "Business Type" must be plain fields
# filled by this engine (the team on the invoice date). While they are still
# "related" to the employee, writing them would overwrite the employee's team.
if Tx._fields['x_branch_id'].related or Payout._fields['x_branch_id'].related:
    raise UserError('Incentive Transaction and Incentive Payout: the fields Branch and '
                    'Business Type must be changed from Related to normal stored '
                    'fields first (README section 16.3).')

if only_payout:
    # Recompute button (module: incentive.payout.action_recompute)
    if only_payout.x_is_frozen:
        raise UserError('Payout for %s in %s is frozen -- the accounting period is '
                        'closed.' % (only_payout.x_employee_id.name, period.x_name))
    for rbt in bts_for_employee(only_payout.x_employee_id):
        if is_closed(rbt):
            raise UserError('Branch target %s is %s -- reset it to draft before '
                            'recomputing.' % (rbt.x_name, rbt.x_state))
    check_bts = BranchTarget
elif only_bt:
    if only_bt.x_state == 'locked' or period.x_state in ('approved', 'locked'):
        raise UserError('Branch target %s is locked.' % only_bt.x_name)
    if only_bt.x_state == 'approved':
        raise UserError('Branch target %s is approved. Reset it to draft to '
                        'recalculate.' % only_bt.x_name)
    check_bts = only_bt
else:
    check_bts = period.x_branch_target_ids.filtered(lambda b: not is_closed(b))

stale_bts = check_bts.filtered(lambda b: b.x_needs_recascade)
if stale_bts:
    raise UserError(
        'These teams changed since their targets were cascaded:\n\n%s\n\n'
        'Calculating now would pay against a team that no longer exists. '
        'Re-run the target cascade first.' % '\n'.join(
            ['- %s: %s' % (b.x_name, b.x_recascade_reason or '') for b in stale_bts]))

# ---------------------------------------------------------------------
# 1. Invoice transactions (one row per invoice line x credited employee)
# ---------------------------------------------------------------------
if not only_payout:
    lines = env['account.move.line'].search([
        ('move_id.state', '=', 'posted'),
        ('move_id.move_type', 'in', ('out_invoice', 'out_refund')),
        ('move_id.invoice_date', '>=', period.x_date_start),
        ('move_id.invoice_date', '<=', period.x_date_end),
        ('display_type', '=', 'product'),
        ('company_id', '=', company.id),
    ])
    existing = {}
    for t in Tx.search([('x_move_line_id', 'in', lines.ids)]):
        existing[(t.x_move_line_id.id, t.x_employee_id.id)] = t

    kept_ids = []
    for line in lines:
        move = line.move_id
        is_refund = move.move_type == 'out_refund'
        sign = -1 if is_refund else 1
        for item in line_split(line):
            emp = item[0]
            share = item[1]
            tm = team_on(emp, move.invoice_date)
            vals = {
                'x_branch_id': tm[0].id or False,
                'x_business_type': tm[1] or False,
                'x_name': '%s / %s' % (move.name or '-', line.product_id.display_name or '-'),
                'x_source_type': 'invoice',
                'x_move_line_id': line.id,
                'x_move_id': move.id,
                'x_employee_id': emp.id,
                'x_company_id': company.id,
                'x_partner_id': move.partner_id.id,
                'x_product_id': line.product_id.id,
                'x_invoice_date': move.invoice_date,
                'x_source_period_id': period.id,
                'x_transaction_type': 'refund' if is_refund else 'invoice',
                # Credit note lines are stored positive -> negate. The DP negation
                # line on a final invoice is already negative and stays so.
                'x_base_amount': line.currency_id.round(sign * line.price_subtotal * share),
                'x_split_share': share,
                'x_split_role': item[2],
                'x_project_id': item[3].id or False,
                'x_discount': line.discount,
                'x_is_downpayment': line.is_downpayment,
                'x_is_discount_eligible': line.discount <= max_discount,
                'x_eligibility_note': (
                    'Line discount %.2f%% exceeds the %.2f%% cap.' % (line.discount, max_discount)
                    if line.discount > max_discount else False),
                'x_state': 'confirmed',
            }
            ex = existing.get((line.id, emp.id))
            if ex:
                if ex.x_state == 'paid_out':
                    continue
                ex.write(vals)
                kept_ids.append(ex.id)
            else:
                kept_ids.append(Tx.create(vals).id)

    # People no longer credited on these lines (project changed, old 100% row).
    Tx.search([
        ('x_source_type', '=', 'invoice'),
        ('x_move_line_id', 'in', lines.ids),
        ('x_state', 'not in', ('paid_out', 'reversed')),
        ('id', 'not in', kept_ids),
    ]).unlink()

    # Payment stamps: this period's rows + every older row still waiting.
    pending = Tx.search([
        ('x_source_type', '=', 'invoice'),
        ('x_company_id', '=', company.id),
        ('x_source_period_id.x_date_start', '<=', period.x_date_start),
        ('x_state', '!=', 'paid_out'),
    ])
    paid_cache = {}
    for t in pending:
        move = t.x_move_id
        if not move:
            continue
        if move.id not in paid_cache:
            paid_cache[move.id] = full_paid_date(move)
        paid_on = paid_cache[move.id]
        if not paid_on:
            t.write({'x_is_payment_eligible': False, 'x_payment_date': False,
                     'x_payment_period_id': False, 'x_is_prior_period': False})
            continue
        pay_period = period_for_date(paid_on)
        t.write({
            'x_is_payment_eligible': True,
            'x_payment_date': paid_on,
            'x_payment_period_id': pay_period.id or False,
            'x_payout_period_id': pay_period.id or False,
            'x_is_prior_period': bool(
                pay_period and t.x_source_period_id
                and pay_period.x_date_start > t.x_source_period_id.x_date_start),
        })

    # Link credit-note rows to the invoice row they reverse (partial refund net-off).
    for refund in Tx.search([
            ('x_source_type', '=', 'invoice'),
            ('x_transaction_type', '=', 'refund'),
            ('x_source_period_id', '=', period.id),
            ('x_reversal_of_id', '=', False)]):
        src = refund.x_move_id.reversed_entry_id
        if not src:
            continue
        inv = Tx.search([
            ('x_move_id', '=', src.id),
            ('x_employee_id', '=', refund.x_employee_id.id),
            ('x_transaction_type', '=', 'invoice'),
            ('x_is_downpayment', '=', False)], limit=1)
        if inv:
            refund.write({'x_reversal_of_id': inv.id})

    # ---------------------------------------------------------------------
    # 2. POS transactions (non-invoiced orders; paid at the till)
    # ---------------------------------------------------------------------
    orders = env['pos.order'].search([
        ('state', 'in', ('paid', 'done', 'invoiced')),
        ('date_order', '>=', period.x_date_start),
        ('date_order', '<', period.x_date_end + ONE_DAY),
        ('account_move', '=', False),
        ('company_id', '=', company.id),
    ])
    pos_existing = {}
    for t in Tx.search([('x_pos_order_id', 'in', orders.ids)]):
        pos_existing[(t.x_pos_order_line_id.id, t.x_employee_id.id)] = t
    pos_kept = []
    for order in orders:
        emp = order.employee_id
        if not emp or not emp.x_incentive_branch_id:
            continue
        order_date = order.date_order.date() if order.date_order else period.x_date_start
        tm = team_on(emp, order_date)
        for pl in order.lines:
            if not pl.product_id:
                continue
            # A return line has a negative qty but its subtotal is not reliably
            # negative (Odoo 19 stores +740,000 for qty -5): sign from the qty.
            is_return = pl.qty < 0
            vals = {
                'x_branch_id': tm[0].id or False,
                'x_business_type': tm[1] or False,
                'x_name': '%s / %s' % (order.pos_reference or order.name,
                                       pl.product_id.display_name),
                'x_source_type': 'pos',
                'x_pos_order_line_id': pl.id,
                'x_pos_order_id': order.id,
                'x_employee_id': emp.id,
                'x_company_id': company.id,
                'x_partner_id': order.partner_id.id,
                'x_product_id': pl.product_id.id,
                'x_invoice_date': order_date,
                'x_source_period_id': period.id,
                'x_transaction_type': 'refund' if is_return else 'invoice',
                'x_base_amount': -abs(pl.price_subtotal) if is_return else pl.price_subtotal,
                'x_split_share': 1.0,
                'x_split_role': 'salesperson',
                'x_discount': pl.discount,
                'x_is_downpayment': False,
                'x_is_discount_eligible': pl.discount <= max_discount,
                'x_eligibility_note': (
                    'Line discount %.2f%% exceeds the %.2f%% cap.' % (pl.discount, max_discount)
                    if pl.discount > max_discount else False),
                'x_is_payment_eligible': True,
                'x_payment_date': order_date,
                'x_payment_period_id': period.id,
                'x_payout_period_id': period.id,
                'x_is_prior_period': False,
                'x_state': 'confirmed',
            }
            ex = pos_existing.get((pl.id, emp.id))
            if ex:
                if ex.x_state == 'paid_out':
                    continue
                ex.write(vals)
                pos_kept.append(ex.id)
            else:
                pos_kept.append(Tx.create(vals).id)

    # Rows this run no longer produces (cashier changed, order invoiced since).
    Tx.search([
        ('x_source_type', '=', 'pos'),
        ('x_source_period_id', '=', period.id),
        ('x_state', '!=', 'paid_out'),
        ('id', 'not in', pos_kept),
    ]).unlink()

    # Link each POS return to the sale it takes back -> that sale pays out only
    # on what the customer kept. Done after the loop: orders come newest first,
    # so a return is usually generated before its sale.
    for refund in Tx.browse(pos_kept).filtered(
            lambda t: t.x_transaction_type == 'refund'
            and t.x_pos_order_line_id.refunded_orderline_id):
        originals = Tx.search([
            ('x_pos_order_line_id', '=', refund.x_pos_order_line_id.refunded_orderline_id.id),
            ('x_transaction_type', '=', 'invoice')])
        same_emp = originals.filtered(lambda t: t.x_employee_id == refund.x_employee_id)
        refund.write({'x_reversal_of_id': (same_emp or originals)[:1].id or False})

    # ---------------------------------------------------------------------
    # 3. Refuse when credited people would silently earn nothing
    # ---------------------------------------------------------------------
    chk_domain = [('x_source_period_id', '=', period.id), ('x_state', '!=', 'reversed')]
    if only_bt:
        chk_domain += ['|', '&',
                       ('x_branch_id', '=', only_bt.x_branch_id.id),
                       ('x_business_type', '=', only_bt.x_business_type),
                       ('x_branch_id', '=', False)]
    credited = Tx.search(chk_domain).mapped('x_employee_id')
    if not only_bt:
        # Only the teams with a Branch Target this period are calculated, so only
        # they (and the branchless) are reported.
        scopes = set()
        for bt in period.x_branch_target_ids:
            scopes.add((bt.x_branch_id.id, bt.x_business_type))
        credited = credited.filtered(
            lambda e: not (e.x_incentive_branch_id and e.x_incentive_business_type)
            or bool(set(emp_teams(e, period.x_date_start, period.x_date_end)) & scopes))
    # Nobody earns in a month they did not work: sales credited to someone who
    # joins after (or left before) this period are simply not paid -- no error.
    credited = credited.filtered(
        lambda e: not (e.x_incentive_date_start and e.x_incentive_date_start > period.x_date_end)
        and not (e.x_incentive_date_end and e.x_incentive_date_end < period.x_date_start))
    with_target = Target.search([
        ('x_period_id', '=', period.id),
        ('x_employee_id', 'in', credited.ids)]).mapped('x_employee_id')
    no_branch = credited.filtered(
        lambda e: not (e.x_incentive_branch_id and e.x_incentive_business_type))
    no_target = credited - with_target - no_branch
    if no_branch:
        msg = []
        if no_branch:
            msg.append('- No Sales Branch / Business Type: %s'
                       % ', '.join(no_branch.mapped('name')))
        # if no_target:
        #     msg.append('- No target in %s: %s'
        #               % (period.x_name, ', '.join(no_target.mapped('name'))))
        raise UserError(
            'These people have sales in %s but would get no payout:\n\n%s\n\n'
            'Fill in their employee incentive settings and run the target '
            'cascade, then calculate again.' % (period.x_name, '\n'.join(msg)))

# ---------------------------------------------------------------------
# 4. Individual payout (SQ1 tier -> SQ2 eligible -> SQ3 paid)
# ---------------------------------------------------------------------
touched = Payout
logged = {}
if only_payout:
    run_emps = only_payout.x_employee_id
else:
    run_emps = Target.search([('x_period_id', '=', period.id)]).mapped('x_employee_id')
    if only_bt:
        in_team = Employee
        for e in run_emps:
            if (only_bt.x_branch_id.id, only_bt.x_business_type) in emp_teams(
                    e, period.x_date_start, period.x_date_end):
                in_team |= e
        run_emps = in_team
for emp in run_emps:
    emp_bts = bts_for_employee(emp)
    # A team is in the period only through its Branch Target: a B2C target
    # left in a B2B-only month is not paid.
    if not emp_bts and not only_payout:
        continue
    closed_bts = emp_bts.filtered(lambda b: is_closed(b))
    if closed_bts and not only_bt:
        continue
    if closed_bts and only_bt:
        raise UserError('%s also works in %s, which is %s. Reset it to draft before '
                        'recalculating.' % (emp.name, closed_bts[0].x_name,
                                            closed_bts[0].x_state))
    payout = get_payout(emp)
    touched |= payout
    if payout.x_is_frozen:
        continue

    t_inc = target_amount(emp, 'incentive')
    t_bon = target_amount(emp, 'bonus')
    is_mixed = bool(t_bon)

    # SQ1 -- tier from ALL invoices of the month (unpaid, DP, >cap included)
    source_tx = Tx.search([
        ('x_employee_id', '=', emp.id),
        ('x_source_period_id', '=', period.id),
        ('x_state', '!=', 'reversed')])
    gross = sum(source_tx.filtered(
        lambda t: t.x_transaction_type == 'invoice').mapped('x_base_amount'))
    returns_tx = Tx.search([
        ('x_employee_id', '=', emp.id),
        ('x_transaction_type', '=', 'refund'),
        ('x_source_period_id', '=', period.id)])
    returns = abs(sum(returns_tx.mapped('x_base_amount')))
    net = gross - returns
    achievement = (net / t_inc) if t_inc else 0.0
    tier = get_tier(rule, achievement, is_mixed)
    rate = tier_rate(tier)
    # Freeze the source tier onto this month's rows: a prior-period invoice
    # paid later is paid at THIS rate, never the later month's.
    source_tx.filtered(lambda t: t.x_state != 'paid_out').write({
        'x_tier_id': tier.id or False, 'x_tier_payout_rate': rate})

    # SQ2 -- discount-eligible, non-DP invoice lines; incentive bucket first
    eligible_tx = source_tx.filtered(
        lambda t: t.x_is_discount_eligible and t.x_transaction_type == 'invoice'
        and not t.x_is_downpayment)
    excluded = sum(source_tx.filtered(
        lambda t: not t.x_is_discount_eligible and t.x_transaction_type == 'invoice'
        and not t.x_is_downpayment).mapped('x_base_amount'))
    eligible_base = sum(eligible_tx.mapped('x_base_amount'))
    if is_mixed:
        elig_inc = min(eligible_base, t_inc)
        elig_bon = max(eligible_base - t_inc, 0.0)
    else:
        elig_inc = eligible_base
        elig_bon = 0.0

    remaining_inc = elig_inc
    remaining_bon = elig_bon
    # Chronological; ties broken by the invoice / POS line (stable even when
    # a row is recreated), never by amount.
    for t in eligible_tx.sorted(
            key=lambda t: (t.x_invoice_date or t.x_payment_date or MAXDATE,
                           t.x_move_line_id.id or t.x_pos_order_line_id.id or 0, t.id)):
        inc = min(t.x_base_amount, remaining_inc)
        remaining_inc -= inc
        bon = min(t.x_base_amount - inc, remaining_bon)
        remaining_bon -= bon
        if inc >= bon and inc > 0:
            bucket = 'incentive'
        elif bon > 0:
            bucket = 'bonus'
        else:
            bucket = 'excluded'
        t.write({'x_incentive_alloc': inc, 'x_bonus_alloc': bon, 'x_bucket': bucket})
    (source_tx - eligible_tx).write({
        'x_incentive_alloc': 0.0, 'x_bonus_alloc': 0.0, 'x_bucket': 'excluded'})

    # SQ3 -- only what is FULLY PAID
    paid_current_tx = eligible_tx.filtered(
        lambda t: t.x_is_payment_eligible and t.x_payment_period_id == period)
    paid_current = 0.0
    paid_bonus = 0.0
    for t in paid_current_tx:
        a = net_alloc(t)
        paid_current += a[0]
        paid_bonus += a[1]
    prior_tx = Tx.search([
        ('x_employee_id', '=', emp.id),
        ('x_payment_period_id', '=', period.id),
        ('x_source_period_id', '!=', period.id),
        ('x_is_discount_eligible', '=', True),
        ('x_is_payment_eligible', '=', True),
        ('x_transaction_type', '=', 'invoice'),
        ('x_is_downpayment', '=', False),
        ('x_state', '!=', 'reversed'),
        ('x_incentive_alloc', '>', 0.0)])
    # A prior-month invoice is paid only if its SOURCE month reached a tier
    # (frozen rate on the row != 0). Source month at Tier 0 -> not paid, even
    # though it is fully paid now.
    prior_paid_tx = prior_tx.filtered(lambda t: t.x_tier_payout_rate)
    paid_prior = 0.0
    payout_prior = 0.0
    for t in prior_paid_tx:
        a = net_alloc(t)
        paid_prior += a[0]
        payout_prior += a[0] * rate   #di ganti awalnya ini t.x_tier_payout_rate   # its OWN frozen rate
    payout_current = paid_current * rate
    payout_bonus = paid_bonus * rule.x_bonus_rate

    for t in (paid_current_tx | prior_tx):
        if not t.x_is_discount_eligible or not t.x_is_payment_eligible or t.x_is_downpayment:
            t.write({'x_payout_amount': 0.0})
        else:
            a = net_alloc(t)
            t.write({'x_payout_amount': a[0] * t.x_tier_payout_rate + a[1] * rule.x_bonus_rate})

    # ---- Computation Log: each figure with the documents behind it ----
    pname = period.x_name
    inv_tx = source_tx.filtered(lambda t: t.x_transaction_type == 'invoice')
    excl_tx = inv_tx.filtered(lambda t: not t.x_is_discount_eligible and not t.x_is_downpayment)
    dp_tx = inv_tx.filtered(lambda t: t.x_is_downpayment)
    unpaid_tx = eligible_tx - paid_current_tx
    uncapped = get_tier(rule, achievement, False)
    L = []
    L.append('TARGET %s' % pname)
    L.append('    Target Incentive : %s' % fmt(t_inc))
    L.append('    Target Bonus     : %s%s' % (fmt(t_bon), '  (punya target bonus -> skema mixed)' if is_mixed else ''))
    L.append('')
    L.append('[1] GROSS SALES = semua baris invoice %s atas nama karyawan ini' % pname)
    L.append('    (lunas maupun belum, termasuk DP dan diskon besar; nilai sebelum pajak x share)')
    L += doc_lines(inv_tx)
    L.append('    = Gross Sales: %s  (%s dokumen)' % (fmt(gross), len(grouped(inv_tx))))
    L.append('')
    L.append('[2] SALES RETURN = credit note / retur %s' % pname)
    L += doc_lines(returns_tx)
    L.append('    = Sales Return: %s' % fmt(returns))
    L.append('')
    L.append('[3] NET SALES = Gross Sales - Sales Return = %s - %s = %s' % (fmt(gross), fmt(returns), fmt(net)))
    L.append('    ACHIEVEMENT = Net Sales / Target Incentive = %s / %s = %s' % (fmt(net), fmt(t_inc), pct(achievement)))
    L.append('    -> %s, payout rate %s' % (tier.x_name if tier else 'Tier 0', rpct(rate)))
    if tier and uncapped and uncapped != tier:
        L.append('    (seharusnya %s, dibatasi %s karena skema mixed)' % (uncapped.x_name, tier.x_name))
    L.append('')
    L.append('[4] ELIGIBLE = Gross Sales dikurangi baris yang tidak boleh dibayar')
    L.append('    Dikeluarkan - diskon di atas %s%%:' % ('%.0f' % max_discount))
    L += doc_lines(excl_tx, True)
    L.append('    Dikeluarkan - baris Down Payment (hanya untuk tier):')
    L += doc_lines(dp_tx)
    L.append('    = Excluded (Discount > cap): %s' % fmt(excluded))
    L.append('    = Eligible: %s - %s - %s (DP) = %s' % (fmt(gross), fmt(excluded), fmt(sum(dp_tx.mapped('x_base_amount'))), fmt(eligible_base)))
    L.append('      Eligible Achievement Incentive: %s%s' % (fmt(elig_inc), '  (maks. sebesar Target Incentive)' if is_mixed else ''))
    L.append('      Eligible Achievement Bonus    : %s' % fmt(elig_bon))
    L.append('')
    L.append('[5] PAID CURRENT MONTH = baris eligible yang LUNAS PENUH di %s' % pname)
    for item in grouped(paid_current_tx):
        t = item[0]
        L.append('    %-16s %s  lunas %s %18s' % (tx_ref(t), dstr(t.x_invoice_date), dstr(t.x_payment_date), fmt(item[1])))
    if not paid_current_tx:
        L.append('    (tidak ada)')
    if abs(sum(paid_current_tx.mapped('x_base_amount')) - paid_current - paid_bonus) > 0.005:
        L.append('    (dikurangi credit note yang terhubung ke invoice di atas)')
    L.append('    = Paid Current Month: %s   Paid Bonus: %s' % (fmt(paid_current), fmt(paid_bonus)))
    if rate:
        L.append('    Belum lunas penuh di %s (dibayar di bulan lunasnya, dengan rate %s):' % (pname, rpct(rate)))
    else:
        L.append('    Belum lunas penuh di %s (Tier 0 bulan ini: TIDAK dibayar walaupun nanti lunas):' % pname)
    for item in grouped(unpaid_tx):
        t = item[0]
        if t.x_payment_period_id:
            when = 'lunas %s -> dibayar di %s' % (dstr(t.x_payment_date), t.x_payment_period_id.x_name)
        elif t.x_payment_date:
            when = 'lunas %s -> periode bulan itu BELUM DIBUAT' % dstr(t.x_payment_date)
        else:
            when = 'belum lunas'
        L.append('    %-16s %s %18s  %s' % (tx_ref(t), dstr(t.x_invoice_date), fmt(item[1]), when))
    if not unpaid_tx:
        L.append('    (tidak ada)')
    L.append('')
    L.append('[6] PAID PRIOR MONTH = invoice bulan sebelumnya yang baru lunas di %s' % pname)
    for t in prior_paid_tx.sorted('x_invoice_date'):
        a = net_alloc(t)
        L.append('    %-16s %s (%s, rate %s) lunas %s %16s -> %s' % (
            tx_ref(t), dstr(t.x_invoice_date), t.x_source_period_id.x_name, rpct(t.x_tier_payout_rate),
            dstr(t.x_payment_date), fmt(a[0]), fmt(a[0] * t.x_tier_payout_rate)))
    if not prior_paid_tx:
        L.append('    (tidak ada)')
    L.append('    = Paid Prior Month: %s' % fmt(paid_prior))
    skipped_prior = Tx.search([
        ('x_employee_id', '=', emp.id),
        ('x_payment_period_id', '=', period.id),
        ('x_source_period_id', '!=', period.id),
        ('x_transaction_type', '=', 'invoice'),
        ('x_state', '!=', 'reversed')]) - prior_paid_tx
    if skipped_prior:
        L.append('    Lunas di %s tapi TIDAK dibayar:' % pname)
        for t in skipped_prior.sorted('x_invoice_date'):
            if t.x_is_downpayment:
                why = 'baris Down Payment'
            elif not t.x_is_discount_eligible:
                why = 'diskon %s%% di atas batas' % num(t.x_discount, 1)
            else:
                why = 'bulan asal (%s) tidak punya tier / Tier 0 untuk karyawan ini' % t.x_source_period_id.x_name
            L.append('    %-16s %s %18s  %s' % (tx_ref(t), dstr(t.x_invoice_date), fmt(t.x_base_amount), why))
    L.append('')
    L.append('[7] PAYOUT INDIVIDU')
    L.append('    Incentive Payout Current Month  = %s x %s = %s' % (fmt(paid_current), rpct(rate), fmt(payout_current)))
    L.append('    Incentive Payout Previous Month = jumlah [6], rate bulan asal masing-masing = %s' % fmt(payout_prior))
    L.append('    Bonus Payout                    = %s x %s = %s' % (fmt(paid_bonus), rpct(rule.x_bonus_rate), fmt(payout_bonus)))
    if only_payout:
        L.append('')
        L.append('[8] BRANCH PAYOUT tidak dihitung ulang oleh Recompute (tetap %s).' % fmt(payout.x_branch_payout))
    logged[payout.id] = True

    pt = primary_team(emp)
    payout.write({
        'x_branch_id': pt[0].id or False,
        'x_business_type': pt[1] or False,
        'x_target_incentive': t_inc,
        'x_target_bonus': t_bon,
        'x_gross_sales': gross,
        'x_sales_return': returns,
        'x_net_sales': net,
        'x_achievement_pct': achievement,
        'x_tier_id': tier.id or False,
        'x_tier_level': tier.x_level if tier else 0,
        'x_payout_rate': rate,
        'x_eligible_incentive': elig_inc,
        'x_eligible_bonus': elig_bon,
        'x_excluded_discount': excluded,
        'x_paid_current_month': paid_current,
        'x_paid_prior_month': paid_prior,
        'x_paid_bonus': paid_bonus,
        'x_payout_current': payout_current,
        'x_payout_prior': payout_prior,
        'x_payout_bonus': payout_bonus,
        'x_computation_log': '\n'.join(L),
    })

# ---------------------------------------------------------------------
# 5. Branch payout: pool = team's payout_current, split by branch FTE,
#    x branch tier rate. Global members (e.g. Pak Kenny) join every branch.
#    Branch FTE = average over the period from the Designation & Team History,
#    so a promotion in mid-month weighs each part at its own FTE.
#    Somebody who moved team in the month is in BOTH pools: FTE weight and the
#    share of their Payout Current that enters each pool follow the days spent
#    in that team. One line per (payout, team) is kept in "Branch Payout per
#    Team", so calculating one team never drops the other team's part; the
#    payout's Branch Payout is the sum of its lines.
if not only_payout:
    # ---------------------------------------------------------------------
    global_members = Employee.search([
        ('x_is_global_branch_member', '=', True),
        ('x_incentive_designation_id', '!=', False)])
    branch_touch = {}     # employee id -> [payout, is global member]
    for bt in (only_bt or period.x_branch_target_ids):
        if is_closed(bt) and not only_bt:
            continue
        branch = bt.x_branch_id
        team = Employee
        for e in team_candidates(branch, bt.x_business_type):
            if (e.x_branch_incentive_eligible and is_active_on(e, period.x_date_start)
                    and team_stats(e, branch, bt.x_business_type, period.x_date_start,
                                   period.x_date_end, 'x_fte_branch')[0]):
                team |= e
        btx = Tx.search([
            ('x_branch_id', '=', branch.id),
            ('x_business_type', '=', bt.x_business_type),
            ('x_source_period_id', '=', period.id),
            ('x_state', '!=', 'reversed')])
        b_gross = sum(btx.filtered(
            lambda t: t.x_transaction_type == 'invoice').mapped('x_base_amount'))
        b_returns = abs(sum(btx.filtered(
            lambda t: t.x_transaction_type == 'refund').mapped('x_base_amount')))
        b_net = b_gross - b_returns
        b_ach = (b_net / bt.x_amount_total) if bt.x_amount_total else 0.0
        b_tier = get_tier(rule, b_ach, False)
        b_rate = tier_rate(b_tier)

        # (payout, employee, FTE weight in this pool, is global member,
        #  share of the employee's Payout Current that enters this pool)
        team_data = []
        for e in team:
            p = get_payout(e)
            touched |= p
            if p.x_is_frozen:
                continue
            ts = team_stats(e, branch, bt.x_business_type, period.x_date_start,
                            period.x_date_end, 'x_fte_branch')
            worked = team_stats(e, False, False, period.x_date_start,
                                period.x_date_end, 'x_fte_branch')[0]
            ratio = (ts[0] / worked) if worked else 1.0
            team_data.append((p, e, ts[1] * ratio, False, ratio))
        for e in global_members:
            if e in team:
                continue
            gs = team_stats(e, False, False, period.x_date_start,
                            period.x_date_end, 'x_fte_branch')
            if not gs[1]:
                continue
            p = get_payout(e)
            touched |= p
            if p.x_is_frozen:
                continue
            team_data.append((p, e, gs[1], True, 1.0))
        # lines of this team for people who are no longer in it
        in_pool = Payout
        for d in team_data:
            in_pool |= d[0]
        for old in BLine.search([('x_branch_target_id', '=', bt.id)]):
            if old.x_payout_id not in in_pool and not old.x_payout_id.x_is_frozen:
                branch_touch[old.x_payout_id.x_employee_id.id] = [old.x_payout_id, False]
                old.unlink()
        if not team_data:
            continue

        pool = sum([d[0].x_payout_current * d[4] for d in team_data])
        total_fte = sum([d[2] for d in team_data])
        # Computation Log: where the branch figures come from
        by_emp = {}
        order = []
        for t in btx:
            if t.x_employee_id.id not in by_emp:
                by_emp[t.x_employee_id.id] = [t.x_employee_id.name, 0.0]
                order.append(t.x_employee_id.id)
            by_emp[t.x_employee_id.id][1] += t.x_base_amount
        B = ['', '[8] BRANCH PAYOUT - %s %s' % (branch.x_name, (bt.x_business_type or '').upper())]
        B.append('    Branch Target: %s' % fmt(bt.x_amount_total))
        B.append('    Branch Net Sales = penjualan bersih semua orang di cabang ini:')
        for k in order:
            B.append('      %-34s %18s' % (by_emp[k][0][:34], fmt(by_emp[k][1])))
        B.append('      = %s' % fmt(b_net))
        B.append('    Achievement cabang = %s / %s = %s -> %s, rate %s' % (
            fmt(b_net), fmt(bt.x_amount_total), pct(b_ach), b_tier.x_name if b_tier else 'Tier 0', rpct(b_rate)))
        B.append('    Tim yang ikut (aktif pada %s) dan Payout Current-nya:' % dstr(period.x_date_start))
        B.append('    (FTE = rata-rata tertimbang hari kerja di team ini, dari Designation & Team History)')
        for d in team_data:
            B.append('      %-34s FTE %5s  %18s%s%s' % (
                d[1].name[:34], num(d[2]), fmt(d[0].x_payout_current * d[4]),
                '  (Global Branch Member)' if d[3] else '',
                ('  (%s%% dari Payout Current %s: pindah team)' % (
                    num(d[4] * 100, 1), fmt(d[0].x_payout_current))) if d[4] < 1.0 else ''))
        B.append('    Pool = jumlah Payout Current tim = %s    Total FTE = %s' % (fmt(pool), num(total_fte)))
        for d in team_data:
            share = (d[2] / total_fte) if total_fte else 0.0
            #sebelum tgl 14 Dec
            #bp = pool * share * b_rate
            #sesudah
            if b_rate:
                bp = pool * share
            else:
                bp = 0
            formula = '    Branch Payout = %s x %s / %s x %s = %s' % (
                fmt(pool), num(d[2]), num(total_fte), rpct(b_rate), fmt(bp))
            line_vals = {
                'x_payout_id': d[0].id,
                'x_branch_target_id': bt.id,
                'x_branch_target': bt.x_amount_total,
                'x_net_sales': b_net,
                'x_achievement_pct': b_ach,
                'x_tier_id': b_tier.id or False,
                'x_payout_rate': b_rate,
                'x_pool': pool,
                'x_fte': d[2],
                'x_fte_share': share,
                'x_amount': bp,
                'x_log': '\n'.join(B + [formula]),
            }
            line = BLine.search([
                ('x_payout_id', '=', d[0].id), ('x_branch_target_id', '=', bt.id)], limit=1)
            if line:
                line.write(line_vals)
            else:
                BLine.create(line_vals)
            branch_touch[d[1].id] = [d[0], d[3]]

    # One write per person: the payout shows the sum of its team lines, and the
    # figures of the team it ends the period in.
    for key in branch_touch:
        bpay = branch_touch[key][0]
        lines = BLine.search([('x_payout_id', '=', bpay.id)])
        if not lines:
            bpay.write({'x_branch_payout': 0.0})
            continue
        total = sum(lines.mapped('x_amount'))
        pt = primary_team(bpay.x_employee_id)
        main = lines[:1]
        for l in lines:
            if (l.x_branch_target_id.x_branch_id == pt[0]
                    and l.x_branch_target_id.x_business_type == pt[1]):
                main = l
        if logged.get(bpay.id):
            base_log = bpay.x_computation_log
        elif branch_touch[key][1]:
            base_log = 'Global Branch Member: ikut branch payout di setiap cabang.'
        else:
            base_log = 'Tidak ada target individual di %s -- hanya branch payout.' % period.x_name
        parts = [base_log]
        for l in lines:
            parts.append(l.x_log or '')
        if len(lines) > 1:
            parts.append('')
            parts.append('    Total Branch Payout semua team = %s' % fmt(total))
        bpay.write({
            'x_computation_log': '\n'.join(parts),
            'x_branch_target': main.x_branch_target,
            'x_branch_net_sales': main.x_net_sales,
            'x_branch_achievement_pct': main.x_achievement_pct,
            'x_branch_tier_id': main.x_tier_id.id or False,
            'x_branch_tier_level': main.x_tier_id.x_level if main.x_tier_id else 0,
            'x_branch_payout_rate': main.x_payout_rate,
            'x_branch_eligible': main.x_pool,
            'x_branch_paid': main.x_pool * main.x_fte_share,
            'x_branch_pool': main.x_pool,
            'x_branch_fte': main.x_fte,
            'x_branch_fte_share': main.x_fte_share,
            'x_branch_payout': total,
        })

# ---------------------------------------------------------------------
# 6. Totals, then state
# ---------------------------------------------------------------------
for p in touched:
    if p.x_is_frozen:
        continue
    p.write({
        'x_target_total': p.x_target_incentive + p.x_target_bonus,
        'x_is_mixed': bool(p.x_target_bonus),
        'x_incentive_payout': p.x_payout_prior + p.x_payout_current,
        'x_total_payout': (p.x_payout_current + p.x_payout_prior
                           + p.x_payout_bonus + p.x_branch_payout),
        'x_is_eligible': bool(p.x_tier_level > 0 or p.x_branch_tier_level > 0),
    })

if only_payout:
    pass    # a recompute leaves the period / branch state alone
elif only_bt:
    only_bt.write({'x_state': 'calculated'})
else:
    period.write({'x_state': 'calculated'})
