from odoo import models, fields, api, exceptions
from odoo.tools import float_round
from odoo.tools.sql import table_exists


class UsulanUsulanDana(models.Model):
    _name = 'usulan.usulan.dana'
    _description = 'Usulan Dana'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_created desc'

    name = fields.Char(string='No Usulan', readonly=False, default='New')
    department_id = fields.Many2one('hr.department', string='Departemen', default=lambda self: self.env.user.employee_id.department_id.id, required=True)
    pic_id = fields.Many2one('hr.employee', string='PIC (Karyawan)', required=True)
    pic_phone = fields.Char(string='No WA PIC')
    # Pemohon sebenarnya: kalau usulan didorong dari MazTaFinance lewat API, "Created by" selalu Administrator,
    # jadi nama pemohon dikirim eksplisit. Dibuat langsung di Odoo -> otomatis user yang membuat.
    pemohon = fields.Char(string='Pemohon', copy=False, tracking=True, default=lambda self: self.env.user.name)
    pic_bank_account = fields.Char(string='Data Rekening PIC')
    tgl_usulan = fields.Date(string="Tanggal Usulan", readonly=False, default=fields.Date.context_today)
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True,
        index=True,
    )

    vendor_id = fields.Many2one('res.partner', string='Vendor', domain="[('category_id', '=', 'Vendor')]")
    # Alamat & WA otomatis ditarik dari master data res.partner, tapi masih bisa diedit manual (readonly=False)
    vendor_address = fields.Char(string='Alamat Vendor', related='vendor_id.street', readonly=False)
    vendor_phone = fields.Char(string='No WA Vendor', related='vendor_id.phone', readonly=False)

    payment_method = fields.Selection([
        ('cash', 'Kas Kecil / Tunai'),
        ('transfer', 'Transfer Bank'),
        ('va', 'Virtual Account (VA)'),
        ('ewallet', 'OVO / GoPay / Dana'),
        ('giro', 'Cek / Giro')
    ], string='Metode Payment', default='transfer')
    vendor_bank_account = fields.Char(string='No Rekening Vendor')

    date_created = fields.Datetime(string='Tgl Dibuat', default=fields.Datetime.now, readonly=True)
    description = fields.Text(string='Keterangan')
    date_submitted = fields.Datetime(string='Tgl Diajukan', readonly=True)

    # One2many ke model Lines
    line_ids = fields.One2many('usulan.usulan.dana.line', 'usulan_id', string='Detail Item')

    amount_invoice_raw = fields.Monetary(string='Nilai Invoice', compute='_compute_amount_total', store=True)
    amount_discount = fields.Monetary(string='Diskon', compute='_compute_amount_total', store=True)

    # Grand Total (Header)
    amount_dpp = fields.Monetary(string='DPP', compute='_compute_amount_total', store=True)
    amount_ppn = fields.Monetary(string='PPN(11%)', compute='_compute_amount_total', store=True)
    amount_pph = fields.Monetary(string='PPh', compute='_compute_amount_total', store=True)
    amount_total = fields.Monetary(string='Total Nilai Usulan', compute='_compute_amount_total', store=True)
    currency_id = fields.Many2one(
        'res.currency',
        compute='_compute_currency_id',
        store=True
    )
    is_ppn = fields.Boolean(string='PPN 11%', default=False, tracking=True)
    attachment_ids = fields.Many2many(
        'ir.attachment',
        string='Lampiran Invoice/Dokumen',
        help="Unggah semua dokumen pendukung di sini"
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('waiting_head', 'Waiting Head Dept'),
        ('waiting_coo', 'Waiting COO'),
        ('waiting_ceo', 'Waiting CEO'),
        ('waiting_finance', 'Waiting Finance'),
        ('approve', 'Approved'),
        ('check_tax', 'Check Tax'),
        ('plan_payment', 'Plan Payment'),
        ('rilis', 'Rilis'),
        ('reject', 'Rejected'),
        ('cancel', 'Cancelled')
    ], string='Status', default='draft', tracking=True)

    # Computed Fields untuk List View
    jenis = fields.Selection([
        ('draft', 'Draft'),
        ('usulan_dana', 'Usulan Dana')
    ], string='Jenis', compute='_compute_list_status', store=True)

    status_approval = fields.Selection([
        ('waiting', 'Menunggu'),
        ('approved', 'Approved'),
        ('rejected', 'Ditolak')
    ], string='Status Approval', compute='_compute_list_status', store=True)

    plan_payment_ids = fields.One2many('usulan.plan.payment', 'usulan_dana_id', string='Plan Payments')

    status_plan_payment = fields.Selection([
        ('waiting', 'Waiting Plan'),
        ('planned', 'Planned')
    ], string='Status Plan Payment', compute='_compute_status_plan', default='waiting')

    status_payment = fields.Selection([
        ('unpaid', 'Belum Rilis'),
        ('paid', 'Rilis')
    ], string='Status Payment', compute='_compute_status_payment', store=True)

    purchase_order_id = fields.Many2one(
        'purchase.order',
        string='PO Utama',
        domain=[('state', 'in', ['purchase', 'done'])],
        help="PO pertama dari daftar Purchase Order. Dipakai modul lain; diisi otomatis."
    )
    purchase_order_ids = fields.Many2many(
        'purchase.order',
        'usulan_dana_purchase_order_rel',
        'usulan_id',
        'purchase_order_id',
        string='Purchase Order',
        domain=[('state', 'in', ['purchase', 'done'])],
        help="Pilih satu atau lebih PO untuk mengisi usulan secara otomatis"
    )

    req_head = fields.Boolean(string='Req Head', copy=False)
    req_coo = fields.Boolean(string='Req COO', copy=False)
    req_ceo = fields.Boolean(string='Req CEO', copy=False)
    is_my_approval = fields.Boolean(
        string='Butuh Approval Saya',
        compute='_compute_is_my_approval',
        search='_search_is_my_approval'
    )
    is_advance = fields.Boolean(string="Advance")
    document_type = fields.Selection([
        ('ud', 'Usulan Dana'),
        ('uc', 'Up Country'),
    ],
        string='Tipe Dokumen',
        default='ud'
    )
    plan_payment_id = fields.Many2one(
        'usulan.plan.payment',
        string='Plan Payment'
    )
    payment_mode = fields.Selection([
        ('per_item', 'Per Item'),
        ('per_usulan', 'Per Usulan Dana'),
    ], string='Mode Termin Bayar', default='per_item', required=True, tracking=True)

    header_schedule_ids = fields.One2many(
        'usulan.payment.schedule.header',
        'usulan_id',
        string='Jadwal Pembayaran'
    )

    header_payment_summary = fields.Char(
        string='Info Termin',
        compute='_compute_header_payment_summary',
        store=True
    )

    tax_reject_reason = fields.Text(
        string='Alasan Reject Tax',
        readonly=False,
        copy=False,
        tracking=True
    )

    tax_reject = fields.Boolean(
        string='Pernah direject Tax',
        default=False,
        copy=False
    )

    can_edit_lines = fields.Boolean(
        string='Can Edit Lines',
        compute='_compute_can_edit_lines',
    )

    active = fields.Boolean(default=True)

    @api.depends_context('uid')
    def _compute_can_edit_lines(self):
        can_edit = self.env.user.has_group('custom_usulandana.group_finance')
        for record in self:
            record.can_edit_lines = can_edit

    @api.depends('header_schedule_ids', 'header_schedule_ids.date_payment')
    def _compute_header_payment_summary(self):
        for rec in self:
            schedules = rec.header_schedule_ids
            count = len(schedules)
            if count == 0:
                rec.header_payment_summary = "Belum Diset"
            elif count == 1:
                date_val = schedules[0].date_payment
                rec.header_payment_summary = (
                    f"Jatuh Tempo ({date_val.strftime('%d-%m-%Y')})"
                    if date_val else "Jatuh Tempo"
                )
            else:
                rec.header_payment_summary = f"{count}x Termin"

    @api.onchange('payment_mode')
    def _onchange_payment_mode(self):
        """Bersihkan schedule lama ketika mode diganti."""
        if self.payment_mode == 'per_usulan':
            for line in self.line_ids:
                line.payment_schedule_ids = [(5, 0, 0)]
        elif self.payment_mode == 'per_item':
            self.header_schedule_ids = [(5, 0, 0)]

    @api.depends()
    def _compute_currency_id(self):
        idr = self.env['res.currency'].search([('name', '=', 'IDR')], limit=1)
        for rec in self:
            rec.currency_id = idr

    @api.onchange('purchase_order_ids')
    def _onchange_purchase_order_ids(self):
        orders = self.purchase_order_ids
        if not orders:
            return
        first = orders[0]
        self.purchase_order_id = first
        self.vendor_id = first.partner_id.id
        self.currency_id = first.currency_id.id
        origins = ", ".join(filter(None, orders.mapped('origin')))
        self.description = (
            f"Tagihan atas PO: {', '.join(orders.mapped('name'))}" + (f" (PR: {origins})" if origins else "")
        )

        new_lines = []
        for order in orders:
            new_lines += [(0, 0, vals) for vals in self._prepare_item_lines(order)]
        self.line_ids = [(5, 0, 0)] + new_lines

        if len(orders.partner_id) > 1 or len(orders.currency_id) > 1:
            return {'warning': {
                'title': 'Vendor / mata uang PO berbeda',
                'message': 'PO yang dipilih punya vendor atau mata uang berbeda. '
                           f'Usulan Dana ini memakai vendor {first.partner_id.display_name} '
                           f'dan mata uang {first.currency_id.name}. Pastikan memang ditagihkan ke vendor yang sama.',
            }}

    def _prepare_item_lines(self, order):
        """Nilai baris Item Details dari barang-barang satu PO."""
        return [{
            'line_type': 'product',
            'purchase_order_id': order.id,
            'product_id': line.product_id.id,
            'uom_id': line.product_uom_id.id,
            'keterangan': line.name,
            'quantity': line.product_qty,
            'price_unit': line.price_unit,
            'tax_ids': [(6, 0, line.tax_ids.ids)],
        } for line in order.order_line if not line.display_type]

    def _sync_primary_po(self, from_ids=True):
        """Jaga PO Utama (PO pertama) dan daftar PO tetap sama."""
        for rec in self:
            if from_ids:
                if rec.purchase_order_id not in rec.purchase_order_ids:
                    rec.purchase_order_id = rec.purchase_order_ids[:1]
            elif rec.purchase_order_id and rec.purchase_order_id not in rec.purchase_order_ids:
                rec.purchase_order_ids = [(4, rec.purchase_order_id.id)]

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'purchase_order_ids' in fields_list and res.get('purchase_order_id') and not res.get('purchase_order_ids'):
            res['purchase_order_ids'] = [(6, 0, [res['purchase_order_id']])]
        return res

    def init(self):
        super().init()
        if table_exists(self.env.cr, 'usulan_dana_purchase_order_rel'):
            self.env.cr.execute("""
                INSERT INTO usulan_dana_purchase_order_rel (usulan_id, purchase_order_id)
                SELECT u.id, u.purchase_order_id FROM usulan_usulan_dana u
                WHERE u.purchase_order_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM usulan_dana_purchase_order_rel r
                      WHERE r.usulan_id = u.id AND r.purchase_order_id = u.purchase_order_id)
            """)

    def _apply_ppn_to_lines(self):
        for record in self:
            tax_11 = self.env['account.tax'].search([
                ('type_tax_use', '=', 'purchase'),
                ('name', 'ilike', '11%'),
                ('company_id', '=', record.company_id.id or self.env.company.id),
            ], limit=1)

            if record.is_ppn and not tax_11:
                raise exceptions.UserError(
                    "Pajak PPN 11% tidak ditemukan di sistem!\n"
                    "Pastikan pajak Pembelian 11% sudah tersedia."
                )

            for line in record.line_ids:
                if record.is_ppn:
                    if line.is_ppn_exempt:
                        line.tax_ids = [(5, 0, 0)]
                    else:
                        line.tax_ids = [(6, 0, tax_11.ids)]
                else:
                    line.tax_ids = [(5, 0, 0)]

    @api.onchange('is_ppn')
    def _onchange_is_ppn(self):
        self._apply_ppn_to_lines()

    def write(self, vals):
        res = super().write(vals)

        if 'is_ppn' in vals:
            self._apply_ppn_to_lines()

        if not self.env.context.get('skip_po_sync') and ('purchase_order_ids' in vals or 'purchase_order_id' in vals):
            self.with_context(skip_po_sync=True)._sync_primary_po(from_ids='purchase_order_ids' in vals)

        return res

    def _compute_is_my_approval(self):
        for record in self:
            user = self.env.user
            is_head = user.has_group('custom_usulandana.group_head_dept')
            is_coo = user.has_group('custom_usulandana.group_coo')
            is_ceo = user.has_group('custom_usulandana.group_ceo')
            is_finance = user.has_group('custom_usulandana.group_finance')

            record.is_my_approval = False
            if record.state == 'waiting_head' and is_head:
                record.is_my_approval = True
            elif record.state == 'waiting_coo' and is_coo:
                record.is_my_approval = True
            elif record.state == 'waiting_ceo' and is_ceo:
                record.is_my_approval = True
            elif record.state == 'waiting_finance' and is_finance:
                record.is_my_approval = True

    @api.depends('plan_payment_ids')
    def _compute_status_plan(self):
        for record in self:
            if record.plan_payment_ids:
                record.status_plan_payment = 'planned'
            else:
                record.status_plan_payment = 'waiting'

    @api.depends('plan_payment_ids.state')
    def _compute_status_payment(self):
        for rec in self:
            if not rec.plan_payment_ids:
                rec.status_payment = 'unpaid'
                continue

            plan_states = rec.plan_payment_ids.mapped('state')

            if plan_states and all(state == 'rilis' for state in plan_states):
                rec.status_payment = 'paid'

                if rec.state in ('approve', 'plan_payment'):
                    rec.state = 'rilis'
            else:
                rec.status_payment = 'unpaid'

    def _search_is_my_approval(self, operator, value):
        """ Fungsi ini dipanggil Odoo saat user mengklik filter 'Menunggu Persetujuan Saya' """
        user = self.env.user
        is_finance = user.has_group('custom_usulandana.group_finance')

        if operator == '=' and value is True:
            # Jika user adalah Finance, tampilkan SEMUA yang bukan draft/cancel
            if is_finance:
                return [('state', 'not in', ['draft', 'cancel', 'reject'])]

            # Jika bukan finance, filter sesuai jabatan masing-masing
            valid_states = []
            if user.has_group('custom_usulandana.group_head_dept'):
                valid_states.append('waiting_head')
            if user.has_group('custom_usulandana.group_coo'):
                valid_states.append('waiting_coo')
            if user.has_group('custom_usulandana.group_ceo'):
                valid_states.append('waiting_ceo')

            return [('state', 'in', valid_states)]

        return []

    @api.depends('line_ids.price_subtotal', 'line_ids.ppn_amount', 'line_ids.grand_total',
                 'line_ids.price_raw', 'line_ids.discount_amount',
                 'line_ids.currency_id', 'line_ids.today_rate', 'line_ids.pph_effect')  # tambah trigger konversi
    def _compute_amount_total(self):
        for record in self:
            record.amount_invoice_raw = sum(record.line_ids.mapped('price_raw'))
            record.amount_discount = sum(record.line_ids.mapped('discount_amount'))
            record.amount_dpp = sum(record.line_ids.mapped('price_subtotal'))
            record.amount_ppn = sum(record.line_ids.mapped('ppn_amount'))
            record.amount_pph = sum(record.line_ids.mapped('pph_effect'))
            # grand_total di line sudah semua IDR, langsung sum
            record.amount_total = sum(record.line_ids.mapped('grand_total'))

    @api.depends('state')
    def _compute_list_status(self):
        for record in self:
            record.jenis = 'draft' if record.state == 'draft' else 'usulan_dana'

            if record.state == 'to_approve':
                record.status_approval = 'waiting'
            elif record.state in ('approve', 'rilis'):
                record.status_approval = 'approved'
            elif record.state == 'reject':
                record.status_approval = 'rejected'
            else:
                record.status_approval = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                department = self.env['hr.department'].browse(
                    vals.get('department_id')
                )
                dept_code = department.subkode or 'NON'

                today = fields.Date.today()
                year = today.strftime('%Y')
                month = today.strftime('%m')

                document_type = vals.get('document_type', 'ud')
                surat_code_map = {
                    'ud': 'UD',
                    'uc': 'UC',
                }
                surat_code = surat_code_map.get(
                    document_type,
                    'DOC'
                )
                sequence = self.env['ir.sequence'].next_by_code(
                    'usulan.usulan.dana'
                ) or '0001'

                vals['name'] = (
                    f"MIK-{year}/{month}/"
                    f"{dept_code}/"
                    f"{surat_code}-"
                    f"{sequence}"
                )
        records = super().create(vals_list)
        for record, vals in zip(records, vals_list):
            record.with_context(skip_po_sync=True)._sync_primary_po(from_ids='purchase_order_ids' in vals)
        return records

    def action_set_to_draft(self):
        for record in self:

            if record.state == 'rilis':
                raise exceptions.UserError(
                    "Dokumen yang sudah rilis tidak dapat dikembalikan ke draft."
                )

            posted_bills = record.line_ids.mapped(
                'payment_schedule_ids.vendor_bill_id'
            ).filtered(lambda b: b.state == 'posted')

            if posted_bills:
                raise exceptions.UserError(
                    "Masih ada Vendor Bill yang sudah diposting."
                )

            plans = record.plan_payment_ids

            schedules = record.line_ids.mapped('payment_schedule_ids')

            if schedules:
                schedules.write({
                    'plan_payment_id': False
                })

            deletable_plans = plans.filtered(
                lambda p: p.state in ['draft', 'menggantung', 'cancel']
            )

            if deletable_plans:
                deletable_plans.unlink()

            record.plan_payment_id = False

            record.req_head = False
            record.req_coo = False
            record.req_ceo = False

            record.state = 'draft'

    def action_submit(self):
        for record in self:
            # ── Validasi termin sesuai mode ──────────────────────────────────
            if record.payment_mode == 'per_item':
                for line in record.line_ids:
                    if not line.payment_schedule_ids:
                        raise exceptions.UserError(
                            f"Termin pembayaran untuk item "
                            f"'{line.setup_item_id.name or line.product_id.name}' belum diset."
                        )
            elif record.payment_mode == 'per_usulan':
                if not record.header_schedule_ids:
                    raise exceptions.UserError(
                        "Termin pembayaran belum diset. "
                        "Silakan klik tombol 'Atur Termin Pembayaran' terlebih dahulu."
                    )
                total_pct = sum(record.header_schedule_ids.mapped('amount_percentage'))
                if abs(total_pct - 100.0) > 0.01:
                    raise exceptions.UserError(
                        f"Total persentase termin harus 100%. Saat ini: {total_pct:.2f}%"
                    )

            # ── Sisa logic tidak berubah ─────────────────────────────────────
            total = record.amount_total
            domain = [('min_amount', '<=', total)]
            rules = self.env['usulan.approval.setup'].search(domain)

            valid_rule = False
            for rule in rules:
                if rule.max_amount == 0 or rule.max_amount >= total:
                    valid_rule = rule
                    break

            if not valid_rule:
                raise exceptions.UserError(
                    f"Sistem tidak menemukan Setup Approval untuk nominal {total}. Hubungi Admin!"
                )

            record.date_submitted = fields.Datetime.now()
            record.req_head = valid_rule.need_head_dept
            record.req_coo = valid_rule.need_coo
            record.req_ceo = valid_rule.need_ceo

            if record.req_head:
                record.state = 'waiting_head'
            elif record.req_coo:
                record.state = 'waiting_coo'
            elif record.req_ceo:
                record.state = 'waiting_ceo'
            else:
                record.state = 'waiting_finance'

    # def action_submit(self):
    #     for record in self:
    #         for line in record.line_ids:
    #             if not line.payment_schedule_ids:
    #                 raise exceptions.UserError(
    #                     f"Termin pembayaran untuk item "
    #                     f"'{line.setup_item_id.name}' belum diset."
    #                 )
    #
    #         total = record.amount_total
    #
    #         domain = [('min_amount', '<=', total)]
    #         rules = self.env['usulan.approval.setup'].search(domain)
    #
    #         # Filter manual untuk max_amount (karena 0 artinya unlimited)
    #         valid_rule = False
    #         for rule in rules:
    #             if rule.max_amount == 0 or rule.max_amount >= total:
    #                 valid_rule = rule
    #                 break
    #
    #         if not valid_rule:
    #             raise exceptions.UserError(
    #                 f"Sistem tidak menemukan Setup Approval untuk nominal {total}. Hubungi Admin!")
    #
    #         record.req_head = valid_rule.need_head_dept
    #         record.req_coo = valid_rule.need_coo
    #         record.req_ceo = valid_rule.need_ceo
    #
    #         if record.req_head:
    #             record.state = 'waiting_head'
    #         elif record.req_coo:
    #             record.state = 'waiting_coo'
    #         elif record.req_ceo:
    #             record.state = 'waiting_ceo'
    #         else:
    #             record.state = 'waiting_finance'

    def action_approve_head(self):
        for record in self:
            if record.req_coo:
                record.state = 'waiting_coo'
            elif record.req_ceo:
                record.state = 'waiting_ceo'
            else:
                record.state = 'waiting_finance'

    def action_approve_coo(self):
        for record in self:
            if record.req_ceo:
                record.state = 'waiting_ceo'
            else:
                record.state = 'waiting_finance'

    def action_approve_ceo(self):
        for record in self:
            record.state = 'waiting_finance'

    def action_approve_finance(self):
        for record in self:
            record.state = 'approve'

    def action_request_tax(self):
        for rec in self:
            rec.state = 'check_tax'
            rec.line_ids.filtered('pph_terpisah').write({
                'pph_terpisah': False, 'pph_id': False, 'tax_amount': 0.0, 'final_amount': 0.0,
            })

            self.env['usulan.dana.tax'].create({
                'usulan_dana_id': rec.id,
                'state': 'draft',
                'line_ids': [(0, 0, {
                    'usulan_line_id': line.id,
                    'product_id': line.product_id.id,
                    'uom_id': line.uom_id.id,
                    'quantity': line.quantity,
                    'price_unit': line.price_unit,
                    'description':
                        line.product_id.display_name
                        if line.product_id
                        else line.setup_item_id.name,
                    'original_amount': line.price_subtotal,
                }) for line in rec.line_ids]
            })

    # def action_confirm_tax(self):
    #     for record in self:
    #         record.state = 'plan_payment'

    def action_create_plan_payment(self):
        for record in self:
            mou_reference_id = False
            for line in record.line_ids:
                if hasattr(line, 'mou_id') and line.mou_id:
                    mou_reference_id = line.mou_id.id
                    break

            plan = self.env['usulan.plan.payment'].create({
                'name': f"PP/{record.name}",
                'usulan_dana_id': record.id,
                'department_id': record.department_id.id,
                'description': record.description,
                'state': 'menggantung',
                'mou_id': mou_reference_id,
            })

            all_schedules = record.line_ids.mapped('payment_schedule_ids')

            if all_schedules:
                for schedule in all_schedules:
                    line = schedule.line_id
                    amount_idr = line.grand_total * (schedule.amount_percentage / 100.0) if line else schedule.amount

                    schedule.with_context(skip_auto_bill=True).write({
                        'plan_payment_id': plan.id,
                        'amount': amount_idr,
                    })

            record.plan_payment_id = plan.id
            record.state = 'plan_payment'

    # def action_approve_finance(self):
    #     """ Ini adalah action_approve yang lama (Final) """
    #     for record in self:
    #         record.state = 'approve'
    #
    #         # [BARU] Cari mou_id dari baris usulan dana
    #         mou_reference_id = False
    #         for line in record.line_ids:
    #             if hasattr(line, 'mou_id') and line.mou_id:
    #                 mou_reference_id = line.mou_id.id
    #                 break
    #
    #         plan = self.env['usulan.plan.payment'].create({
    #             'name': f"PP/{record.name}",
    #             'usulan_dana_id': record.id,
    #             'department_id': record.department_id.id,
    #             'description': record.description,
    #             'state': 'menggantung',
    #             'mou_id': mou_reference_id,
    #         })
    #
    #         all_schedules = record.line_ids.mapped('payment_schedule_ids')
    #         if all_schedules:
    #             all_schedules.write({'plan_payment_id': plan.id})

    def action_reject(self):
        for record in self:
            record.state = 'reject'

    def action_reject_tax(self):
        if not self.env.user.has_group(
            'custom_usulandana.group_finance'
        ):
            raise exceptions.AccessError(
                "Hanya Finance yg bisa Reject Tax."
            )

        for record in self:
            if record.state != 'check_tax':
                raise exceptions.UserError(
                    "Usulan Dana ini tidak sedang dalam proses Check Tax."
                )

            if not record.tax_reject_reason:
                raise exceptions.UserError(
                    "Silahkan isi Alasan Reject Tax terlebih dahulu."
                )

            tax_records = self.env['usulan.dana.tax'].search([
                ('usulan_dana_id', '=', record.id)
            ])

            if tax_records:
                tax_records.unlink()

            record.state = 'waiting_head'

    def action_buat_jurnal(self):
        """Arahkan ke form Journal Entry yang sudah terhubung ke Usulan Dana ini.
        Kalau masih ada jurnal draft untuk usulan ini, itu yang dibuka (tidak membuat dobel)."""
        self.ensure_one()
        draft = self.env['account.move'].search([
            ('usulan_dana_id', '=', self.id),
            ('move_type', '=', 'entry'),
            ('state', '=', 'draft'),
        ], limit=1)
        context = {
            'default_move_type': 'entry',
            'default_usulan_dana_id': self.id,
            'default_ref': f"Jurnal {self.name}",
        }
        journal = self.env['account.journal'].search([
            ('type', '=', 'general'),
            ('company_id', '=', self.company_id.id),
        ], limit=1)
        if journal:
            context['default_journal_id'] = journal.id
        action = {
            'name': 'Journal Entry',
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'view_mode': 'form',
            'views': [(self.env.ref('account.view_move_form').id, 'form')],
            'context': context,
            'target': 'current',
        }
        if draft:
            action['res_id'] = draft.id
        return action

    def action_rilis(self):
        for record in self:
            record.state = 'rilis'

    def action_cancel(self):
        for record in self:
            plans = self.env['usulan.plan.payment'].search([('usulan_dana_id', '=', record.id)])

            schedules = record.line_ids.mapped('payment_schedule_ids')
            vendor_bills = schedules.mapped('vendor_bill_id')

            posted_bills = vendor_bills.filtered(lambda b: b.state == 'posted')
            if posted_bills:
                raise exceptions.UserError(
                    "GAGAL DIBATALKAN!\n"
                    "Usulan Dana ini sudah memiliki Tagihan (Vendor Bill) yang di-posting oleh Finance. "
                    "Silakan minta tim Finance untuk membatalkan (Reset to Draft -> Cancel) tagihan tersebut terlebih dahulu."
                )

            draft_bills = vendor_bills.filtered(lambda b: b.state == 'draft')
            if draft_bills:
                draft_bills.button_cancel()

            if plans:
                plans.write({'state': 'cancel'})
            record.state = 'cancel'

    def action_open_header_payment_wizard(self):
        """Buka wizard set termin untuk keseluruhan Usulan Dana."""
        self.ensure_one()

        if not self.id:
            raise exceptions.UserError(
                "Silakan simpan dokumen terlebih dahulu sebelum mengatur termin."
            )

        existing_lines = [(0, 0, {
            'date_payment': s.date_payment,
            'amount_percentage': s.amount_percentage,
            'amount': s.amount,
            'note': s.note,
        }) for s in self.header_schedule_ids]

        return {
            'name': 'Atur Termin Pembayaran (Per Usulan Dana)',
            'type': 'ir.actions.act_window',
            'res_model': 'usulan.payment.header.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_usulan_id': self.id,
                'default_total_amount': self.amount_total,
                'default_wizard_line_ids': existing_lines,
            }
        }

    @api.model
    def _backfill_dates(self):
        """Isi Tanggal Usulan / Tgl Diajukan pada usulan lama yang masih kosong (idempotent)."""
        cr = self.env.cr
        cr.execute("""
            UPDATE usulan_usulan_dana
               SET tgl_usulan = COALESCE(date_created, create_date)::date
             WHERE tgl_usulan IS NULL
        """)
        cr.execute("""
            UPDATE usulan_usulan_dana u
               SET date_submitted = COALESCE((
                       SELECT MIN(m.date)
                         FROM mail_message m
                         JOIN mail_tracking_value t ON t.mail_message_id = m.id
                         JOIN ir_model_fields f ON f.id = t.field_id AND f.name = 'state'
                        WHERE m.model = 'usulan.usulan.dana' AND m.res_id = u.id
                          AND t.old_value_char IS NOT NULL
                          AND t.old_value_char ILIKE 'draft'
                   ), u.date_created, u.create_date)
             WHERE u.date_submitted IS NULL AND u.state <> 'draft'
        """)


class UsulanUsulanDanaLine(models.Model):
    _name = 'usulan.usulan.dana.line'
    _description = 'Line Usulan Dana'

    usulan_id = fields.Many2one(
        'usulan.usulan.dana',
        string='Parent',
        ondelete='cascade'
    )
    # item_name = fields.Char(string='Nama Item', required=True)
    setup_item_id = fields.Many2one(
        'usulan.dana.setup',
        string='Nama Item',
        required=False,
    )
    uom_id = fields.Many2one(
        'uom.uom',
        string='UoM'
    )
    product_id = fields.Many2one(
        'product.product',
        string='Product'
    )
    line_type = fields.Selection([
        ('product', 'Product'),
        ('setup', 'Setup Item')
    ], required=True, compute='_compute_line_type', store=True, readonly=False, precompute=True)

    @api.depends('product_id', 'setup_item_id')
    def _compute_line_type(self):
        """Jenis baris mengikuti isian: hanya Item Setup terisi -> setup, selainnya product."""
        for line in self:
            line.line_type = 'setup' if line.setup_item_id and not line.product_id else 'product'
    account_id = fields.Many2one(
        'account.account',
        compute='_compute_account_id',
        string='COA',
        store=True,
        readonly=False,
    )

    @api.depends('setup_item_id.account_id', 'product_id')
    def _compute_account_id(self):
        """COA dari Item Setup; bila baris berisi Product, dari akun biaya produk (atau kategorinya)."""
        for line in self:
            product = line.product_id
            line.account_id = (
                line.setup_item_id.account_id
                or product.property_account_expense_id
                or product.categ_id.property_account_expense_categ_id
            )
    is_ppn_exempt = fields.Boolean(
        string='Tidak Kena PPN',
        default=False,
        help='Item ini tidak dikenakan PPN meskipun PPN 11% pada Usulan Dana aktif.'
    )
    
    quantity = fields.Float(string='Qty', default=1.0)

    # Currency per Line
    currency_id = fields.Many2one('res.currency', string='Currency', default=lambda self: self.env.company.currency_id)
    today_rate = fields.Float(
        string="Today Rate",
        digits=(16, 4),
        default=1.0,
        help="Kurs konversi ke IDR. Otomatis diisi dari data kurs Odoo, dapat diubah manual."
    )
    is_foreign_currency = fields.Boolean(
        string='Foreign Currency?',
        compute='_compute_is_foreign_currency',
        store=True
    )
    idr_currency_id = fields.Many2one(
        'res.currency',
        string='IDR Currency',
        compute='_compute_idr_currency_id',
        store=True
    )

    price_unit = fields.Monetary(string='Price', currency_field='currency_id')
    discount = fields.Float(string='Discount (%)')
    price_subtotal = fields.Monetary(string='Total', compute='_compute_subtotal', store=True,
                                     currency_field='currency_id')
    ppn_amount = fields.Monetary(string='Nilai PPN', compute='_compute_subtotal', store=True,
                                 currency_field='currency_id')

    grand_total = fields.Monetary(
        string='Grand Total (IDR)',
        compute='_compute_subtotal',
        store=True,
        currency_field='idr_currency_id',
        help="Grand Total selalu dalam IDR. Jika currency bukan IDR, otomatis dikonversi menggunakan kurs hari ini."
    )
    grand_total_currency = fields.Float(string='GT Currency', compute='_compute_subtotal', store=True)

    # termin bayar
    payment_schedule_ids = fields.One2many('usulan.payment.schedule', 'line_id', string='Jadwal Pembayaran')
    payment_summary = fields.Char(string='Info Termin', compute='_compute_payment_summary', store=True)

    tax_ids = fields.Many2many(
        'account.tax',
        string='Pajak',
        domain="[('type_tax_use', '=', 'purchase')]",
        # compute='_compute_tax_ids',
        # store=True,
        # readonly=False
    )
    price_raw = fields.Monetary(string='Nilai Kotor', compute='_compute_subtotal', store=True,
                                currency_field='currency_id')
    discount_amount = fields.Monetary(string='Nominal Diskon', compute='_compute_subtotal', store=True,
                                      currency_field='currency_id')

    mou_id = fields.Many2one('draft.maklon', string='No. MOU', domain=[('state', '=', 'mou')])
    sale_order_id = fields.Many2one(
        'sale.order', string='Sales Order', domain="[('mou_id', '=', mou_id)]",
        help='Sumber SO dari pengeluaran ini (satu MOU bisa punya banyak SO).',
    )
    # field pada cek tax
    pph_id = fields.Many2one('pph.setup', string="PPh")
    tax_amount = fields.Float(string="Tax Amount")
    final_amount = fields.Float(string="Final Amount")
    # True = PPh dihitung terpisah (harga tidak ditimpa). Data lama tetap False.
    pph_terpisah = fields.Boolean(copy=False)
    pph_effect = fields.Monetary(string='Nilai PPh', compute='_compute_subtotal', store=True,
                                 currency_field='currency_id')
    keterangan = fields.Text(string="Keterangan", readonly=False)
    purchase_order_id = fields.Many2one(
        'purchase.order', string='No. PO', readonly=True,
        help='PO asal barang ini (bila Usulan Dana ditarik dari PO).',
    )

    @api.onchange('product_id')
    def _onchange_product_id(self):
        for line in self:
            if line.product_id:
                line.uom_id = line.product_id.uom_id.id
                line.price_unit = line.product_id.standard_price

    @api.depends('payment_schedule_ids', 'payment_schedule_ids.date_payment')
    def _compute_payment_summary(self):
        for line in self:
            schedules = line.payment_schedule_ids
            count = len(schedules)
            if count == 0:
                line.payment_summary = "Belum Diset"
            elif count == 1:
                date_val = schedules[0].date_payment
                line.payment_summary = f"Jatuh Tempo ({date_val.strftime('%d-%m-%Y')})" if date_val else "Jatuh Tempo"
            else:
                line.payment_summary = f"{count}x Termin"

    # @api.depends('usulan_id.is_ppn', 'is_ppn_exempt')
    # def _compute_tax_ids(self):
    #     tax_11 = self.env['account.tax'].search([
    #         ('type_tax_use', '=', 'purchase'),
    #         ('name', 'ilike', '11%'),
    #         ('company_id', '=', self.env.company.id)
    #     ], limit=1)
    #
    #     for line in self:
    #         if(
    #             line.usulan_id.is_ppn
    #             and not line.is_ppn_exempt
    #         ):
    #             if tax_11:
    #                 line.tax_ids = [(6, 0, tax_11.ids)]
    #             else:
    #                 raise exceptions.UserError(
    #                     "Pajak PPN 11% untuk Pembelian tidak ditemukan!"
    #                 )
    #         else:
    #             line.tax_ids = [(5, 0, 0)]

    @api.depends()
    def _compute_idr_currency_id(self):
        idr = self.env['res.currency'].search([('name', '=', 'IDR')], limit=1)
        for line in self:
            line.idr_currency_id = idr

    @api.depends('currency_id')
    def _compute_is_foreign_currency(self):
        idr = self.env['res.currency'].search([('name', '=', 'IDR')], limit=1)
        for line in self:
            line.is_foreign_currency = bool(line.currency_id and line.currency_id != idr)

    @api.onchange('currency_id')
    def _onchange_currency_id(self):
        idr = self.env['res.currency'].search([('name', '=', 'IDR')], limit=1)
        for line in self:
            if not line.currency_id or line.currency_id == idr:
                line.today_rate = 1.0
            else:
                # currency.rate Odoo: 1 IDR = X foreign  →  invers = 1 foreign = (1/X) IDR
                rate = line.currency_id.rate
                line.today_rate = float_round(1.0 / rate, precision_digits=4) if rate else 1.0

    @api.onchange('is_ppn_exempt')
    def _onchange_is_ppn_exempt(self):
        for line in self:

            if line.is_ppn_exempt:
                line.tax_ids = [(5, 0, 0)]

            elif line.usulan_id and line.usulan_id.is_ppn:
                tax_11 = self.env['account.tax'].search([
                    ('type_tax_use', '=', 'purchase'),
                    ('name', 'ilike', '11%'),
                    ('company_id', '=', line.usulan_id.company_id.id or self.env.company.id),
                ], limit=1)

                if not tax_11:
                    raise exceptions.UserError(
                        "Pajak PPN 11% tidak ditemukan di sistem!"
                    )

                line.tax_ids = [(6, 0, tax_11.ids)]

    @api.depends(
        'quantity',
        'price_unit',
        'discount',
        'today_rate',
        'currency_id',
        'tax_ids',
        'tax_ids.amount',
        'tax_ids.amount_type',
        'tax_ids.price_include',
        'is_ppn_exempt',
        'product_id',
        'usulan_id.vendor_id',
        'pph_id',
        'tax_amount',
        'pph_terpisah',
    )
    def _compute_subtotal(self):
        idr = self.env['res.currency'].search([
            ('name', '=', 'IDR')
        ], limit=1)

        for line in self:
            # 1. NILAI KOTOR
            total_awal = line.quantity * line.price_unit

            diskon_nominal = total_awal * (
                    line.discount / 100.0
            )

            line.price_raw = total_awal
            line.discount_amount = diskon_nominal

            # 2. DPP / SUBTOTAL
            dpp = total_awal - diskon_nominal
            line.price_subtotal = dpp

            # 3. HITUNG PAJAK BERDASARKAN tax_ids
            ppn = 0.0

            if not line.is_ppn_exempt and line.tax_ids:
                taxes = line.tax_ids.filtered(
                    lambda tax: tax.type_tax_use == 'purchase'
                )

                if taxes:
                    tax_result = taxes.compute_all(
                        dpp,
                        currency=line.currency_id,
                        quantity=1.0,
                        product=line.product_id,
                        partner=line.usulan_id.vendor_id,
                    )

                    ppn = sum(
                        tax_line['amount']
                        for tax_line in tax_result['taxes']
                    )

            line.ppn_amount = ppn

            # 4. GRAND TOTAL = DPP + PPN -/+ PPh
            pph = 0.0
            if line.pph_terpisah and line.pph_id:
                pph = line.tax_amount if line.pph_id.tax_effect == 'add' else -line.tax_amount
            line.pph_effect = pph
            gt_raw = dpp + ppn + pph

            # 5. KONVERSI KE IDR
            if (
                    line.currency_id
                    and line.currency_id != idr
            ):
                rate = line.today_rate or 1.0
                gt_idr = gt_raw * rate
            else:
                gt_idr = gt_raw

            line.grand_total = gt_idr

            # Nilai Grand Total dalam currency line
            line.grand_total_currency = gt_raw

    # @api.depends('quantity', 'price_unit', 'discount', 'today_rate',
    #              'usulan_id.is_ppn', 'is_ppn_exempt', 'currency_id')
    # def _compute_subtotal(self):
    #     idr = self.env['res.currency'].search([('name', '=', 'IDR')], limit=1)
    #
    #     for line in self:
    #         # 1. Nilai Kotor
    #         total_awal = line.quantity * line.price_unit
    #         diskon_nominal = total_awal * (
    #             line.discount / 100.0
    #         )
    #
    #         line.price_raw = total_awal
    #         line.discount_amount = diskon_nominal
    #
    #         #  2. DPP
    #         dpp = total_awal - diskon_nominal
    #
    #         line.price_subtotal = dpp
    #
    #         # 3. PPN
    #         if(
    #             line.usulan_id.is_ppn
    #             and not line.is_ppn_exempt
    #         ):
    #             ppn = dpp * 0.11
    #         else:
    #             ppn = 0.0
    #
    #         line.ppn_amount = ppn
    #
    #         # 4. Grand Total
    #         gt_raw = dpp + ppn
    #
    #         # 5. Konversi ke IDR
    #         if (
    #             line.currency_id
    #             and line.currency_id != idr
    #         ):
    #             rate = line.today_rate or 1.0
    #             gt_idr = gt_raw * rate
    #
    #         else:
    #             gt_idr = gt_raw
    #
    #
    #         line.grand_total = gt_idr
    #         line.grand_total_currency = gt_idr

    def action_open_payment_wizard(self):
        self.ensure_one()

        if not self._origin.id:
            from odoo import exceptions
            raise exceptions.UserError(
                "Silakan klik ikon awan/tombol 'Save' untuk menyimpan dokumen terlebih dahulu sebelum mengatur termin.")

        existing_lines = []
        for schedule in self.payment_schedule_ids:
            existing_lines.append((0, 0, {
                'date_payment': schedule.date_payment,
                'amount_percentage': schedule.amount_percentage,
                'amount': schedule.amount
            }))

        return {
            'name': 'Atur Termin Pembayaran',
            'type': 'ir.actions.act_window',
            'res_model': 'usulan.payment.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_line_id': self._origin.id,
                'default_total_amount': self.grand_total,
                'default_wizard_line_ids': existing_lines,
            }
        }
