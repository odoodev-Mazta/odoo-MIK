from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

class PurchaseRequest(models.Model):
    _name = 'purchase.request'
    _description = 'Purchase Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'name'
    # Terbaru di atas: kotak pilihan PR (hanya 8 baris) dan daftar PR menampilkan PR terbaru lebih dulu.
    _order = 'id desc'
    # Cari PR lewat nomor, nama customer, atau nomor MOU (nomor PR sekarang bebas diketik).
    _rec_names_search = ['name', 'customer_id.name', 'mou_id.draft_name']

    name = fields.Char(
        string='PR Number',
        required=True,
        copy=False,
        default='New'
    )

    department_id = fields.Many2one(
        'hr.department',
        string='Department'
    )

    pic_dept = fields.Many2one('hr.employee',
        string='PIC Department'
    )

    whatsapp_no = fields.Char(
        string='No WhatsApp'
    )

    estimated_date = fields.Date(
        string='Estimated Arrival Date'
    )

    deliver_to = fields.Many2one('res.company',
        string='Deliver To'
    )

    # rekomen vendor 1
    recommended_vendor_1 = fields.Char(
        string='Vendor'
    )

    recommended_vendor_1_address = fields.Char(
        string='Alamat',
        readonly=False,
    )

    recommended_vendor_1_phone = fields.Char(
        string='No WA',
        readonly=False,
    )

    recommended_vendor_1_email = fields.Char(
        string='Email',
        readonly=False,
    )

    recommended_vendor_1_website = fields.Char(
        string='Website',
        readonly=False,
    )

    recommended_vendor_1_type = fields.Selection([
        ('online', 'Online'),
        ('offline', 'Offline'),
    ], string='Jenis')

    # rekomendasi vendor 2
    recommended_vendor_2 = fields.Char(
        string='Vendor 2'
    )

    recommended_vendor_2_address = fields.Char(
        string='Alamat Vendor 2',
        readonly=False,
    )

    recommended_vendor_2_phone = fields.Char(
        string='No WA Vendor 2',
        readonly=False,
    )

    recommended_vendor_2_email = fields.Char(
        string='Email Vendor 2',
        readonly=False,
    )

    recommended_vendor_2_website = fields.Char(
        string='Website Vendor 2',
        readonly=False,
    )

    recommended_vendor_2_type = fields.Selection([
        ('online', 'Online'),
        ('offline', 'Offline'),
    ], string='Jenis Vendor 2')

    attachment_ids = fields.Many2many(
        'ir.attachment',
        string='Attachments'
    )

    vendor_line_ids = fields.One2many(
        'purchase.request.vendor', 'request_id', string='Rekomendasi Vendor',
        help='Boleh lebih dari dua. Data vendor (alamat, kontak) diambil dari Contacts.',
    )
    vendor_ids = fields.Many2many(
        'res.partner', 'purchase_request_vendor_rel', 'request_id', 'partner_id',
        string='Vendor Rekomendasi', readonly=True,
        help='Diisi otomatis dari Rekomendasi Vendor.',
    )
    vendor_normalized = fields.Boolean(
        copy=False,
        help='Vendor 1/2 lama sudah dipindahkan ke daftar Rekomendasi Vendor.',
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('to_approve', 'Menunggu Approval'),
        ('pr', 'Purchase Request'),
        ('cancelled', 'Cancelled'),
    ], default='draft', tracking=True)

    purchase_purpose = fields.Selection(
        [('produksi', 'Produksi'), ('non_produksi', 'Non Produksi')],
        string='Kebutuhan', required=True, default='produksi', tracking=True,
        help='Produksi: bahan untuk produksi customer. Non Produksi: kebutuhan umum atau tambah stok.',
    )

    is_urgent = fields.Boolean(
        string='Urgent'
    )

    request_line_ids = fields.One2many(
        'purchase.request.line',
        'request_id',
        string='Products'
    )

    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        default=lambda self: self.env.company.currency_id
    )

    total_amount = fields.Monetary(
        string='Total Amount',
        compute='_compute_total_amount',
        store=True,
        currency_field='currency_id'
    )

    total_qty = fields.Float(
        string='Total Qty',
        compute='_compute_total_amount',
        store=True
    )

    date_usulan = fields.Date(
        string='Tgl Usulan',
        default=fields.Date.today,
    )

    product_summary = fields.Char(
        string='Item / Produk',
        compute='_compute_product_summary',
        store=True,
    )

    usulan_dana_id = fields.Many2one(
        'usulan.usulan.dana',
        string='No. Usulan Dana',
        tracking=True
    )

    product_line_ids = fields.One2many(
        'purchase.request.line',
        compute='_compute_line_split',
        inverse='_inverse_product_line_ids',
        string='Produk',
        store=False,
    )

    item_line_ids = fields.One2many(
        'purchase.request.line',
        compute='_compute_line_split',
        inverse='_inverse_item_line_ids',
        string='Items',
        store=False,
    )

    customer_id = fields.Many2one(
        'res.partner',
        string='Customer'
    )

    mou_id = fields.Many2one(
        'draft.maklon',
        string='No. MOU',
        domain="[('nama_cust','=',customer_id), ('state','=','mou')]"
    )

    sale_order_id = fields.Many2one(
        'sale.order',
        string='Sales Order',
        domain="[('mou_id', '=', mou_id)]"
    )

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )

    purchase_order_ids = fields.One2many(
        'purchase.order',
        'purchase_request_id',
        string='Purchase Order',
    )

    customer_line_ids = fields.One2many('purchase.order.customer.line', 'request_id', string='Rincian di PO')

    has_active_po = fields.Boolean(
        string='Sudah Ada PO',
        compute='_compute_has_active_po',
        store=True,
    )

    active_order_info = fields.Char(
        string='RFQ/PO',
        compute='_compute_active_order_info',
    )

    @api.depends('purchase_order_ids.state', 'customer_line_ids.order_id.state')
    def _compute_active_order_info(self):
        """Kode RFQ/PO aktif (bukan Cancelled) yang memuat PR ini beserta statusnya, untuk kolom di list PR."""
        lines = self.env['purchase.order.customer.line'].search([('request_id', 'in', self.ids)])
        by_request = {}
        for line in lines:
            by_request.setdefault(line.request_id.id, self.env['purchase.order'])
            by_request[line.request_id.id] |= line.order_id
        for rec in self:
            orders = (rec.purchase_order_ids | by_request.get(rec.id, self.env['purchase.order'])).filtered(
                lambda po: po.state != 'cancel')
            rec.active_order_info = ', '.join(
                '%s (%s)' % (po.name, 'PO' if po.state in ('purchase', 'done') else 'RFQ')
                for po in orders
            ) or False

    is_bulk_purchase = fields.Boolean(
        string="Pembelian Bulk"
    )

    bulk_line_ids = fields.One2many(
        'purchase.request.bulk.mou.line',
        'purchase_request_id',
        string='Bulk Allocation'
    )

    # purchase_order_id = fields.Many2one(
    #     'purchase.order',
    #     string='Purchase Order',
    #     readonly=True,
    #     copy=False,
    # )
    #
    # def action_create_po(self):
    #     self.ensure_one()
    #
    #     order_lines = []
    #
    #     for line in self.product_line_ids:
    #         order_lines.append((0, 0, {
    #             'product_id': line.product_id.id,
    #             'name': line.description or line.product_id.display_name,
    #             'product_qty': line.product_qty,
    #             'price_unit': line.price_unit,
    #             'date_planned': self.estimated_date,  # <-- ambil dari header PR
    #         }))
    #
    #     po = self.env['purchase.order'].create({
    #         'customer_id': self.customer_id.id,
    #         'mou_id': self.mou_id.id,
    #         'currency_id': self.currency_id.id,
    #         'order_line': order_lines,
    #     })
    #
    #     # Kosongkan tax
    #     po.order_line.write({
    #         'tax_ids': [(5, 0, 0)],
    #     })
    #
    #     self.purchase_order_id = po.id
    #
    #     return {
    #         'type': 'ir.actions.act_window',
    #         'res_model': 'purchase.order',
    #         'res_id': po.id,
    #         'view_mode': 'form',
    #         'target': 'current',
    #     }

    def _active_orders(self):
        """RFQ/PO aktif yang memuat PR ini, baik lewat kolom No. PR maupun tab Customer PR."""
        self.ensure_one()
        if not self._origin.id:
            return self.env['purchase.order']
        orders = self._origin.purchase_order_ids
        lines = self.env['purchase.order.customer.line'].search([('request_id', '=', self._origin.id)])
        return (orders | lines.order_id).filtered(lambda po: po.state != 'cancel')

    @api.depends('purchase_order_ids', 'purchase_order_ids.state', 'customer_line_ids.order_id.state')
    def _compute_has_active_po(self):
        for rec in self:
            rec.has_active_po = bool(rec._active_orders())

    def action_create_po(self):
        """Buka form RFQ/PO baru; vendor dan baris terisi dari PR ini (onchange di PO)."""
        self.ensure_one()
        if self.state != 'pr':
            raise UserError('PO hanya bisa dibuat dari PR yang berstatus Purchase Request.')
        active = self._active_orders()
        if active:
            raise UserError(f'PR {self.name} sudah punya RFQ/PO aktif: {", ".join(active.mapped("name"))}.')
        return {
            'type': 'ir.actions.act_window',
            'name': 'Request for Quotation',
            'res_model': 'purchase.order',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_purchase_request_id': self.id,
                'default_company_id': self.company_id.id,
                'from_request_button': True,
            },
        }

    def onchange(self, values, field_names, fields_spec):
        """Nomor diketik manual: form baru dibuka dengan nomor kosong."""
        result = super().onchange(values, field_names, fields_spec)
        if not self and not field_names and 'name' in fields_spec and not self.env.context.get('default_name'):
            result.setdefault('value', {})['name'] = False
        return result

    @api.constrains('name', 'company_id')
    def _check_unique_number(self):
        for rec in self:
            if rec.name and rec.name != 'New' and self.search_count([
                ('id', '!=', rec.id),
                ('name', '=', rec.name),
                ('company_id', '=', rec.company_id.id),
            ]):
                raise ValidationError(f'Nomor {rec.name} sudah dipakai.')

    def _recommended_partners(self, company=None):
        """Vendor rekomendasi PR (recordset partner, nama yang belum terdaftar).

        PR baru memakai daftar Vendor Rekomendasi. PR lama (daftar kosong) memakai kolom Vendor 1/2:
        partner yang namanya sama.
        """
        partners = self.env['res.partner']
        unregistered = []
        for request in self:
            if request.vendor_ids or request.vendor_normalized:
                partners |= request.vendor_ids
                continue
            names = {n.strip() for n in (request.recommended_vendor_1, request.recommended_vendor_2)
                     if n and n.strip()}
            for name in sorted(names):
                found = self.env['res.partner'].search([
                    ('name', '=ilike', name),
                    ('company_id', 'in', [False, (company or request.company_id).id]),
                ])
                if found:
                    partners |= found
                else:
                    unregistered.append(name)
        return partners, sorted(set(unregistered), key=str.lower)

    def _sync_vendor_ids(self):
        """Daftar partner (vendor_ids) mengikuti kartu Rekomendasi Vendor."""
        for rec in self:
            partners = rec.vendor_line_ids.partner_id
            if set(partners.ids) != set(rec.vendor_ids.ids):
                rec.vendor_ids = [(6, 0, partners.ids)]
            rec._mirror_vendor_names()

    def _mirror_vendor_names(self):
        """Laporan, timeline, dan export lama membaca kolom Vendor 1/2: isinya mengikuti dua vendor pertama."""
        for rec in self.filtered(lambda r: r.vendor_normalized or r.vendor_ids):
            vendors = rec.vendor_line_ids.sorted(lambda l: (l.sequence, l.id)).partner_id or rec.vendor_ids.sorted('id')
            values = {
                'recommended_vendor_1': vendors[0].name if vendors else False,
                'recommended_vendor_2': vendors[1].name if len(vendors) > 1 else False,
            }
            if any(rec[key] != value for key, value in values.items()):
                rec.write(values)

    def action_view_all_vendors(self):
        """Daftar lengkap vendor (alamat, kontak, website) untuk dilihat dan dicari."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Pilih Vendor untuk %s' % self.name,
            'res_model': 'res.partner',
            'view_mode': 'list,form',
            'views': [(self.env.ref('custom_purchase_request.view_partner_vendor_pick_list').id, 'list'), (False, 'form')],
            'context': {'search_default_supplier': 1, 'pr_request_id': self.id},
            'target': 'current',
        }

    @api.model
    def _normalize_legacy_vendors(self):
        """Vendor 1/2 (teks) pada PR lama dipindahkan ke daftar Rekomendasi Vendor memakai data Contacts.

        Partner dicari lewat nama; bila belum ada, dibuat dari data yang tertulis di PR. Berjalan sekali per PR.
        """
        Partner = self.env['res.partner']
        vendor_tag = self.env['res.partner.category'].search([('name', '=', 'Vendor')], limit=1)
        cache = {}

        def resolve(name, address, phone, email, website):
            key = ' '.join(name.split()).lower()
            if key in cache:
                return cache[key]
            found = Partner.search([('name', '=ilike', ' '.join(name.split()))])
            if found:
                partner = found.sorted(lambda p: (-(p.supplier_rank or 0), p.id))[0]
            else:
                partner = Partner.create({
                    'name': ' '.join(name.split()),
                    'company_type': 'company',
                    'street': address or False,
                    'phone': phone or False,
                    'email': email or False,
                    'website': website or False,
                    'supplier_rank': 1,
                    'category_id': [(6, 0, vendor_tag.ids)],
                })
            cache[key] = partner
            return partner

        for request in self.search([('vendor_normalized', '=', False)]):
            lines = []
            seen = set()
            if request.vendor_ids and not request.vendor_line_ids:
                for partner in request.vendor_ids.sorted('id'):
                    lines.append((partner, False))
            elif not request.vendor_line_ids:
                for index in (1, 2):
                    name = (request['recommended_vendor_%s' % index] or '').strip()
                    if name:
                        lines.append((resolve(
                            name, request['recommended_vendor_%s_address' % index],
                            request['recommended_vendor_%s_phone' % index],
                            request['recommended_vendor_%s_email' % index],
                            request['recommended_vendor_%s_website' % index]),
                            request['recommended_vendor_%s_type' % index]))
            commands = []
            for sequence, (partner, kind) in enumerate(lines, start=1):
                if partner.id in seen:
                    continue
                seen.add(partner.id)
                commands.append((0, 0, {'sequence': sequence, 'partner_id': partner.id, 'jenis': kind or False}))
            request.write({'vendor_normalized': True, 'vendor_line_ids': commands})

    def write(self, vals):
        res = super().write(vals)
        if 'vendor_ids' in vals:
            self._mirror_vendor_names()
        if vals.get('attachment_ids'):
            self.message_post(
                body="Attachment uploaded",
                attachment_ids=self.attachment_ids.ids
            )
        return res

    @api.onchange('customer_id')
    def _onchange_customer(self):
        if self.mou_id.nama_cust != self.customer_id:
            self.mou_id = False

    def _fill_single_sale_order(self):
        """SO terisi otomatis hanya jika MOU punya tepat satu SO."""
        if self.sale_order_id or not self.mou_id:
            return
        orders = self.env['sale.order'].search([
            ('mou_id', '=', self.mou_id.id),
            ('company_id', '=', self.company_id.id),
            ('state', '!=', 'cancel'),
        ], limit=2)
        if len(orders) == 1:
            self.sale_order_id = orders

    @api.onchange('sale_order_id')
    def _onchange_sale_order_id(self):
        """Produk diisi dari baris Sales Order; qty tetap bisa diubah."""
        if not self.sale_order_id or self.state != 'draft':
            return
        lines = self.sale_order_id.order_line.filtered(
            lambda line: not line.display_type and line.product_id and line.product_id.type != 'service'
        )
        self.product_line_ids = [Command.clear()] + [
            Command.create({
                'line_type': 'product',
                'product_id': line.product_id.id,
                'description': line.product_id.display_name,
                'product_qty': line.product_uom_qty,
                'product_uom': line.product_uom_id.id,
                'currency_id': self.currency_id.id,
                'sale_order_id': self.sale_order_id.id,
            })
            for line in lines
        ]

    @api.onchange('mou_id')
    def _onchange_mou(self):
        if self.sale_order_id.mou_id != self.mou_id:
            self.sale_order_id = False
        if not self.mou_id:
            return
        self._fill_single_sale_order()
        # set customer otomatis
        self.customer_id = self.mou_id.nama_cust

        # # samakan currency dengan MOU
        # self.currency_id = self.mou_id.currency_id
        #
        # # hapus line lama
        # self.request_line_ids = [(5, 0, 0)]
        #
        # lines = []
        #
        # for line in self.mou_id.maklon_line_ids:
        #     vals = {
        #         'line_type': 'product',
        #         'product_id': line.product.id,
        #         'description': line.product.display_name,
        #         'product_qty': line.product_qty,
        #         'product_uom': line.uom_id.id,
        #         'price_unit': line.product_hna,
        #         'tax_ids': [(6, 0, line.tax_ids.ids)],
        #         'currency_id': self.mou_id.currency_id.id,
        #         'date_planned': line.date_estimasi,
        #     }
        #
        #     lines.append((0, 0, vals))
        #
        # self.request_line_ids = lines

    @api.depends('request_line_ids.product_id')
    def _compute_product_summary(self):
        for rec in self:
            products = rec.request_line_ids.mapped('product_id.name')
            if not products:
                rec.product_summary = ''
            elif len(products) == 1:
                rec.product_summary = products[0]
            else:
                rec.product_summary = f"{products[0]} (+{len(products) - 1} lainnya)"

    @api.depends('request_line_ids.price_subtotal',
                 'request_line_ids.product_qty', 'request_line_ids.item_qty')
    def _compute_total_amount(self):
        for rec in self:
            rec.total_amount = sum(rec.request_line_ids.mapped('price_subtotal'))
            rec.total_qty = sum(rec.request_line_ids.mapped('product_qty'))

    def action_submit(self):
        """Ajukan approval; PR baru jadi Purchase Request setelah disetujui."""
        for rec in self:
            if not rec.request_line_ids and not rec.item_line_ids:
                raise UserError('Isi minimal satu produk atau item setup sebelum diajukan.')
            rec.state = 'to_approve'
            rec.message_post(body='PR diajukan untuk approval.')

    def action_approve(self):
        if not self.env.user.has_group('custom_purchase_request.group_pr_approver'):
            raise UserError('Hanya PR Approver yang boleh menyetujui PR.')
        for rec in self.filtered(lambda r: r.state == 'to_approve'):
            rec.state = 'pr'
            rec.message_post(body=f'PR disetujui oleh {self.env.user.name}.')

    def action_reject(self):
        if not self.env.user.has_group('custom_purchase_request.group_pr_approver'):
            raise UserError('Hanya PR Approver yang boleh menolak PR.')
        for rec in self.filtered(lambda r: r.state == 'to_approve'):
            rec.state = 'draft'
            rec.message_post(body=f'PR dikembalikan ke Draft oleh {self.env.user.name}.')

    @api.onchange('purchase_purpose')
    def _onchange_purchase_purpose(self):
        if self.purchase_purpose == 'non_produksi':
            self.mou_id = False
            self.sale_order_id = False
            self.customer_id = False

    def action_cancel(self):
        for rec in self:
            rec.state = 'cancelled'

    def action_set_draft(self):
        for rec in self:
            rec.state = 'draft'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code(
                    'purchase.request'
                ) or '/'
            vals.setdefault('vendor_normalized', True)
        requests = super().create(vals_list)
        requests._mirror_vendor_names()
        return requests

    @api.depends('request_line_ids', 'request_line_ids.line_type', 'request_line_ids.product_id','request_line_ids.setup_item_id')
    def _compute_line_split(self):
        for rec in self:
            rec.product_line_ids = rec.request_line_ids.filtered(
                lambda l: l.line_type == 'product'
            )

            rec.item_line_ids = rec.request_line_ids.filtered(
                lambda l: l.line_type == 'setup'
            )

    @api.depends('request_line_ids', 'request_line_ids.line_type', 'request_line_ids.product_id',
                 'request_line_ids.setup_item_id')
    def _compute_line_split(self):
        for rec in self:
            rec.product_line_ids = rec.request_line_ids.filtered(lambda l: l.line_type == 'product')
            rec.item_line_ids = rec.request_line_ids.filtered(lambda l: l.line_type == 'setup')

    def _inverse_product_line_ids(self):
        for rec in self:
            other_lines = rec.request_line_ids.filtered(lambda l: l.line_type != 'product')
            rec.request_line_ids = other_lines + rec.product_line_ids

    def _inverse_item_line_ids(self):
        for rec in self:
            other_lines = rec.request_line_ids.filtered(lambda l: l.line_type != 'setup')
            rec.request_line_ids = other_lines + rec.item_line_ids

    @api.onchange('usulan_dana_id')
    def _onchange_usulan_dana(self):
        if not self.usulan_dana_id:
            return

        self.currency_id = self.usulan_dana_id.currency_id.id

        self.request_line_ids = [(5, 0, 0)]

        lines = []

        for ud_line in self.usulan_dana_id.line_ids:

            vals = {
                'price_unit': ud_line.price_unit,
                'tax_ids': [(6, 0, ud_line.tax_ids.ids)],
            }

            if ud_line.product_id:
                vals.update({
                    'line_type': 'product',
                    'product_id': ud_line.product_id.id,
                    'product_qty': ud_line.quantity,
                    'currency_id': ud_line.currency_id.id,
                    'product_uom': ud_line.uom_id.id,
                    'name': ud_line.product_id.display_name,
                })

            elif ud_line.setup_item_id:
                vals.update({
                    'line_type': 'setup',
                    'setup_item_id': ud_line.setup_item_id.id,
                    'item_qty': ud_line.quantity,
                    'name': ud_line.setup_item_id.name,
                })

            lines.append((0, 0, vals))

        self.request_line_ids = lines

    def action_create_usulan_dana(self):
        self.ensure_one()

        lines = []

        for line in self.request_line_ids:
            if line.display_type:
                continue

            if line.product_id:
                lines.append((0, 0, {
                    'line_type': 'product',
                    'product_id': line.product_id.id,
                    'quantity': line.product_qty,
                    'price_unit': line.price_unit,
                    'mou_id': self.mou_id.id,
                    'sale_order_id': (line.sale_order_id or self.sale_order_id).id,
                }))
            if line.setup_item_id:
                lines.append((0, 0, {
                    'line_type': 'setup',
                    'setup_item_id': line.setup_item_id.id,
                    'quantity': line.item_qty,
                    'price_unit': line.price_unit,
                    'mou_id': self.mou_id.id,
                    'sale_order_id': (line.sale_order_id or self.sale_order_id).id,
                }))

        usulan = self.env['usulan.usulan.dana'].create({
            'department_id': self.department_id.id,
            # 'vendor_id': self.vendor_id.id,
            'currency_id': self.currency_id.id,
            'tgl_usulan': self.date_usulan,
            'description': f'Generate dari PR {self.name}',
            # 'purchase_request_name': self.name,
            'line_ids': lines
        })

        self.write({
            'state': 'ud',
            'usulan_dana_id': usulan.id,
        })

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'usulan.usulan.dana',
            'res_id': usulan.id,
            'view_mode': 'form',
            'target': 'current',
        }

class PurchaseRequestLine(models.Model):
    _name = 'purchase.request.line'
    _description = 'Purchase Request Line'

    request_id = fields.Many2one('purchase.request', ondelete='cascade')
    sequence = fields.Integer(default=10)
    display_type = fields.Selection([
        ('line_section', 'Section'),
        ('line_note', 'Note'),
    ])
    product_id = fields.Many2one('product.product', string='Product', required=False)
    description = fields.Text(string='Description')
    product_qty = fields.Float(string='Quantity', default=1.0)
    item_qty = fields.Float(
        string='Item Qty',
        default=1.0
    )
    product_uom = fields.Many2one('uom.uom', string='Unit of Measure')
    price_unit = fields.Float(string='Unit Price')
    tax_ids = fields.Many2many('account.tax', string='Taxes')

    currency_id = fields.Many2one(
        'res.currency',
        store=True
    )

    price_subtotal = fields.Monetary(
        string='Amount',
        compute='_compute_amount',
        store=True,
        currency_field='currency_id'
    )

    date_planned = fields.Date(string='Scheduled Date')
    design_line_id = fields.Many2one(
        'design.usulan.line', string='Design Final',
        domain="[('usulan_id.approval_id.state', '=', 'done'), ('has_final_file', '=', True)]",
        help='File Design Final per produk, dari design yang sudah Done.',
    )
    # design_id: pilihan versi lama, disimpan supaya data lama tidak hilang
    design_id = fields.Many2one(
        'design.approval', string='Design',
        domain="[('state', '=', 'done'), ('has_form_file', '=', True)]",
        help='Design final dari modul Design (status Done dan file final sudah diupload), '
             'supaya bagian PO tahu design barang ini (mis. stiker/label).',
    )
    def action_clear_design(self):
        """Salah pilih: kosongkan design baris ini tanpa menghapus barisnya."""
        self.write({'design_line_id': False, 'design_id': False})

    def action_preview_design(self):
        """Lihat file design produk di pop-up (bisa diunduh dari sana)."""
        self.ensure_one()
        if not self.design_line_id:
            raise UserError('Pilih design dulu.')
        return self.design_line_id.action_preview_final()

    sale_order_id = fields.Many2one(
        'sale.order', string='Sales Order',
        compute='_compute_sale_order_id', store=True, readonly=False, precompute=True,
        help='Default dari Sales Order di header PR; bisa diganti per produk.',
    )

    @api.depends('request_id.sale_order_id')
    def _compute_sale_order_id(self):
        for line in self:
            if not line.sale_order_id:
                line.sale_order_id = line.request_id.sale_order_id

    setup_item_id = fields.Many2one(
        'usulan.dana.setup',
        string="Setup Item",
        required=False
    )

    line_type = fields.Selection([
        ('product', 'Product'),
        ('setup', 'Setup Item'),
    ], required=True, default='product')

    @api.depends('line_type', 'product_qty', 'item_qty', 'price_unit', 'currency_id')
    def _compute_amount(self):
        for line in self:
            currency = line.currency_id or line.request_id.currency_id
            # Item Setup memakai Item Qty, baris produk memakai Quantity.
            amount = (line.item_qty if line.line_type == 'setup' else line.product_qty) * line.price_unit
            line.price_subtotal = currency.round(amount) if currency else amount

class PurchaseRequestBulkMOULine(models.Model):
    _name = 'purchase.request.bulk.mou.line'
    _description = 'Purchase Request Bulk Allocation'

    purchase_request_id = fields.Many2one(
        'purchase.request',
        required=True,
        ondelete='cascade'
    )

    mou_id = fields.Many2one(
        'draft.maklon',
        string='No. MOU',
        required=True
    )

    customer_id = fields.Many2one(
        related='mou_id.nama_cust',
        string='Customer',
        store=True,
        readonly=True
    )

    product_id = fields.Many2one(
        'product.product',
        string='Product',
        required=True
    )

    qty = fields.Float(
        string='Allocated Qty',
        required=True,
        default=1
    )

    uom_id = fields.Many2one(
        'uom.uom',
        string='UoM',
        related='product_id.uom_id',
        store=True,
        readonly=True
    )

    note = fields.Char(
        string='Remarks'
    )

    currency_id = fields.Many2one(
        'res.currency',
        related='purchase_request_id.currency_id',
        store=True,
        readonly=True,
    )

    price_unit = fields.Monetary(
        string='Unit Price',
        currency_field='currency_id',
    )

    price_subtotal = fields.Monetary(
        string='Subtotal',
        compute='_compute_subtotal',
        store=True,
        currency_field='currency_id',
    )

    @api.depends('qty', 'price_unit')
    def _compute_subtotal(self):
        for rec in self:
            rec.price_subtotal = rec.qty * rec.price_unit


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_add_to_purchase_request(self):
        """Tombol di daftar Pilih Vendor: vendor yang dicentang ditambahkan ke PR yang sedang dibuka."""
        request = self.env['purchase.request'].browse(self.env.context.get('pr_request_id') or 0).exists()
        if not request:
            raise UserError('Buka daftar ini lewat tombol "Lihat Semua Vendor" di Purchase Request.')
        new = self - request.vendor_line_ids.partner_id
        last = max(request.vendor_line_ids.mapped('sequence') or [0])
        request.write({'vendor_line_ids': [
            (0, 0, {'partner_id': partner.id, 'sequence': last + 10 * (index + 1)})
            for index, partner in enumerate(new)
        ]})
        return {
            'type': 'ir.actions.act_window',
            'name': request.name,
            'res_model': 'purchase.request',
            'res_id': request.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }


class PurchaseRequestVendor(models.Model):
    _name = 'purchase.request.vendor'
    _description = 'Rekomendasi Vendor pada Purchase Request'
    _order = 'sequence, id'

    request_id = fields.Many2one('purchase.request', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    partner_id = fields.Many2one('res.partner', string='Vendor', required=True)
    jenis = fields.Selection([('online', 'Online'), ('offline', 'Offline')], string='Jenis')
    street = fields.Char(related='partner_id.street', string='Alamat')
    city = fields.Char(related='partner_id.city')
    phone = fields.Char(related='partner_id.phone', string='No WA / Telp')
    email = fields.Char(related='partner_id.email')
    website = fields.Char(related='partner_id.website', string='Website')

    @api.constrains('request_id', 'partner_id')
    def _check_unique_vendor(self):
        for line in self:
            if self.search_count([('request_id', '=', line.request_id.id), ('partner_id', '=', line.partner_id.id),
                                  ('id', '!=', line.id)]):
                raise ValidationError('Vendor %s sudah ada di PR ini.' % line.partner_id.display_name)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.request_id._sync_vendor_ids()
        return lines

    def write(self, vals):
        result = super().write(vals)
        if 'partner_id' in vals or 'sequence' in vals:
            self.request_id._sync_vendor_ids()
        return result

    def unlink(self):
        requests = self.request_id
        result = super().unlink()
        requests._sync_vendor_ids()
        return result
