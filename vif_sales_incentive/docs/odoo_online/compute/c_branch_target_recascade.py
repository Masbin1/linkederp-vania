# Field  : x_incentive_branch_target.x_recascade_reason   (not stored)
# Depends: x_state, x_period_id, x_branch_id, x_business_type
#
# Has the team changed since the targets were cascaded? Somebody's working
# days moved (resignation / join date entered), somebody's designation moved
# (promotion / demotion entered in the Designation History), the history has
# a gap, or a new person has no target row yet. The Calculate buttons refuse
# to run while this is set.


def proration(emp, p):
    start = max(emp.x_incentive_date_start or p.x_date_start, p.x_date_start)
    end = min(emp.x_incentive_date_end or p.x_date_end, p.x_date_end)
    if end < start:
        return 0.0
    total = (p.x_date_end - p.x_date_start).days + 1
    return ((end - start).days + 1) / total


def fte_avg(emp, d_from, d_to, fte_field):
    cur = 0.0
    if emp.x_incentive_designation_id:
        cur = emp.x_incentive_designation_id[fte_field]
    start = max(emp.x_incentive_date_start or d_from, d_from)
    end = min(emp.x_incentive_date_end or d_to, d_to)
    hist = emp.x_incentive_history_ids
    if end < start or not hist:
        return cur
    total = 0.0
    for h in hist:
        s = max(h.x_date_from, start)
        e = min(h.x_date_to or end, end)
        if e >= s:
            total += h.x_designation_id[fte_field] * ((e - s).days + 1)
    return total / ((end - start).days + 1)


def history_gap_days(emp, d_from, d_to):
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


Target = self.env['x_incentive_target']
Employee = self.env['hr.employee']
for record in self:
    reason = False
    p = record.x_period_id
    if record.x_state != 'locked' and p and record.x_branch_id:
        targets = Target.search([
            ('x_period_id', '=', p.id),
            ('x_branch_id', '=', record.x_branch_id.id),
            ('x_business_type', '=', record.x_business_type),
            ('x_target_type', '=', 'incentive'),
        ])
        if targets:
            stale = []
            gaps = []
            for t in targets:
                emp = t.x_employee_id
                if history_gap_days(emp, p.x_date_start, p.x_date_end):
                    gaps.append(emp.name)
                    continue
                if abs(t.x_proration_ratio - proration(emp, p)) > 0.0001:
                    stale.append(emp.name)
                    continue
                # The cascade stores the individual or the branch FTE (wizard
                # scope): stale only if the stored value matches neither today.
                if t.x_source == 'rf_cascade' and t.x_fte_used:
                    f_ind = fte_avg(emp, p.x_date_start, p.x_date_end, 'x_fte_individual')
                    f_br = fte_avg(emp, p.x_date_start, p.x_date_end, 'x_fte_branch')
                    if (abs(t.x_fte_used - f_ind) > 0.0001
                            and abs(t.x_fte_used - f_br) > 0.0001):
                        stale.append(emp.name)
            if gaps:
                reason = 'Designation history has a gap for: %s' % ', '.join(gaps)
            elif stale:
                reason = 'Working days or designation changed for: %s' % ', '.join(stale)
            else:
                covered = targets.mapped('x_employee_id')
                team = Employee.search([
                    ('x_incentive_branch_id', '=', record.x_branch_id.id),
                    ('x_incentive_business_type', '=', record.x_business_type),
                ])
                joined = []
                for e in team:
                    if (e not in covered and not e.x_is_vacant_slot
                            and e.x_incentive_designation_id.x_fte_individual
                            and proration(e, p)):
                        joined.append(e.name)
                if joined:
                    reason = 'No target yet for: %s' % ', '.join(joined)
    record['x_recascade_reason'] = reason
