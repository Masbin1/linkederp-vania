# Server Action : "VIF: Backfill Designation History"   Model: hr.employee
# Run ONCE after the history model is created, and AGAIN after the team fields
# (Sales Branch / Business Type) were added to it (Employees list -> select all
# -> Action menu; or leave the selection empty from the server action's Run).
#   - an employee with a designation but no history gets one open row: the
#     current designation AND team, starting on the Effective Target Start date
#     (01-01-2000 when that is empty);
#   - history rows made before the team fields existed get the employee's
#     current team filled in.
# Nothing already calculated changes: every past period was calculated with
# this same designation and team.
History = env['x_incentive_designation_history'].with_context(vif_backfill=True)
emps = records or env['hr.employee'].search([('x_incentive_designation_id', '!=', False)])
created = 0
filled = 0
for emp in emps:
    if emp.x_incentive_history_ids:
        for row in emp.x_incentive_history_ids:
            vals = {}
            if not row.x_branch_id and emp.x_incentive_branch_id:
                vals['x_branch_id'] = emp.x_incentive_branch_id.id
            if not row.x_business_type and emp.x_incentive_business_type:
                vals['x_business_type'] = emp.x_incentive_business_type
            if vals:
                row.with_context(vif_backfill=True).write(vals)
                filled += 1
        continue
    if not emp.x_incentive_designation_id:
        continue
    History.create({
        'x_employee_id': emp.id,
        'x_designation_id': emp.x_incentive_designation_id.id,
        'x_branch_id': emp.x_incentive_branch_id.id or False,
        'x_business_type': emp.x_incentive_business_type or False,
        'x_date_from': emp.x_incentive_date_start or datetime.date(2000, 1, 1),
        'x_note': 'Backfilled from the current designation and team.'})
    created += 1
action = {
    'type': 'ir.actions.client', 'tag': 'display_notification',
    'params': {'title': 'Backfill done',
               'message': '%s employees got a first row, %s existing rows got a team.'
                          % (created, filled),
               'type': 'success', 'sticky': False},
}
