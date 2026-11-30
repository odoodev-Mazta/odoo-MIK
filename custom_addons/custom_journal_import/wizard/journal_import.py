import base64
import datetime
import hashlib
import io
import json
from collections import Counter, defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError

from . import excel_reader

MONTH_SELECTION = [(str(number), label) for number, label in enumerate(
    ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus',
     'September', 'Oktober', 'November', 'Desember'], 1)]

# Kode di Excel yang tidak ada di daftar akun Odoo.
CODE_MAP = {
    '111000': '11110001',   # Kas -> Cash
    '219002': '219001', '219003': '219001', '219004': '219001', '219900': '219001',
    '555124': '5551240',    # Bea Masuk Impor
}
CODE_MAP.update({'69900%s' % number: '699000' for number in range(1, 10)})
# Kode bank ganda di Excel: ditentukan dari nomor rekening pada nama akun.
BANK_NUMBERS = {'6640888456': '112100', '5940984442': '112101', '5940985554': '112102'}
VAT_IN, VAT_OUT = '119220', '21221010'
# Akun yang dibuat otomatis bila belum ada.
NEW_ACCOUNTS = {'555490': ('Lainnya', 'expense_direct_cost')}


class JournalImportWizard(models.TransientModel):
    _name = 'journal.import.wizard'
    _description = 'Import Jurnal Umum'

    file = fields.Binary(string='File Excel', required=True, attachment=False)
    filename = fields.Char()
    company_id = fields.Many2one(
        'res.company', string='Perusahaan', required=True, default=lambda self: self.env.company)
    year = fields.Integer(string='Tahun', required=True, default=lambda self: fields.Date.today().year)
    month_from = fields.Selection(MONTH_SELECTION, string='Dari Bulan', required=True, default='1')
    month_to = fields.Selection(MONTH_SELECTION, string='Sampai Bulan', required=True, default='12')
    journal_id = fields.Many2one(
        'account.journal', string='Jurnal Tujuan',
        domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
        help='Kosongkan untuk memakai jurnal khusus "Jurnal Umum Import".')
    state = fields.Selection([('upload', 'Upload'), ('preview', 'Preview'), ('done', 'Selesai')], default='upload')
    summary = fields.Text(readonly=True)
    line_ids = fields.One2many('journal.import.line', 'wizard_id')
    ready_line_ids = fields.One2many(
        'journal.import.line', 'wizard_id', domain=[('status', '=', 'ready')])
    check_line_ids = fields.One2many(
        'journal.import.line', 'wizard_id', domain=[('status', 'in', ('duplicate', 'check'))])
    error_line_ids = fields.One2many(
        'journal.import.line', 'wizard_id', domain=[('status', '=', 'error')])
    move_ids = fields.Many2many('account.move')

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Import Jurnal Umum',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    # ------------------------------------------------------------------ baca file
    def _read_file(self):
        import openpyxl
        try:
            book = openpyxl.load_workbook(
                io.BytesIO(base64.b64decode(self.file)), read_only=True, data_only=True)
        except Exception as error:
            raise UserError('File tidak bisa dibaca. Pastikan formatnya .xlsx.\n%s' % error)
        sheets = excel_reader.month_sheets(book.sheetnames, self.year)
        wanted = {m: n for m, n in sheets.items() if int(self.month_from) <= m <= int(self.month_to)}
        if not wanted:
            raise UserError('Tidak ada sheet bulan untuk tahun %s pada rentang yang dipilih (contoh nama: "JAN %02d").'
                            % (self.year, self.year % 100))
        for month, name in sorted(wanted.items()):
            rows = [list(row[:30]) for row in book[name].iter_rows(values_only=True)]
            groups = excel_reader.read_sheet(rows, month, self.year)
            if groups is None:
                raise UserError('Sheet "%s": kolom "KODE" tidak ditemukan.' % name)
            for group in groups:
                yield name.strip(), group

    # ------------------------------------------------------------------ akun
    def _resolve_account(self, line, accounts):
        """(kode akun Odoo, catatan). Kode False bila tidak bisa dipetakan."""
        code, name = line['code'], line['account_name']
        if code == VAT_IN and 'keluaran' in name.lower() and line['credit']:
            return VAT_OUT, 'PPN Keluaran %s -> %s' % (code, VAT_OUT)
        number_code = next((target for number, target in BANK_NUMBERS.items() if number in name), False)
        if number_code and (not code or code not in accounts):
            return number_code, 'Bank "%s" -> %s' % (name, number_code)
        if code in accounts and code not in CODE_MAP:
            return code, ''
        if code in CODE_MAP:
            return CODE_MAP[code], '%s -> %s' % (code, CODE_MAP[code])
        if code in NEW_ACCOUNTS:
            return code, 'Akun %s akan dibuat' % code
        return False, ''

    # ------------------------------------------------------------------ dobel
    def _existing_index(self):
        """Jurnal yang sudah ada di Odoo pada tahun ini, untuk mendeteksi dobel."""
        moves = self.env['account.move'].with_company(self.company_id).search([
            ('company_id', '=', self.company_id.id),
            ('state', '!=', 'cancel'),
            ('date', '>=', datetime.date(self.year, 1, 1) - datetime.timedelta(days=7)),
            ('date', '<=', datetime.date(self.year, 12, 31) + datetime.timedelta(days=7)),
        ])
        imported = Counter(moves.filtered('journal_import_key').mapped('journal_import_key'))
        manual = moves.filtered(lambda m: not m.journal_import_key)
        bank = defaultdict(list)    # nilai mutasi bank -> [tanggal, nomor jurnal, terpakai]
        for line in manual.line_ids.filtered(lambda l: l.account_id.account_type == 'asset_cash'):
            bank[round(line.balance)].append([line.date, line.move_id.name or 'draft', False])
        totals = {}
        for move in manual:
            total = round(sum(move.line_ids.mapped('debit')))
            totals.setdefault((move.date, total), move.name or 'draft')
        return imported, bank, totals

    def _check_duplicate(self, date, values, bank, totals):
        """(status, catatan) dibanding jurnal yang sudah ada."""
        cash = [round(v['debit'] - v['credit']) for v in values if v['is_cash']]
        if cash:
            same, near = [], []
            for amount in cash:
                free = [entry for entry in bank.get(amount, []) if not entry[2]]
                exact = next((e for e in free if e[0] == date), None)
                if exact:
                    exact[2] = True
                    same.append(exact[1])
                    continue
                close = next((e for e in free if abs((e[0] - date).days) <= 3), None)
                if close:
                    close[2] = True
                    near.append('%s (%s)' % (close[1], close[0].strftime('%d/%m')))
            if len(same) == len(cash):
                return 'duplicate', 'Sudah ada di Odoo: %s' % ', '.join(same)
            if same or near:
                return 'check', 'Mirip jurnal di Odoo: %s' % ', '.join(same + near)
            return 'ready', ''
        total = round(sum(v['debit'] for v in values))
        if (date, total) in totals:
            return 'check', 'Tanggal dan nilai sama dengan %s' % totals[(date, total)]
        return 'ready', ''

    # ------------------------------------------------------------------ preview
    def action_preview(self):
        self.ensure_one()
        if int(self.month_from) > int(self.month_to):
            raise UserError('"Dari Bulan" tidak boleh setelah "Sampai Bulan".')
        Account = self.env['account.account'].with_company(self.company_id)
        accounts = {a.code: a for a in Account.search([('company_ids', 'in', self.company_id.id)])}
        imported, bank, totals = self._existing_index()
        suspense = self.company_id.account_journal_suspense_account_id.with_company(self.company_id).code
        seen = Counter()
        last_date = {}
        result = []
        for sheet, group in self._read_file():
            errors, warnings, notes, values = [], [], [], []
            date = group[0]['date']
            if date:
                last_date[sheet] = date
            elif sheet in last_date:
                date = last_date[sheet]
                warnings.append('Tanggal baris %s kosong, dipakai %s (transaksi sebelumnya)'
                                % (group[0]['row'], date.strftime('%d/%m/%Y')))
            else:
                errors.append('Tanggal baris %s tidak terbaca' % group[0]['row'])
            for line in group:
                code, note = self._resolve_account(line, accounts)
                if note:
                    notes.append(note)
                if not code or (code not in accounts and code not in NEW_ACCOUNTS):
                    message = 'Baris %s: akun "%s %s" tidak ditemukan' % (
                        line['row'], line['code'] or '(kosong)', line['account_name'])
                    if suspense in accounts:
                        code = suspense
                        warnings.append('%s, ditampung di %s' % (message, suspense))
                    else:
                        errors.append(message)
                debit, credit = round(line['debit'], 2), round(line['credit'], 2)
                if debit and credit:
                    errors.append('Baris %s: debet dan kredit terisi sekaligus' % line['row'])
                # Nilai negatif di Excel dibalik sisinya.
                if debit < 0:
                    debit, credit = 0.0, -debit
                elif credit < 0:
                    debit, credit = -credit, 0.0
                account = accounts.get(code)
                values.append({
                    'code': code, 'debit': debit, 'credit': credit,
                    'name': line['description'],
                    'is_cash': bool(account) and account.account_type == 'asset_cash',
                })
            difference = round(sum(v['debit'] - v['credit'] for v in values), 2)
            if difference:
                errors.append('Tidak seimbang, selisih %s' % difference)
            refs = list(dict.fromkeys(l['ref'] for l in group if l['ref']))
            description = next((l['description'] for l in group if l['description']), '')
            label = ''
            for value in values:
                label = value['name'] or label
                value['name'] = label or description

            fingerprint = json.dumps(
                [str(date), refs, description, [(v['code'], v['debit'], v['credit']) for v in values]])
            seen[fingerprint] += 1
            key = '%s-%s' % (hashlib.sha1(fingerprint.encode()).hexdigest(), seen[fingerprint])

            if key in imported:
                status, note = 'duplicate', 'Sudah pernah diimport'
            elif errors:
                status, note = 'error', '; '.join(errors)
            else:
                status, note = self._check_duplicate(date, values, bank, totals)
            selected = status == 'ready'
            if warnings and status in ('ready', 'check'):
                # Tetap diimport (sebagai draft) bila tidak mirip jurnal lain, tapi ditandai.
                selected = status == 'ready'
                status = 'check'
                note = '; '.join(filter(None, [note] + warnings))
            result.append({
                'wizard_id': self.id,
                'selected': selected,
                'status': status,
                'imported_before': key in imported,
                'sheet': sheet,
                'row': group[0]['row'],
                'date': date,
                'number': refs[0] if refs else False,
                'other_numbers': ', '.join(refs[1:]),
                'description': description,
                'amount': sum(v['debit'] for v in values),
                'note': '; '.join(filter(None, [note] + list(dict.fromkeys(notes)))),
                'key': key,
                'values': json.dumps(values),
            })
        self.line_ids.unlink()
        self.env['journal.import.line'].create(result)
        counts = Counter(r['status'] for r in result)
        self.write({
            'state': 'preview',
            'summary': '%s transaksi dibaca. Siap diimport: %s. Sudah ada (dilewati): %s. '
                       'Perlu dicek: %s (dicentang: %s). Bermasalah: %s.' % (
                           len(result), counts['ready'], counts['duplicate'], counts['check'],
                           sum(1 for r in result if r['status'] == 'check' and r['selected']), counts['error']),
        })
        return self._reopen()

    # ------------------------------------------------------------------ import
    def _get_journal(self):
        if self.journal_id:
            return self.journal_id
        Journal = self.env['account.journal'].with_company(self.company_id)
        domain = [('company_id', '=', self.company_id.id)]
        journal = Journal.search(domain + [('name', '=', 'Jurnal Umum Import')], limit=1)
        if not journal:
            code, number = 'JU', 1
            while Journal.with_context(active_test=False).search_count(domain + [('code', '=', code)]):
                number += 1
                code = 'JU%s' % number
            journal = Journal.sudo().create({
                'name': 'Jurnal Umum Import', 'code': code, 'type': 'general',
                'company_id': self.company_id.id,
            })
        return journal

    def action_import(self):
        self.ensure_one()
        lines = self.line_ids.filtered(
            lambda l: l.selected and l.status != 'error' and not l.imported_before)
        if not lines:
            raise UserError('Tidak ada transaksi yang dicentang untuk diimport.')
        keys = lines.mapped('key')
        Move = self.env['account.move'].with_company(self.company_id)
        if Move.search_count([('journal_import_key', 'in', keys), ('company_id', '=', self.company_id.id),
                              ('state', '!=', 'cancel')]):
            raise UserError('Sebagian transaksi baru saja diimport. Klik "Baca Ulang" dulu.')
        journal = self._get_journal()
        Account = self.env['account.account'].with_company(self.company_id)
        accounts = {a.code: a.id for a in Account.search([('company_ids', 'in', self.company_id.id)])}
        Usulan = self.env['usulan.usulan.dana'].sudo()
        usulan_by_name = {u.name.strip().upper(): u.id for u in Usulan.search([]) if u.name}

        taken, vals_list = set(), []
        for line in lines.sorted(lambda l: (l.date, l.id)):
            commands = []
            for value in json.loads(line['values']):
                code = value['code']
                if code not in accounts:
                    name, account_type = NEW_ACCOUNTS[code]
                    accounts[code] = Account.sudo().create({
                        'code': code, 'name': name, 'account_type': account_type,
                        'company_ids': [(4, self.company_id.id)],
                    }).id
                commands.append((0, 0, {
                    'account_id': accounts[code], 'name': value['name'],
                    'debit': value['debit'], 'credit': value['credit'],
                    'tax_ids': [(5, 0, 0)],
                }))
            vals = {
                'narration': line.note if line.status == 'check' else False,
                'move_type': 'entry',
                'journal_id': journal.id,
                'date': line.date,
                'ref': ' | '.join(filter(None, [line.description, line.other_numbers])),
                'journal_import_key': line.key,
                'line_ids': commands,
            }
            if line.number:
                name = Move._unique_document_name(line.number, journal, taken=taken)
                taken.add(name)
                vals.update({
                    'name': name,
                    'doc_numbered': True,
                    'source_usulan_id': usulan_by_name.get(line.number.upper(), False),
                })
            vals_list.append(vals)
        moves = Move.create(vals_list)
        self.write({
            'state': 'done',
            'move_ids': [(6, 0, moves.ids)],
            'summary': '%s jurnal dibuat sebagai Draft di "%s".' % (len(moves), journal.display_name),
        })
        return self.action_view_moves()

    def action_view_moves(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Hasil Import Jurnal',
            'res_model': 'account.move',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.move_ids.ids)],
            'context': {'default_move_type': 'entry'},
        }

    def action_back(self):
        self.ensure_one()
        self.line_ids.unlink()
        self.write({'state': 'upload', 'summary': False})
        return self._reopen()


class JournalImportLine(models.TransientModel):
    _name = 'journal.import.line'
    _description = 'Preview Import Jurnal'
    _order = 'id'

    wizard_id = fields.Many2one('journal.import.wizard', required=True, ondelete='cascade')
    selected = fields.Boolean(string='Import')
    status = fields.Selection([
        ('ready', 'Siap'), ('duplicate', 'Sudah Ada'), ('check', 'Perlu Dicek'), ('error', 'Bermasalah'),
    ])
    imported_before = fields.Boolean()
    sheet = fields.Char()
    row = fields.Integer(string='Baris')
    date = fields.Date(string='Tanggal')
    number = fields.Char(string='No. Bukti')
    other_numbers = fields.Char()
    description = fields.Char(string='Keterangan')
    amount = fields.Float(string='Nilai', digits=(16, 2))
    note = fields.Char(string='Catatan')
    key = fields.Char()
    values = fields.Text()
