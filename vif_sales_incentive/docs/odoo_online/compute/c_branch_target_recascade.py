# Field  : x_incentive_branch_target.x_recascade_reason   (not stored)
# Depends: x_state, x_period_id, x_branch_id, x_business_type
#
# Has the team changed since the targets were cascaded? Somebody's days in
# THIS team moved (resignation / join date / move to or from another team),
# somebody's designation moved, the Designation & Team History has a gap, or
# a person now in this team has no target row yet. The Calculate buttons
# refuse to run while this is set.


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


def team_candidates(branch, btype, p):
    hist = self.env['x_incentive_designation_history']
    rows = hist.search([
        ('x_branch_id', '=', branch.id), ('x_business_type', '=', btype),
        ('x_date_from', '<=', p.x_date_end),
        '|', ('x_date_to', '=', False), ('x_date_to', '>=', p.x_date_start)])
    emps = rows.mapped('x_employee_id')
    emps |= self.env['hr.employee'].search([
        ('x_incentive_branch_id', '=', branch.id),
        ('x_incentive_business_type', '=', btype),
        ('x_incentive_history_ids', '=', False)])
    blank = hist.search([
        ('x_branch_id', '=', False),
        ('x_date_from', '<=', p.x_date_end),
        '|', ('x_date_to', '=', False), ('x_date_to', '>=', p.x_date_start)])
    for e in blank.mapped('x_employee_id'):
        if e.x_incentive_branch_id == branch and e.x_incentive_business_type == btype:
            emps |= e
    return emps


Target = self.env['x_incentive_target']
for record in self:
    reason = False
    p = record.x_period_id
    if record.x_state != 'locked' and p and record.x_branch_id:
        period_days = (p.x_date_end - p.x_date_start).days + 1
        targets = Target.search([
            ('x_period_id', '=', p.id),
            ('x_target_type', '=', 'incentive'),
            '|', ('x_branch_target_id', '=', record.id),
            '&', ('x_branch_target_id', '=', False),
            '&', ('x_branch_id', '=', record.x_branch_id.id),
            ('x_business_type', '=', record.x_business_type)])
        if targets:
            stale = []
            gaps = []
            for t in targets:
                emp = t.x_employee_id
                if history_gap_days(emp, p.x_date_start, p.x_date_end):
                    gaps.append(emp.name)
                    continue
                st_ind = team_stats(emp, record.x_branch_id, record.x_business_type,
                                    p.x_date_start, p.x_date_end, 'x_fte_individual')
                st_br = team_stats(emp, record.x_branch_id, record.x_business_type,
                                   p.x_date_start, p.x_date_end, 'x_fte_branch')
                if abs(t.x_proration_ratio - st_ind[0] / period_days) > 0.0001:
                    stale.append(emp.name)
                    continue
                # The cascade stores the individual or the branch FTE (wizard
                # scope): stale only if the stored value matches neither today.
                if t.x_source == 'rf_cascade' and t.x_fte_used:
                    if (abs(t.x_fte_used - st_ind[1]) > 0.0001
                            and abs(t.x_fte_used - st_br[1]) > 0.0001):
                        stale.append(emp.name)
            if gaps:
                reason = 'Designation history has a gap for: %s' % ', '.join(gaps)
            elif stale:
                reason = 'Working days, team or designation changed for: %s' % ', '.join(stale)
            else:
                covered = targets.mapped('x_employee_id')
                joined = []
                for e in team_candidates(record.x_branch_id, record.x_business_type, p):
                    if e in covered or e.x_is_vacant_slot:
                        continue
                    st = team_stats(e, record.x_branch_id, record.x_business_type,
                                    p.x_date_start, p.x_date_end, 'x_fte_individual')
                    if st[0] and st[1]:
                        joined.append(e.name)
                if joined:
                    reason = 'No target yet for: %s' % ', '.join(joined)
    record['x_recascade_reason'] = reason
