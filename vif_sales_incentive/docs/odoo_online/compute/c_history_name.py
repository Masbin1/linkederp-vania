# Field  : x_incentive_designation_history.x_name
# Depends: x_employee_id.name, x_designation_id.x_name, x_branch_id.x_name, x_date_from
for record in self:
    record['x_name'] = '%s - %s / %s (from %s)' % (
        record.x_employee_id.name or '',
        record.x_designation_id.x_name or '',
        record.x_branch_id.x_name or '-',
        record.x_date_from or '')
