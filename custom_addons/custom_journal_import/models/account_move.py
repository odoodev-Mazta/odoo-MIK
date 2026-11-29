"""Nomor jurnal mengikuti nomor dokumen sumbernya (Usulan Dana, invoice, No. Bukti).

Nomor dokumen tidak boleh ikut dalam urutan otomatis Odoo: tanpa pengecualian,
jurnal berikutnya akan melanjutkan angka dari nomor dokumen tersebut.
"""
import re

from odoo import api, fields, models
from odoo.fields import Domain

# Kandidat nomor dokumen di keterangan mutasi bank, mis. 064/HRGA-HR/MIK/I/2026
DOC_TOKEN = re.compile(r'[A-Za-z0-9&\-.]+(?:/[A-Za-z0-9&\-.]+){2,}')
EMPTY_NAMES = (False, '', '/', 'New')


class AccountMove(models.Model):
    _inherit = 'account.move'

    doc_numbered = fields.Boolean(string='Nomor dari Dokumen', readonly=True, copy=False)
    # Sengaja bukan usulan_dana_id: field itu memicu pelunasan otomatis saat posting.
    source_usulan_id = fields.Many2one(
        'usulan.usulan.dana', string='Usulan Dana Sumber', readonly=True, copy=False,
        index='btree_not_null')
    journal_import_key = fields.Char(readonly=True, copy=False, index='btree_not_null')

    # ------------------------------------------------------------------ sequence
    def _sequence_matches_date(self):
        # Tahun pada nomor dokumen boleh berbeda dengan tanggal jurnal.
        if self.doc_numbered:
            return True
        return super()._sequence_matches_date()

    def _must_check_constrains_date_sequence(self):
        if self.doc_numbered:
            return False
        return super()._must_check_constrains_date_sequence()

    def _get_last_sequence_domain(self, relaxed=False):
        this = self.with_context(skip_doc_numbered=True)
        where_string, params = super(AccountMove, this)._get_last_sequence_domain(relaxed)
        return where_string + " AND doc_numbered IS NOT TRUE ", params

    @api.model
    def _search(self, domain, *args, **kwargs):
        if self.env.context.get('skip_doc_numbered'):
            domain = Domain(domain) & Domain('doc_numbered', '!=', True)
        return super()._search(domain, *args, **kwargs)

    def _compute_made_sequence_gap(self):
        super()._compute_made_sequence_gap()
        self.filtered('doc_numbered').made_sequence_gap = False

    # ------------------------------------------------------------------ nomor
    @api.model
    def _unique_document_name(self, number, journal, exclude_id=False, taken=None):
        """`number`, atau `number (2)`, `(3)` ... bila sudah dipakai di jurnal yang sama."""
        domain = [('journal_id', '=', journal.id), ('name', '=like', self._like_escape(number) + '%')]
        if exclude_id:
            domain.append(('id', '!=', exclude_id))
        used = set(self.sudo().search(domain).mapped('name')) | (taken or set())
        name, counter = number, 1
        while name in used:
            counter += 1
            name = '%s (%s)' % (number, counter)
        return name

    @staticmethod
    def _like_escape(value):
        return value.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_')

    def _get_source_document(self):
        """(nomor dokumen, Usulan Dana) untuk jurnal ini; nomor False bila tidak ada."""
        self.ensure_one()
        Schedule = self.env['usulan.payment.schedule'].sudo()
        usulan = self.env['usulan.usulan.dana']
        if self.move_type == 'in_invoice':
            schedules = Schedule.search([('vendor_bill_id', '=', self.id)])
            usulan = self._usulan_of_schedules(schedules)
        elif self.move_type == 'entry':
            payment = self.origin_payment_id
            usulan = self.usulan_dana_id or self.source_usulan_id or payment.source_usulan_id
            if not usulan and payment:
                usulan = self._usulan_of_schedules(Schedule.search([('payment_id', '=', payment.id)]))
                if not usulan:
                    for invoice in payment.invoice_ids.sorted('id'):
                        if invoice.name not in EMPTY_NAMES:
                            return invoice.name, invoice.source_usulan_id
            if not usulan and self.statement_line_id:
                return self._document_from_label(self.statement_line_id.payment_ref)
        if usulan and usulan.name not in EMPTY_NAMES:
            return usulan.name, usulan
        return False, usulan

    def _usulan_of_schedules(self, schedules):
        usulan = schedules.line_id.usulan_id | schedules.plan_payment_id.usulan_dana_id
        return usulan.sorted('id')[:1]

    def _document_from_label(self, label):
        """Nomor Usulan Dana / invoice yang tertulis di keterangan mutasi bank."""
        Usulan = self.env['usulan.usulan.dana'].sudo()
        for token in DOC_TOKEN.findall(label or ''):
            exact = self._like_escape(token)
            usulan = Usulan.search([('name', '=ilike', exact)], limit=1)
            if usulan:
                return usulan.name, usulan
            invoice = self.sudo().search([
                ('company_id', '=', self.company_id.id),
                ('move_type', 'in', ('out_invoice', 'in_invoice')),
                ('state', '=', 'posted'),
                ('name', '=ilike', exact),
            ], limit=1)
            if invoice:
                return invoice.name, invoice.source_usulan_id
        return False, Usulan

    def _apply_document_number(self):
        for move in self:
            # Nomor yang sudah ada (termasuk yang diketik manual) tidak diganti.
            if move.posted_before or move.name not in EMPTY_NAMES or not move.journal_id:
                continue
            number, usulan = move._get_source_document()
            if not number:
                continue
            move.write({
                'doc_numbered': True,
                'source_usulan_id': usulan.id,
                'name': self._unique_document_name(number, move.journal_id, exclude_id=move.id),
            })

    # ------------------------------------------------------------------ draft
    def _sync_usulan_number(self):
        """Nomor jurnal draft mengikuti "UD Terkait"; dikosongkan lagi bila UD dihapus."""
        for move in self:
            if move.move_type != 'entry' or move.state != 'draft' or move.posted_before:
                continue
            # Nomor yang diketik manual tidak diganti.
            if move.name not in EMPTY_NAMES and not move.doc_numbered:
                continue
            usulan = move.usulan_dana_id
            if usulan and usulan.name not in EMPTY_NAMES and move.journal_id:
                if (move.doc_numbered and move.name and move.source_usulan_id == usulan
                        and move.name.startswith(usulan.name)):
                    continue
                move.update({
                    'name': self._unique_document_name(usulan.name, move.journal_id, exclude_id=move._origin.id),
                    'doc_numbered': True,
                    'source_usulan_id': usulan,
                })
            elif not usulan and move.doc_numbered and not move.journal_import_key:
                move.update({'name': False, 'doc_numbered': False, 'source_usulan_id': False})

    @api.onchange('usulan_dana_id', 'journal_id')
    def _onchange_usulan_number(self):
        self._sync_usulan_number()

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        moves.filtered('usulan_dana_id')._sync_usulan_number()
        return moves

    def write(self, vals):
        result = super().write(vals)
        if 'usulan_dana_id' in vals:
            self._sync_usulan_number()
        return result

    def _post(self, soft=True):
        self._apply_document_number()
        return super()._post(soft=soft)
