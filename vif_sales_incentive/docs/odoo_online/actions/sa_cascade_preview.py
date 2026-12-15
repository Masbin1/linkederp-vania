# =====================================================================
# Server Action : "VIF: Cascade Preview"   (nama harus persis sama --
#                 Cascade Apply mencari action ini berdasarkan nama)
# Model         : Cascade Branch Target (x_incentive_cascade)
#
# Rumus per cabang:
#   total_fte  = jumlah FTE seat yang terisi karyawan aktif di periode
#                (tanpa proration; vacant slot, karyawan yang sudah keluar
#                 sebelum periode, dan selisih ideal size TIDAK dihitung)
#   base       = target cabang x fte / total_fte x proration
#   total      = base + carry-forward + bonus
#   bonus pool = HANYA dari porsi seat karyawan yang resign di periode ini
#                dan tidak terisi pengganti, dibagi menurut FTE ke karyawan
#                yang bekerja penuh sebulan dan tidak resign.
#
# FTE karyawan = rata-rata tertimbang hari kerja di periode, dibaca dari
# Designation History. Promosi / demosi di tengah bulan: tiap bagian bulan
# dihitung dengan FTE jabatannya sendiri. Tanpa riwayat: jabatan saat ini.
# =====================================================================
Employee = env['hr.employee']
BranchTarget = env['x_incentive_branch_target']
Target = env['x_incentive_target']
Line = env['x_incentive_cascade_line']

wiz = record
period = wiz.x_period_id
if not wiz.x_branch_ids:
    raise UserError('Select at least one branch.')


def proration(emp):
    start = max(emp.x_incentive_date_start or period.x_date_start, period.x_date_start)
    end = min(emp.x_incentive_date_end or period.x_date_end, period.x_date_end)
    if end < start:
        return 0.0
    total = (period.x_date_end - period.x_date_start).days + 1
    return ((end - start).days + 1) / total


def fte_avg(emp, d_from, d_to, fte_field):
    """Average FTE over the days emp works inside [d_from, d_to], read from the
    designation history (fte_field = 'x_fte_individual' or 'x_fte_branch').
    No history, or no working day in the window: the current designation."""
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
    """Working days inside [d_from, d_to] that no designation-history row covers."""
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


def resigned_in_period(emp):
    d = emp.x_incentive_date_end
    return bool(d) and period.x_date_start <= d <= period.x_date_end


def carry_forward(emp):
    """Carry-forward milik karyawan dari bulan LOCKED sebelumnya pada rule yang sama."""
    if not period.x_rule_id:
        return 0.0
    locked_periods = BranchTarget.search([
        ('x_branch_id', '=', emp.x_incentive_branch_id.id),
        ('x_business_type', '=', emp.x_incentive_business_type),
        ('x_state', '=', 'locked'),
        ('x_period_id.x_date_end', '<', period.x_date_start),
        ('x_period_id.x_rule_id', '=', period.x_rule_id.id),
    ]).mapped('x_period_id')
    if not locked_periods:
        return 0.0
    prior = Target.search([
        ('x_employee_id', '=', emp.id),
        ('x_target_type', '=', 'incentive'),
        ('x_period_id', 'in', locked_periods.ids),
        ('x_carry_forward_amount', '>', 0.0)])
    return sum(prior.mapped('x_carry_forward_amount'))


# --- Validasi: setiap cabang harus punya Branch Target -------------------
bts = BranchTarget
missing = []
for branch in wiz.x_branch_ids:
    bt = BranchTarget.search([
        ('x_period_id', '=', period.id),
        ('x_branch_id', '=', branch.id),
        ('x_business_type', '=', wiz.x_business_type)], limit=1)
    if bt:
        bts |= bt
    else:
        missing.append(branch.x_name)
if missing:
    raise UserError('No Branch Target for %s in %s. Enter the rolling forecast '
                    'under Branch Targets first.' % (', '.join(missing), period.x_name))

wiz.x_line_ids.unlink()
carry_total = 0.0
fte_field = 'x_fte_individual' if wiz.x_scope == 'individual' else 'x_fte_branch'

for bt in bts:
    branch = bt.x_branch_id
    target_amount = bt.x_amount

    # --- 1. Pisahkan populasi: active / vacant ---------------------------
    active = []    # (emp, fte, prorate)
    vacant = []    # hanya informasi; tidak masuk penyebut maupun bonus
    for emp in Employee.search([
            ('x_incentive_branch_id', '=', branch.id),
            ('x_incentive_business_type', '=', wiz.x_business_type)]):
        # Sudah keluar sebelum periode / belum masuk sampai akhir periode
        if emp.x_incentive_date_end and emp.x_incentive_date_end < period.x_date_start:
            continue
        if emp.x_incentive_date_start and emp.x_incentive_date_start > period.x_date_end:
            continue
        desig = emp.x_incentive_designation_id
        if not desig or desig.x_name == 'Support':
            continue
        gap = history_gap_days(emp, period.x_date_start, period.x_date_end)
        if gap:
            raise UserError(
                'Designation History %s menyisakan %s hari kerja di %s tanpa jabatan. '
                'Perbaiki di Employee > Sales Incentive > Designation History, '
                'lalu jalankan Preview lagi.' % (emp.name, gap, period.x_name))
        fte = fte_avg(emp, period.x_date_start, period.x_date_end, fte_field)
        if not fte:
            continue
        prorate = proration(emp)
        if emp.x_is_vacant_slot or not prorate:
            vacant.append((emp, fte))
            continue
        active.append((emp, fte, prorate))

    if not active:
        raise UserError('No eligible salesperson found for %s / %s.'
                        % (branch.x_name, (wiz.x_business_type or '').upper()))

    # --- 2. Susun seat: karyawan resign + penggantinya = 1 seat ----------
    by_id = {}
    for a in active:
        by_id[a[0].id] = a
    leavers = sorted([a for a in active if a[0].x_incentive_date_end],
                     key=lambda a: a[0].x_incentive_date_end)
    joiners = sorted([a for a in active if a[0].x_incentive_date_start],
                     key=lambda a: a[0].x_incentive_date_start)
    succ = {}
    claimed = set()
    for lv in leavers:
        leaver = lv[0]
        for jn in joiners:
            joiner = jn[0]
            if (joiner.id in claimed or joiner.id == leaver.id
                    or joiner.x_incentive_date_start <= leaver.x_incentive_date_end
                    or joiner.x_incentive_designation_id != leaver.x_incentive_designation_id):
                continue
            succ[leaver.id] = joiner.id
            claimed.add(joiner.id)
            break
    seats = []
    for a in active:
        if a[0].id in claimed:
            continue
        chain = [a]
        cur = a[0].id
        while cur in succ:
            cur = succ[cur]
            chain.append(by_id[cur])
        seats.append(chain)

    # --- 3. Penyebut: FTE seat terisi, tanpa proration -------------------
    total_fte = sum(chain[0][1] for chain in seats)
    if not total_fte:
        raise UserError('Total FTE is zero for %s.' % branch.x_name)
    per_fte = target_amount / total_fte

    # --- 4. Bonus pool: hanya porsi seat yang kosong karena resign -------
    bonus_pool = 0.0
    for chain in seats:
        if not any(resigned_in_period(c[0]) for c in chain):
            continue
        covered = sum(c[2] for c in chain)
        uncovered = max(0.0, 1.0 - covered)
        if uncovered:
            bonus_pool += per_fte * chain[0][1] * uncovered

    full_month = [a for a in active
                  if a[2] >= 1.0 and not resigned_in_period(a[0])]
    full_fte = sum(a[1] for a in full_month)
    bonus_by_emp = {}
    if wiz.x_redistribute_vacant and bonus_pool and full_fte:
        for a in full_month:
            bonus_by_emp[a[0].id] = bonus_pool * a[1] / full_fte

    # --- 5. Buat baris preview -------------------------------------------
    for emp, fte, prorate in active:
        base = per_fte * fte * prorate
        cf = carry_forward(emp)
        bonus = bonus_by_emp.get(emp.id, 0.0)
        carry_total += cf
        Line.create({
            'x_cascade_id': wiz.id,
            'x_branch_target_id': bt.id,
            'x_branch_id': branch.id,
            'x_employee_id': emp.id,
            'x_designation_id': emp.x_incentive_designation_id.id,
            'x_fte': fte,
            'x_proration': prorate,
            'x_base_amount': base,
            'x_carry_forward_amount': cf,
            'x_bonus_amount': bonus,
            'x_incentive_amount': base + cf + bonus,
        })

wiz.write({'x_carry_forward_total': carry_total})
