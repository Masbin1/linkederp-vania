# Automation Rule : "VIF: Check Designation History"
# Model           : Incentive Designation History (x_incentive_designation_history)
# Trigger         : On create and edit
#                   (When updating: Employee, Designation, From, To)
# Action          : Execute Code
#
# One row = one designation held over a date range. A promotion or demotion
# is a NEW row; the open row before it is closed automatically.
#   1. (new row, employee has no history yet) the designation the employee
#      holds today becomes the first row, ending the day before this one.
#   2. An open row (empty To) that started earlier is closed the day before.
#   3. Validate: dates, overlap, designation FTE, closed periods.
#   4. Copy the designation valid TODAY onto the employee.
# Rows made by the backfill action (context vif_backfill) skip all of this.
if env.context.get('vif_backfill'):
    records = env['x_incentive_designation_history']

History = env['x_incentive_designation_history'].with_context(vif_backfill=True)
Period = env['x_incentive_period']
today = datetime.date.today()
one_day = datetime.timedelta(days=1)

for rec in records:
    emp = rec.x_employee_id
    is_new = rec.create_date == rec.write_date
    others = History.search([('x_employee_id', '=', emp.id), ('id', '!=', rec.id)])

    # 1. first row ever for this employee: keep what they held until now
    if is_new and not others and emp.x_incentive_designation_id:
        base_from = emp.x_incentive_date_start or datetime.date(2000, 1, 1)
        if rec.x_date_from > base_from:
            History.create({
                'x_employee_id': emp.id,
                'x_designation_id': emp.x_incentive_designation_id.id,
                'x_date_from': base_from,
                'x_date_to': rec.x_date_from - one_day,
                'x_note': 'Created automatically from the current designation.'})
            others = History.search([('x_employee_id', '=', emp.id), ('id', '!=', rec.id)])

    # 2. close the open row that this one follows
    for o in others:
        if not o.x_date_to and o.x_date_from < rec.x_date_from:
            o.write({'x_date_to': rec.x_date_from - one_day})

    # 3. validation
    if rec.x_date_to and rec.x_date_to < rec.x_date_from:
        raise UserError('%s: the "To" date is before the "From" date.' % emp.name)
    des = rec.x_designation_id
    if not des.x_fte_branch and not des.x_fte_individual:
        raise UserError('Designation %s has no FTE (branch and individual are both zero).'
                        % des.x_name)
    for o in others:
        o_to = o.x_date_to or datetime.date(9999, 12, 31)
        r_to = rec.x_date_to or datetime.date(9999, 12, 31)
        if o.x_date_from <= r_to and o_to >= rec.x_date_from:
            raise UserError(
                '%s already holds %s from %s to %s. Two designations cannot '
                'overlap -- change the dates of one of them.'
                % (emp.name, o.x_designation_id.x_name, o.x_date_from,
                   o.x_date_to or 'today onward'))
    # a change of designation happens on the From date of every row except the
    # first, and on the day after To: neither may fall in a closed period
    boundaries = []
    if others.filtered(lambda o: o.x_date_from < rec.x_date_from):
        boundaries.append(rec.x_date_from)
    if rec.x_date_to:
        boundaries.append(rec.x_date_to + one_day)
    for b in boundaries:
        closed = Period.search([
            ('x_date_start', '<=', b), ('x_date_end', '>=', b),
            ('x_state', 'in', ('approved', 'locked'))], limit=1)
        if closed:
            raise UserError(
                'The designation of %s changes on %s, which is inside period %s '
                '(%s). Reset that period first, or make the change effective in an '
                'open period.' % (emp.name, b, closed.x_name, closed.x_state))

    # 4. employee shows the designation valid today
    rows = History.search([
        ('x_employee_id', '=', emp.id), ('x_date_from', '<=', today)],
        order='x_date_from desc')
    for row in rows:
        if not row.x_date_to or row.x_date_to >= today:
            if emp.x_incentive_designation_id != row.x_designation_id:
                emp.write({'x_incentive_designation_id': row.x_designation_id.id})
            break
