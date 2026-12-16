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
#   bonus pool = HANYA dari porsi seat karyawan yang resign / pindah team di
#                periode ini dan tidak terisi pengganti, dibagi menurut FTE ke
#                karyawan yang bekerja penuh sebulan di team ini.
#
# Riwayat (Designation & Team History):
#   - FTE = rata-rata tertimbang hari kerja DI TEAM INI (promosi / demosi di
#     tengah bulan: tiap bagian bulan dengan FTE jabatannya).
#   - proration = hari di team ini / hari periode. Karyawan yang pindah team
#     di tengah bulan muncul di cascade kedua team, masing-masing dengan
#     proporsi harinya. Team = cabang + tipe bisnis.
#   - Carry-forward karyawan hanya ditambahkan di team tempat ia berada pada
#     hari terakhir periode (supaya tidak terhitung dua kali).
#   Tanpa riwayat: team dan jabatan saat ini (perilaku lama).
# =====================================================================
Employee = env['hr.employee']
Hist = env['x_incentive_designation_history']
BranchTarget = env['x_incentive_branch_target']
Target = env['x_incentive_target']
Line = env['x_incentive_cascade_line']

wiz = record
period = wiz.x_period_id
if not wiz.x_branch_ids:
    raise UserError('Select at least one branch.')
PERIOD_DAYS = (period.x_date_end - period.x_date_start).days + 1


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


def team_candidates(branch, btype):
    """Employees with at least one history row in this team during the period,
    plus employees without history whose current team it is."""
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


def left_date(a):
    """Last day in this team when that is inside the period (resigned or moved
    away); otherwise the resignation date (False / a later date)."""
    if a[4] and a[4] < period.x_date_end:
        return a[4]
    return a[0].x_incentive_date_end


def join_date(a):
    """First day in this team when that is after the period start (hired or
    moved in); otherwise the hire date."""
    if a[3] and a[3] > period.x_date_start:
        return a[3]
    return a[0].x_incentive_date_start


def left_in_period(a):
    d = left_date(a)
    return bool(d) and period.x_date_start <= d <= period.x_date_end


def carry_forward(emp):
    """Carry-forward of this employee from earlier LOCKED months of the same rule,
    whichever team the employee was in then."""
    if not period.x_rule_id:
        return 0.0
    prior = Target.search([
        ('x_employee_id', '=', emp.id),
        ('x_target_type', '=', 'incentive'),
        ('x_period_id.x_date_end', '<', period.x_date_start),
        ('x_period_id.x_rule_id', '=', period.x_rule_id.id),
        ('x_carry_forward_amount', '>', 0.0)])
    total = 0.0
    for t in prior:
        bt = t.x_branch_target_id
        if not bt:
            bt = BranchTarget.search([
                ('x_period_id', '=', t.x_period_id.id),
                ('x_branch_id', '=', t.x_branch_id.id),
                ('x_business_type', '=', t.x_business_type)], limit=1)
        if bt and bt.x_state == 'locked':
            total += t.x_carry_forward_amount
    return total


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
    active = []    # (emp, fte, prorate, first day in team, last day in team)
    vacant = []    # hanya informasi; tidak masuk penyebut maupun bonus
    for emp in team_candidates(branch, wiz.x_business_type):
        desig = emp.x_incentive_designation_id
        if not desig or desig.x_name == 'Support':
            continue
        gap = history_gap_days(emp, period.x_date_start, period.x_date_end)
        if gap:
            raise UserError(
                'Designation History %s menyisakan %s hari kerja di %s tanpa jabatan / team. '
                'Perbaiki di Employee > Sales Incentive > Designation History, '
                'lalu jalankan Preview lagi.' % (emp.name, gap, period.x_name))
        st = team_stats(emp, branch, wiz.x_business_type,
                        period.x_date_start, period.x_date_end, fte_field)
        if not st[0] or not st[1]:
            continue
        prorate = st[0] / PERIOD_DAYS
        if emp.x_is_vacant_slot:
            vacant.append((emp, st[1]))
            continue
        active.append((emp, st[1], prorate, st[2], st[3]))

    if not active:
        raise UserError('No eligible salesperson found for %s / %s.'
                        % (branch.x_name, (wiz.x_business_type or '').upper()))

    # --- 2. Susun seat: yang keluar team + penggantinya = 1 seat ---------
    by_id = {}
    for a in active:
        by_id[a[0].id] = a
    leavers = sorted([a for a in active if left_date(a)],
                     key=lambda a: left_date(a))
    joiners = sorted([a for a in active if join_date(a)],
                     key=lambda a: join_date(a))
    succ = {}
    claimed = set()
    for lv in leavers:
        leaver = lv[0]
        for jn in joiners:
            joiner = jn[0]
            if (joiner.id in claimed or joiner.id == leaver.id
                    or join_date(jn) <= left_date(lv)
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

    # --- 4. Bonus pool: hanya porsi seat yang kosong karena keluar -------
    bonus_pool = 0.0
    for chain in seats:
        if not any(left_in_period(c) for c in chain):
            continue
        covered = sum(c[2] for c in chain)
        uncovered = max(0.0, 1.0 - covered)
        if uncovered:
            bonus_pool += per_fte * chain[0][1] * uncovered

    full_month = [a for a in active
                  if a[2] >= 1.0 and not left_in_period(a)]
    full_fte = sum(a[1] for a in full_month)
    bonus_by_emp = {}
    if wiz.x_redistribute_vacant and bonus_pool and full_fte:
        for a in full_month:
            bonus_by_emp[a[0].id] = bonus_pool * a[1] / full_fte

    # --- 5. Buat baris preview -------------------------------------------
    for a in active:
        emp = a[0]
        fte = a[1]
        prorate = a[2]
        base = per_fte * fte * prorate
        # carry-forward: only in the team the employee ends the period in
        segs = team_segments(emp, period.x_date_start, period.x_date_end)
        cf = 0.0
        if not segs or (segs[-1][0] == branch and segs[-1][1] == wiz.x_business_type):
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
