"""Post invoice hasil import Cash In dan catat pembayarannya menurut Excel.

Pelunasan dicatat sebagai jurnal (bukan payment) ke akun penampungan, supaya saldo bank tidak
bertambah dua kali dengan Jurnal Umum.
"""
import datetime
import re

from odoo import api, fields, models
from odoo.exceptions import UserError

SETTLE_ACCOUNT = 'Penampungan Cash In'
SETTLE_JOURNAL = 'Pelunasan Cash In'
HISTORY = re.compile(r'<li>\s*([A-Z0-9 ]+?)\s+(\d{2}/\d{2}/\d{4}|\(tanpa tanggal\)):\s*([\d.]+)\s*</li>')
STATUS = re.compile(r'Status di Excel:\s*(.*?),\s*dibayar\s*([\d.]+)')


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _cash_in_excel_payments(self):
        """(lunas, total dibayar, [(label, tanggal, nilai)]) dari catatan hasil import."""
        self.ensure_one()
        text = str(self.narration or '')
        match = STATUS.search(text)
        statuses = [s.strip() for s in match.group(1).upper().split(',')] if match else []
        paid = float(match.group(2).replace('.', '')) if match else 0.0
        history = []
        for label, date, value in HISTORY.findall(text):
            date = datetime.datetime.strptime(date, '%d/%m/%Y').date() if date[0] != '(' else None
            history.append((label, date, float(value.replace('.', ''))))
        # Lunas: ada tanggal pelunasan, atau semua barisnya berstatus Lunas.
        settled = any(label == 'PELUNASAN' and date for label, date, _value in history) or (
            bool(statuses) and all(status == 'LUNAS' for status in statuses))
        return settled, paid or sum(item[2] for item in history), history


class CashInSettleWizard(models.TransientModel):
    _name = 'cash.in.settle.wizard'
    _description = 'Selesaikan Invoice Cash In'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    move_ids = fields.Many2many('account.move', string='Invoice', default=lambda self: self._default_moves())
    account_id = fields.Many2one(
        'account.account', string='Akun Penerima Pelunasan',
        domain="[('account_type', 'in', ('asset_cash', 'asset_current')), ('company_ids', 'in', company_id)]",
        help='Kosongkan untuk memakai akun "Penampungan Cash In" (saldo bank tidak berubah). '
             'Memilih rekening bank akan menambah saldo bank tersebut.')
    summary = fields.Text(compute='_compute_summary')

    @api.model
    def _default_moves(self):
        moves = self.env['account.move']
        if self.env.context.get('active_model') == 'account.move':
            moves = moves.browse(self.env.context.get('active_ids'))
        else:
            moves = moves.search([('company_id', '=', self.env.company.id), ('cash_in_key', '!=', False)])
        return moves.filtered(self._can_settle).ids

    @api.model
    def _can_settle(self, move):
        return bool(move.cash_in_key) and move.move_type == 'out_invoice' and (
            move.state == 'draft' or (move.state == 'posted' and move.payment_state in ('not_paid', 'partial')))

    @api.depends('move_ids')
    def _compute_summary(self):
        for wizard in self:
            full = partial = unpaid = 0
            total = 0.0
            for move in wizard.move_ids:
                settled, paid, _history = move._cash_in_excel_payments()
                if settled:
                    full += 1
                    total += move.amount_total
                elif paid:
                    partial += 1
                    total += min(paid, move.amount_total)
                else:
                    unpaid += 1
            wizard.summary = (
                '%s invoice akan di-Post. Lunas: %s. Bayar sebagian: %s. Belum dibayar: %s. '
                'Nilai pelunasan yang dicatat: %s.' % (
                    len(wizard.move_ids), full, partial, unpaid, f'{total:,.0f}'.replace(',', '.')))

    # ------------------------------------------------------------------ proses
    def _get_account(self):
        if self.account_id:
            return self.account_id
        Account = self.env['account.account'].with_company(self.company_id)
        company_domain = [('company_ids', 'in', self.company_id.id)]
        account = Account.search(company_domain + [('name', '=', SETTLE_ACCOUNT)], limit=1)
        if not account:
            code = 11999990
            while Account.with_context(active_test=False).search_count(company_domain + [('code', '=', str(code))]):
                code += 1
            account = Account.sudo().create({
                'code': str(code), 'name': SETTLE_ACCOUNT, 'account_type': 'asset_current',
                'company_ids': [(4, self.company_id.id)],
            })
        return account

    def _get_journal(self):
        Journal = self.env['account.journal'].with_company(self.company_id)
        domain = [('company_id', '=', self.company_id.id)]
        journal = Journal.search(domain + [('name', '=', SETTLE_JOURNAL)], limit=1)
        if not journal:
            code, number = 'CIN', 1
            while Journal.with_context(active_test=False).search_count(domain + [('code', '=', code)]):
                number += 1
                code = 'CIN%s' % number
            journal = Journal.sudo().create(
                {'name': SETTLE_JOURNAL, 'code': code, 'type': 'general', 'company_id': self.company_id.id})
        return journal

    def _portions(self, move, settled, paid, history):
        """[(tanggal, nilai)] yang dicatat, tidak melebihi sisa tagihan."""
        remaining = move.amount_residual
        already = move.amount_total - remaining
        portions = []
        for _label, date, value in sorted(history, key=lambda item: item[1] or move.invoice_date):
            skip = min(already, value)
            already -= skip
            take = min(value - skip, remaining)
            if take > 0.005:
                portions.append((date or move.invoice_date, take))
                remaining -= take
        if not history and paid and not settled:
            take = min(paid, remaining)
            portions.append((move.invoice_date, take))
            remaining -= take
        if settled and remaining > 0.005:
            last = max((date for _l, date, _v in history if date), default=move.invoice_date)
            portions.append((last, remaining))
        return portions

    def action_settle(self):
        self.ensure_one()
        moves = self.move_ids.filtered(lambda m: self._can_settle(m) and m.company_id == self.company_id)
        if not moves:
            raise UserError('Tidak ada invoice Cash In yang perlu diproses.')
        moves.filtered(lambda m: m.state == 'draft').action_post()
        account, journal = self._get_account(), self._get_journal()
        Move = self.env['account.move'].with_company(self.company_id)
        for invoice in moves.sorted(lambda m: (m.invoice_date, m.id)):
            settled, paid, history = invoice._cash_in_excel_payments()
            receivable = invoice.line_ids.filtered(lambda l: l.account_id.account_type == 'asset_receivable')[:1]
            for date, amount in self._portions(invoice, settled, paid, history):
                common = {'partner_id': invoice.commercial_partner_id.id, 'name': 'Pelunasan %s' % invoice.name}
                entry = Move.create({
                    'move_type': 'entry',
                    'journal_id': journal.id,
                    'date': date,
                    'ref': 'Pelunasan %s (Cash In)' % invoice.name,
                    'name': Move._unique_document_name(invoice.name, journal),
                    'doc_numbered': True,
                    'line_ids': [
                        (0, 0, dict(common, account_id=account.id, debit=amount, credit=0.0)),
                        (0, 0, dict(common, account_id=receivable.account_id.id, debit=0.0, credit=amount)),
                    ],
                })
                entry.action_post()
                (receivable | entry.line_ids.filtered(lambda l: l.account_id == receivable.account_id)).reconcile()
        paid_count = len(moves.filtered(lambda m: m.payment_state in ('paid', 'in_payment')))
        partial = len(moves.filtered(lambda m: m.payment_state == 'partial'))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success', 'sticky': True, 'title': 'Cash In selesai diproses',
                'message': '%s invoice di-Post: %s lunas, %s sebagian, %s belum dibayar.' % (
                    len(moves), paid_count, partial, len(moves) - paid_count - partial),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
