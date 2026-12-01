"""Invoice customer yang dibuat langsung (tanpa Sales Order) dengan nomor format MIK."""
import re

from odoo import api, fields, models

ROMAN = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI', 'XII']
# jenis: (kode pada nomor, akhiran)
FORMATS = {'rgs': ('RGS', ''), 'mkl': ('MKL', '/00')}
REGISTRATION_PRODUCT = 'BIAYA REGISTRASI'
REGISTRATION_PRICE = 500000.0


class AccountMove(models.Model):
    _inherit = 'account.move'

    jenis_invoice = fields.Selection(
        [('mkl', 'Maklon / Produk'), ('rgs', 'Registrasi')], string='Jenis Invoice', copy=False,
        help='Menentukan nomor invoice: INV-001/RGS/MIK/XII/2026 atau INV-001/MKL/MIK/XII/2026/00. '
             'Kosongkan untuk memakai nomor Odoo biasa.')

    cash_in_key = fields.Char(readonly=True, copy=False, index='btree_not_null')

    # ------------------------------------------------------------------ nomor
    def _invoice_number_parts(self):
        """(awalan pencarian, akhiran) untuk jenis dan bulan invoice ini."""
        self.ensure_one()
        code, suffix = FORMATS[self.jenis_invoice]
        date = self.invoice_date or fields.Date.context_today(self)
        return '/%s/MIK/%s/%s' % (code, ROMAN[date.month - 1], date.year), suffix

    def _next_invoice_number(self):
        """Nomor urut kembali ke 001 tiap bulan, per jenis."""
        middle, suffix = self._invoice_number_parts()
        domain = [('company_id', '=', self.company_id.id), ('name', '=like', 'INV-%' + middle + '%')]
        if self._origin.id:
            domain.append(('id', '!=', self._origin.id))
        highest = 0
        for name in self.sudo().search(domain).mapped('name'):
            match = re.match(r'INV-(\d+)/', name)
            if match:
                highest = max(highest, int(match.group(1)))
        return 'INV-%03d%s%s' % (highest + 1, middle, suffix)

    def _sync_invoice_number(self):
        for move in self:
            if move.move_type != 'out_invoice' or move.state != 'draft' or move.posted_before:
                continue
            if move.cash_in_key:    # hasil import: nomor mengikuti Excel
                continue
            # Nomor yang diketik manual tidak diganti.
            if move.name not in (False, '', '/') and not move.doc_numbered:
                continue
            if not move.jenis_invoice:
                if move.doc_numbered:
                    move.update({'name': False, 'doc_numbered': False})
                continue
            if move.jenis_invoice == 'rgs' and move.timeline_stage != 'reg':
                move.timeline_stage = 'reg'  # tersambung ke tahap Biaya Registrasi
            elif move.jenis_invoice == 'mkl' and move.timeline_stage == 'reg':
                move.timeline_stage = False
            middle, suffix = move._invoice_number_parts()
            if move.doc_numbered and move.name and middle + suffix in move.name:
                taken = move.sudo().search_count([
                    ('company_id', '=', move.company_id.id), ('name', '=', move.name),
                    ('id', '!=', move._origin.id)])
                if not taken:
                    continue
            move.update({'name': move._next_invoice_number(), 'doc_numbered': True})

    # ------------------------------------------------------------------ isi otomatis
    @api.onchange('jenis_invoice', 'invoice_date', 'journal_id')
    def _onchange_jenis_invoice(self):
        self._sync_invoice_number()

    @api.onchange('jenis_invoice', 'mou_id')
    def _onchange_registration_partner(self):
        if self.jenis_invoice == 'rgs' and self.mou_id and not self.partner_id:
            self.partner_id = self.mou_id.nama_cust

    def _fill_registration_lines(self):
        """Invoice Registrasi yang disimpan tanpa baris: satu baris BIAYA REGISTRASI per produk
        MOU, tanpa pajak (mengikuti rekap Cash In). Harga dan pajak tetap bisa diubah."""
        product = self.env['product.product'].search([('name', '=ilike', REGISTRATION_PRODUCT)], limit=1)
        for move in self:
            if (move.move_type != 'out_invoice' or move.state != 'draft' or move.jenis_invoice != 'rgs'
                    or not move.mou_id or move.invoice_line_ids):
                continue
            commands = [(0, 0, {
                'product_id': product.id,
                'name': '%s - %s' % (REGISTRATION_PRODUCT, line.product.display_name),
                'quantity': 1,
                'price_unit': REGISTRATION_PRICE,
                'tax_ids': [(5, 0, 0)],
            }) for line in move.mou_id.maklon_line_ids.filtered('product')]
            if commands:
                move.invoice_line_ids = commands

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        moves.filtered('jenis_invoice')._sync_invoice_number()
        moves.filtered('jenis_invoice')._fill_registration_lines()
        return moves

    def write(self, vals):
        result = super().write(vals)
        if 'jenis_invoice' in vals or 'invoice_date' in vals:
            self._sync_invoice_number()
        if 'jenis_invoice' in vals or 'mou_id' in vals:
            self._fill_registration_lines()
        return result

    def _post(self, soft=True):
        self.filtered('jenis_invoice')._sync_invoice_number()
        return super()._post(soft=soft)
