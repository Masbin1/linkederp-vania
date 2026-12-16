# Server Action : "VIF: Sync Current Designation"
#                 Model: x_incentive_designation_history
# A promotion or team move entered in advance (From = a future date) only
# reaches the employee record when that date arrives. Schedule this once a day:
# Settings > Technical > Scheduled Actions > New, Action To Do = Execute
# Existing Action, pick this one (Model = Incentive Designation History).
# Payroll maths never reads the employee's designation or team -- it reads the
# history -- so this only keeps the employee form, eligibility flags and the
# "today" FTE figures current.
today = datetime.date.today()
History = env['x_incentive_designation_history']
changed = 0
emps = History.search([]).mapped('x_employee_id')
for emp in emps:
    rows = History.search([
        ('x_employee_id', '=', emp.id), ('x_date_from', '<=', today)],
        order='x_date_from desc')
    for row in rows:
        if not row.x_date_to or row.x_date_to >= today:
            vals = {}
            if emp.x_incentive_designation_id != row.x_designation_id:
                vals['x_incentive_designation_id'] = row.x_designation_id.id
            if row.x_branch_id and emp.x_incentive_branch_id != row.x_branch_id:
                vals['x_incentive_branch_id'] = row.x_branch_id.id
            if row.x_business_type and emp.x_incentive_business_type != row.x_business_type:
                vals['x_incentive_business_type'] = row.x_business_type
            if vals:
                emp.write(vals)
                changed += 1
            break
action = {
    'type': 'ir.actions.client', 'tag': 'display_notification',
    'params': {'title': 'Designation sync done',
               'message': '%s employees updated.' % changed,
               'type': 'success', 'sticky': False},
}
