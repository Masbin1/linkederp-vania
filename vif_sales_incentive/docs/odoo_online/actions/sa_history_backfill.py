# Server Action : "VIF: Backfill Designation History"   Model: hr.employee
# Run ONCE after the history model is created (Employees list -> select all ->
# Action menu; or leave the selection empty from a server action's Run button).
# Gives every employee that has a designation but no history one open row:
# the current designation, starting on the Effective Target Start date
# (01-01-2000 when that is empty). Nothing already calculated changes, because
# every past period was calculated with this same designation.
History = env['x_incentive_designation_history'].with_context(vif_backfill=True)
emps = records or env['hr.employee'].search([('x_incentive_designation_id', '!=', False)])
created = 0
for emp in emps:
    if not emp.x_incentive_designation_id or emp.x_incentive_history_ids:
        continue
    History.create({
        'x_employee_id': emp.id,
        'x_designation_id': emp.x_incentive_designation_id.id,
        'x_date_from': emp.x_incentive_date_start or datetime.date(2000, 1, 1),
        'x_note': 'Backfilled from the current designation.'})
    created += 1
action = {
    'type': 'ir.actions.client', 'tag': 'display_notification',
    'params': {'title': 'Backfill done',
               'message': '%s employees got a first designation row.' % created,
               'type': 'success', 'sticky': False},
}
