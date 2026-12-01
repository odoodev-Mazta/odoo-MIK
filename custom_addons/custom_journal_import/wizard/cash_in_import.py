"""Import rekap Cash In (Excel) menjadi invoice customer draft: preview dulu, baru dibuat.

Satu No Invoice = satu invoice. Pembayaran DP/BP/Pelunasan TIDAK dibuat sebagai payment
(uang masuknya umumnya sudah tercatat di Jurnal Umum); riwayatnya disimpan di catatan invoice.
"""
import base64
import datetime
import io
import json
import re
from collections import Counter, defaultdict

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.invoice_number import REGISTRATION_PRODUCT, ROMAN

INCOME_CODE = '410000'
PAYMENT_COLUMNS = [('DP 1', 'TANGGAL DP 1'), ('BP 2', 'TANGGAL BP 2'), ('BP 3', 'TANGGAL BP 3'),
                   ('BP 4', 'TANGGAL BP 4'), ('BP 5', 'TANGGAL BP 5'), ('PELUNASAN', 'TANGGAL PELUNASAN')]
REQUIRED = ['JENIS PENERIMAAN DANA', 'NO INVOICE', 'NAMA CUSTOMER', 'NAMA PRODUK', 'QTY', 'HNA', 'SUBTOTAL']
TITLES = {'dr', 'drg', 'prof', 'ibu', 'bapak', 'bu', 'pak'}


def _text(value):
    return '' if value is None else ' '.join(str(value).split())


def _amount(value):
    return float(value) if isinstance(value, (int, float)) else 0.0


def _number_key(value):
    """Nomor invoice untuk dibandingkan: tanpa spasi, tanpa akhiran ' (2)'."""
    return re.sub(r'\s+', '', re.sub(r'\s\(\d+\)$', '', str(value or ''))).upper()


def _name_key(value):
    words = re.findall(r'[a-z0-9]+', re.sub(r'^\s*\[[^\]]*\]', '', str(value or '')).lower())
    return ''.join(word for word in words if word not in TITLES)


def _name_variants(value):
    """Cara lain menulis nama yang sama: tanpa gelar/kurung, bagian sebelum '/', isi kurung."""
    name = str(value or '')
    plain = re.sub(r'\([^)]*\)', ' ', name)
    candidates = [plain, plain.split(',')[0], plain.split('/')[0].split(',')[0]]
    candidates += re.findall(r'\(([^)]{6,})\)', name)
    return [key for key in dict.fromkeys(_name_key(c) for c in candidates) if len(key) >= 5]


def _clean_customer(value):
    """'Pelunasan dr Farina (decon Gel) Tahap II' -> 'dr Farina'."""
    name = _text(value)
    match = re.match(r'(?i)^(pelunasan|dp|bp)\b[\s\-:]*(.+)$', name)
    if match:
        name = re.sub(r'(?i)\s*\btahap\b.*$', '', match.group(2))
        name = re.sub(r'\s*\([^)]*\)\s*$', '', name)
    return name.strip(' -,')


def _number_period(number):
    """(bulan, tahun) dari nomor seperti .../09/2025 atau .../X/2026/00."""
    match = re.search(r'/(\d{1,2}|[IVX]+)/(20\d\d)(?:/\d+)?$', _number_key(number))
    if not match:
        return None
    month = match.group(1)
    month = int(month) if month.isdigit() else (ROMAN.index(month) + 1 if month in ROMAN else 0)
    return (month, int(match.group(2))) if 1 <= month <= 12 else None


def _rupiah(value):
    return f'{value:,.0f}'.replace(',', '.')


class CashInImportWizard(models.TransientModel):
    _name = 'cash.in.import.wizard'
    _description = 'Import Cash In'

    file = fields.Binary(string='File Excel', required=True, attachment=False)
    filename = fields.Char()
    company_id = fields.Many2one(
        'res.company', string='Perusahaan', required=True, default=lambda self: self.env.company)
    year = fields.Integer(string='Tahun', help='Isi 0 untuk semua tahun.')
    journal_id = fields.Many2one(
        'account.journal', string='Jurnal Penjualan',
        domain="[('type', '=', 'sale'), ('company_id', '=', company_id)]",
        help='Kosongkan untuk memakai jurnal penjualan utama.')
    auto_settle = fields.Boolean(
        string='Langsung Post & Tandai Lunas', default=True,
        help='Yang punya tanggal pelunasan / berstatus Lunas menjadi Paid, bayar sebagian menjadi Partial. '
             'Yang belum dibayar tetap Draft.')
    settle_account_id = fields.Many2one(
        'account.account', string='Akun Penerima Pelunasan',
        domain="[('account_type', 'in', ('asset_cash', 'asset_current')), ('company_ids', 'in', company_id)]",
        help='Kosongkan untuk memakai "Penampungan Cash In" (saldo bank tidak berubah).')
    state = fields.Selection([('upload', 'Upload'), ('preview', 'Preview'), ('done', 'Selesai')], default='upload')
    summary = fields.Text(readonly=True)
    line_ids = fields.One2many('cash.in.import.line', 'wizard_id')
    ready_line_ids = fields.One2many(
        'cash.in.import.line', 'wizard_id', domain=[('status', 'in', ('ready', 'check', 'update'))])
    existing_line_ids = fields.One2many(
        'cash.in.import.line', 'wizard_id', domain=[('status', 'in', ('duplicate', 'journal'))])
    error_line_ids = fields.One2many(
        'cash.in.import.line', 'wizard_id', domain=[('status', '=', 'error')])
    move_ids = fields.Many2many('account.move')

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'name': 'Import Cash In', 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'current'}

    # ------------------------------------------------------------------ baca file
    def _read_invoices(self):
        """{nomor: [baris]} dalam urutan file."""
        import openpyxl
        try:
            book = openpyxl.load_workbook(
                io.BytesIO(base64.b64decode(self.file)), read_only=True, data_only=True)
        except Exception as error:
            raise UserError('File tidak bisa dibaca. Pastikan formatnya .xlsx.\n%s' % error)
        for sheet in book.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            for header_index, row in enumerate(rows[:10]):
                columns = {_text(cell).upper(): position for position, cell in enumerate(row) if _text(cell)}
                if all(name in columns for name in REQUIRED):
                    break
            else:
                continue
            break
        else:
            raise UserError('Kolom %s tidak ditemukan di file ini.' % ', '.join(REQUIRED))

        invoices, no_number = defaultdict(list), []
        for number, row in enumerate(rows[header_index + 1:], header_index + 2):
            def cell(name):
                position = columns.get(name)
                return row[position] if position is not None and position < len(row) else None
            if not any(_text(cell(name)) for name in ('NO INVOICE', 'NAMA CUSTOMER', 'NAMA PRODUK')):
                continue
            payments = []
            for label, date_label in PAYMENT_COLUMNS:
                value, date = _amount(cell(label)), cell(date_label)
                if value:
                    date = date.date() if isinstance(date, datetime.datetime) else None
                    payments.append((label, date, value))
            year = cell('TAHUN')
            data = {
                'row': number,
                'kind': _text(cell('JENIS PENERIMAAN DANA')).upper(),
                'number': _text(cell('NO INVOICE')),
                'link': _text(cell('INVOICE')),
                'year': int(year) if isinstance(year, (int, float)) else 0,
                'customer': _text(cell('NAMA CUSTOMER')),
                'product': _text(cell('NAMA PRODUK')),
                'qty': _amount(cell('QTY')),
                'price': _amount(cell('HNA')),
                'subtotal': _amount(cell('SUBTOTAL')),
                'status': _text(cell('STATUS PEMBAYARAN')).upper(),
                'paid': _amount(cell('TOTAL PEMBAYARAN')),
                'payments': payments,
            }
            if len(_number_key(data['number'])) > 3:
                invoices[_number_key(data['number'])].append(data)
            else:
                no_number.append(data)
        return invoices, no_number

    # ------------------------------------------------------------------ pencocokan
    def _partner_index(self):
        """(nama persis, nama versi ringkas) -> daftar partner."""
        exact, loose = defaultdict(list), defaultdict(list)
        partners = self.env['res.partner'].search(
            [('company_id', 'in', (False, self.company_id.id))], order='customer_rank desc, id')
        for partner in partners:
            key = _name_key(partner.name)
            if key:
                exact[key].append(partner)
            for variant in _name_variants(partner.name):
                loose[variant].append(partner)
        return exact, loose

    def _match_partner(self, name, index):
        exact, loose = index
        key = _name_key(name)
        if not key:
            return False, ''
        if key in exact:
            return exact[key][0], ''
        # Nama versi ringkas hanya dipakai bila menunjuk tepat satu partner.
        for variant in _name_variants(name):
            found = {partner.id: partner for partner in loose.get(variant, [])}
            if len(found) == 1:
                partner = next(iter(found.values()))
                return partner, 'Customer dicocokkan ke "%s", periksa' % partner.name
        return False, 'Customer baru akan dibuat: %s' % name

    def _existing_index(self):
        moves = self.env['account.move'].with_company(self.company_id).search(
            [('company_id', '=', self.company_id.id), ('state', '!=', 'cancel')])
        by_number = defaultdict(list)
        for move in moves:
            if move.name and move.name != '/':
                by_number[_number_key(move.name)].append(move)
        cash = defaultdict(list)    # nilai uang masuk -> [tanggal, nomor jurnal, terpakai]
        entry_lines = moves.filtered(lambda m: m.move_type == 'entry').line_ids
        for line in entry_lines.filtered(lambda l: l.account_id.account_type == 'asset_cash' and l.debit):
            cash[round(line.debit)].append([line.date, line.move_id.name or 'draft', False])
        totals = {}
        for move in moves.filtered(lambda m: m.move_type == 'out_invoice'):
            totals.setdefault((move.partner_id.id, round(move.amount_total)), []).append(
                [move.invoice_date or move.date, move.name or 'draft', False])
        imported = {move.cash_in_key: move for move in moves if move.cash_in_key}
        return by_number, cash, totals, imported

    @staticmethod
    def _group_payments(payments):
        grouped = {}
        for label, date, value in payments:
            key = (label, str(date) if date else '')
            grouped[key] = grouped.get(key, 0.0) + value
        return [(label, date, value) for (label, date), value in grouped.items()]

    def _compare_imported(self, move, settled, paid, total):
        """Invoice yang sudah pernah diimport: perlu diperbarui menurut Excel terbaru atau tidak."""
        notes = []
        if abs(move.amount_total - total) > 1:
            notes.append('Tagihan di Excel %s berbeda dengan Odoo %s (nilai invoice tidak diubah)'
                         % (_rupiah(total), _rupiah(move.amount_total)))
        target = 'Lunas' if settled else ('Bayar sebagian' if paid else '')
        already = move.amount_total - move.amount_residual
        changed = target and (move.state == 'draft' or (
            move.state == 'posted' and move.payment_state in ('not_paid', 'partial')
            and (settled or min(paid, move.amount_total) > already + 1)))
        if changed:
            before = 'Draft' if move.state == 'draft' else dict(
                move._fields['payment_state']._description_selection(self.env))[move.payment_state]
            return 'update', '; '.join(['%s: %s -> %s' % (move.name, before, target)] + notes)
        return 'duplicate', '; '.join(['Sudah pernah diimport, tidak ada perubahan'] + notes)

    # ------------------------------------------------------------------ preview
    def action_preview(self):
        self.ensure_one()
        invoices, no_number = self._read_invoices()
        partners = self._partner_index()
        by_number, cash, totals, imported = self._existing_index()
        result = []
        for key, rows in invoices.items():
            years = {r['year'] for r in rows}
            if self.year and self.year not in years:
                continue
            errors, notes, warnings = [], [], []
            names = [_clean_customer(r['customer']) for r in rows
                     if r['customer'] and not re.match(r'(?i)^(pelunasan|dp|bp)\b', r['customer'])]
            names = names or [_clean_customer(r['customer']) for r in rows if r['customer']]
            customer = Counter(names).most_common(1)[0][0] if names else ''
            if len({_name_key(n) for n in names}) > 1:
                warnings.append('Nama customer berbeda: %s' % ' / '.join(sorted(set(names))))
            partner, partner_note = self._match_partner(customer, partners)
            if partner_note:
                notes.append(partner_note)
            if not customer:
                errors.append('Nama customer kosong')

            kinds = Counter(r['kind'] for r in rows if r['kind'])
            # Invoice yang memuat produk dianggap Maklon; baris registrasinya tetap memakai Biaya Registrasi.
            kind = 'rgs' if set(kinds) == {'REGISTRASI'} else 'mkl'
            if len(kinds) > 1:
                warnings.append('Jenis campuran: %s' % ', '.join(kinds))

            values = []
            for r in rows:
                subtotal = r['subtotal'] or r['qty'] * r['price']
                if subtotal <= 0:
                    continue
                qty, price, label = r['qty'], r['price'], r['product'] or r['number']
                if not qty or abs(qty * price - subtotal) > 1:
                    if qty and price:
                        warnings.append('Baris %s: Qty x HNA tidak sama dengan Subtotal, dipakai Subtotal' % r['row'])
                    label = '%s (qty %g)' % (label, qty) if qty else label
                    qty, price = 1.0, subtotal
                values.append({'product': r['product'], 'label': label, 'qty': qty, 'price': price,
                               'registration': r['kind'] == 'REGISTRASI'})
            if not values:
                errors.append('Tidak ada baris bernilai')
            total = sum(v['qty'] * v['price'] for v in values)
            paid = sum(r['paid'] for r in rows)
            if paid > total + 1:
                warnings.append('Dibayar %s lebih besar dari tagihan' % _rupiah(paid))
            elif all(r['status'] == 'LUNAS' for r in rows) and paid + 1 < total:
                warnings.append('Status Lunas tetapi dibayar %s' % _rupiah(paid))

            payments = [p for r in rows for p in r['payments']]
            dates = sorted(p[1] for p in payments if p[1])
            period = _number_period(rows[0]['number'])
            if period:
                inside = [d for d in dates if (d.month, d.year) == period]
                date = inside[0] if inside else datetime.date(period[1], period[0], 1)
            elif dates:
                date = dates[0]
            else:
                date = datetime.date(max(years) or fields.Date.today().year, 1, 1)
                warnings.append('Tanggal invoice tidak diketahui, periksa')

            status, reason = 'ready', ''
            same = by_number.get(key, [])
            existing = imported.get(key)
            statuses = {r['status'] for r in rows if r['status']}
            settled = any(label == 'PELUNASAN' and d for label, d, _v in payments) or statuses == {'LUNAS'}
            if existing:
                status, reason = self._compare_imported(existing, settled, paid, total)
            elif any(m.move_type == 'out_invoice' for m in same):
                status, reason = 'duplicate', 'Invoice bernomor sama sudah ada di Odoo'
            elif same:
                status, reason = 'journal', 'Nomor ini sudah ada di jurnal: %s' % same[0].name
            else:
                per_date = defaultdict(float)
                for _label, pay_date, value in payments:
                    if pay_date:
                        per_date[pay_date] += value
                found = []
                for pay_date, value in per_date.items():
                    entry = next((e for e in cash.get(round(value), [])
                                  if not e[2] and abs((e[0] - pay_date).days) <= 3), None)
                    if entry:
                        entry[2] = True
                        found.append('%s (%s)' % (entry[1], entry[0].strftime('%d/%m/%Y')))
                if found:
                    status, reason = 'journal', 'Uang masuk sudah ada di jurnal: %s' % ', '.join(found)
                elif partner:
                    # Satu invoice Odoo hanya dianggap pasangan satu invoice Excel, dan tanggalnya berdekatan.
                    twin = next((e for e in totals.get((partner.id, round(total)), [])
                                 if not e[2] and e[0] and abs((e[0] - date).days) <= 45), None)
                    if twin:
                        twin[2] = True
                        status, reason = 'duplicate', 'Customer dan nilai sama dengan invoice %s' % twin[1]
            if errors and not existing:
                status, reason = 'error', '; '.join(errors)
            elif status == 'ready' and warnings:
                status = 'check'
            result.append({
                'wizard_id': self.id,
                'selected': status in ('ready', 'check', 'update'),
                'imported_before': bool(existing) and status != 'update',
                'move_id': existing.id if existing else False,
                'status': status,
                'row': rows[0]['row'],
                'number': rows[0]['number'],
                'kind': kind,
                'date': date,
                'customer_name': customer,
                'partner_id': existing.partner_id.id if existing else (partner.id if partner else False),
                'total': total,
                'paid': paid,
                'note': '; '.join(filter(None, [reason] + warnings + notes)),
                'values': json.dumps({
                    'lines': values,
                    'link': next((r['link'] for r in rows if r['link'].startswith('http')), ''),
                    'payments': self._group_payments(payments),
                    'status': ', '.join(sorted({r['status'] for r in rows if r['status']})),
                }),
            })
        for r in no_number:
            if self.year and r['year'] != self.year:
                continue
            result.append({
                'wizard_id': self.id, 'selected': False, 'status': 'error', 'row': r['row'],
                'number': r['number'], 'customer_name': r['customer'], 'total': r['subtotal'],
                'paid': r['paid'], 'note': 'Baris tanpa No Invoice yang jelas', 'values': '{}',
            })
        if not result:
            raise UserError('Tidak ada data untuk tahun yang dipilih.')
        self.line_ids.unlink()
        self.env['cash.in.import.line'].create(result)
        counts = Counter(r['status'] for r in result)
        self.write({
            'state': 'preview',
            'summary': '%s invoice dibaca. Baru siap: %s. Perlu dicek (dicentang): %s. Diperbarui statusnya: %s. '
                       'Sudah ada, dilewati: %s. Uang masuk sudah di jurnal: %s. Bermasalah: %s.' % (
                           len(result), counts['ready'], counts['check'], counts['update'], counts['duplicate'],
                           counts['journal'], counts['error']),
        })
        return self._reopen()

    # ------------------------------------------------------------------ import
    def action_import(self):
        self.ensure_one()
        lines = self.line_ids.filtered(
            lambda l: l.selected and l.status != 'error' and not l.imported_before)
        if not lines:
            raise UserError('Tidak ada invoice yang dicentang untuk diimport.')
        company = self.company_id
        Move = self.env['account.move'].with_company(company)
        updates = lines.filtered('move_id')
        lines -= updates
        if Move.search_count([('company_id', '=', company.id), ('state', '!=', 'cancel'),
                              ('cash_in_key', 'in', [_number_key(l.number) for l in lines])]):
            raise UserError('Sebagian invoice baru saja diimport. Klik "Baca Ulang" dulu.')
        journal = self.journal_id or self.env['account.journal'].search(
            [('company_id', '=', company.id), ('type', '=', 'sale')], limit=1)
        if not journal:
            raise UserError('Jurnal penjualan untuk %s belum ada.' % company.name)
        income = self.env['account.account'].with_company(company).search(
            [('code', '=', INCOME_CODE), ('company_ids', 'in', company.id)], limit=1) or journal.default_account_id
        products = {}
        for product in self.env['product.product'].with_company(company).search([('sale_ok', '=', True)], order='id desc'):
            products[_name_key(product.name)] = product
        registration = self.env['product.product'].search([('name', '=ilike', REGISTRATION_PRODUCT)], limit=1)

        new_partners, taken, vals_list = {}, set(), []
        for line in lines.sorted(lambda l: (l.date, l.id)):
            data = json.loads(line.values)
            partner = line.partner_id
            if not partner:
                key = _name_key(line.customer_name)
                if key not in new_partners:
                    new_partners[key] = self.env['res.partner'].create(
                        {'name': line.customer_name, 'customer_rank': 1})
                partner = new_partners[key]
            commands = []
            for value in data['lines']:
                vals = {'name': value['label'], 'quantity': value['qty'], 'price_unit': value['price'],
                        'tax_ids': [(5, 0, 0)]}
                if value['registration'] and registration:
                    vals['product_id'] = registration.id
                    vals['name'] = '%s - %s' % (REGISTRATION_PRODUCT, value['label'])
                else:
                    product = products.get(_name_key(value['product']))
                    if product:
                        vals['product_id'] = product.id
                    elif income:
                        vals['account_id'] = income.id
                commands.append((0, 0, vals))
            narration = self._narration(data, line.paid)
            name = Move._unique_document_name(line.number, journal, taken=taken)
            taken.add(name)
            vals_list.append({
                'move_type': 'out_invoice',
                'journal_id': journal.id,
                'partner_id': partner.id,
                'invoice_date': line.date,
                'name': name,
                'doc_numbered': True,
                'cash_in_key': _number_key(line.number),
                'jenis_invoice': line.kind,
                'timeline_stage': 'reg' if line.kind == 'rgs' else False,
                'mou_id': line.mou_id.id,
                'narration': narration,
                'invoice_line_ids': commands,
            })
        created = Move.create(vals_list)
        for line in updates:
            line.move_id.narration = self._narration(json.loads(line.values), line.paid)
        moves = created | updates.move_id
        settled_count = 0
        if self.auto_settle:
            # Yang belum dibayar sama sekali dibiarkan Draft.
            targets = moves.filtered(lambda m: any(m._cash_in_excel_payments()[:2])
                                     and self.env['cash.in.settle.wizard']._can_settle(m))
            if targets:
                self.env['cash.in.settle.wizard'].create({
                    'company_id': company.id,
                    'account_id': self.settle_account_id.id,
                    'move_ids': [(6, 0, targets.ids)],
                }).action_settle()
                settled_count = len(targets)
        paid_count = len(moves.filtered(lambda m: m.payment_state in ('paid', 'in_payment')))
        self.write({
            'state': 'done',
            'move_ids': [(6, 0, moves.ids)],
            'summary': '%s invoice baru, %s diperbarui (%s customer baru). Diselesaikan: %s, lunas: %s, '
                       'masih draft: %s.' % (
                           len(created), len(updates), len(new_partners), settled_count, paid_count,
                           len(moves.filtered(lambda m: m.state == 'draft'))),
        })
        return self.action_view_moves()

    @staticmethod
    def _narration(data, paid):
        """Catatan invoice; dibaca lagi saat mencatat pelunasan."""
        history = Markup('').join(
            Markup('<li>%s %s: %s</li>') % (
                label, datetime.date.fromisoformat(d).strftime('%d/%m/%Y') if d else '(tanpa tanggal)', _rupiah(value))
            for label, d, value in data['payments'])
        narration = Markup('<p>Import Cash In. Status di Excel: %s, dibayar %s.</p><ul>%s</ul>') % (
            data['status'] or '-', _rupiah(paid), history)
        if data['link']:
            narration += Markup('<p><a href="%s" target="_blank">Dokumen invoice</a></p>') % data['link']
        return narration

    def action_view_moves(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Hasil Import Cash In',
            'res_model': 'account.move',
            'view_mode': 'list,form',
            'views': [(self.env.ref('account.view_out_invoice_tree').id, 'list'), (False, 'form')],
            'domain': [('id', 'in', self.move_ids.ids)],
            'context': {'default_move_type': 'out_invoice'},
        }

    def action_back(self):
        self.ensure_one()
        self.line_ids.unlink()
        self.write({'state': 'upload', 'summary': False})
        return self._reopen()


class CashInImportLine(models.TransientModel):
    _name = 'cash.in.import.line'
    _description = 'Preview Import Cash In'
    _order = 'id'

    wizard_id = fields.Many2one('cash.in.import.wizard', required=True, ondelete='cascade')
    selected = fields.Boolean(string='Import')
    imported_before = fields.Boolean()
    move_id = fields.Many2one('account.move', string='Invoice Odoo')
    status = fields.Selection([
        ('ready', 'Siap'), ('check', 'Perlu Dicek'), ('update', 'Perbarui Status'), ('duplicate', 'Sudah Ada'),
        ('journal', 'Sudah di Jurnal'), ('error', 'Bermasalah')])
    row = fields.Integer(string='Baris')
    number = fields.Char(string='No. Invoice')
    kind = fields.Selection([('mkl', 'Maklon / Produk'), ('rgs', 'Registrasi')], string='Jenis')
    date = fields.Date(string='Tanggal Invoice')
    customer_name = fields.Char(string='Customer di Excel')
    partner_id = fields.Many2one('res.partner', string='Customer Odoo',
                                 help='Kosong berarti dibuat customer baru.')
    mou_id = fields.Many2one('draft.maklon', string='No. MOU')
    total = fields.Float(string='Tagihan', digits=(16, 2))
    paid = fields.Float(string='Dibayar (Excel)', digits=(16, 2))
    note = fields.Char(string='Catatan')
    values = fields.Text()
