from markupsafe import Markup

from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError

# Semua kolom teks yang menyimpan salinan nama brand. Model yang modulnya tidak terpasang dilewati.
BRAND_COPIES = [
    ('draft.maklon', 'brand', 'MOU'),
    ('master.data.brand.line', 'brand', 'Master Brand'),
    ('design.usulan', 'brand', 'Usulan Design'),
    ('design.approval', 'brand', 'Design Approval'),
    ('sale.order', 'brand_name', 'Sales Order'),
    ('halal.registrasi', 'brand_name', 'Registrasi Halal'),
    ('halal.registrasi.line', 'merek', 'Lini Produk Halal'),
    ('mrp.bom', 'brand', 'Bill of Materials'),
    ('mrp.production.plan', 'brand_name', 'Production Plan'),
    ('mrp.production.plan', 'history_brand', 'Production Plan (Riwayat)'),
    ('mrp.production.report', 'brand', 'Laporan Produksi'),
    ('mrp.production.report.line', 'brand', 'Baris Laporan Produksi'),
]


def _clean(name):
    return ' '.join((name or '').split())


class BrandRenameWizard(models.TransientModel):
    _name = 'registrasi.brand.rename'
    _description = 'Ubah Nama Brand'

    line_ids = fields.One2many('registrasi.brand.rename.line', 'wizard_id', string='Brand')

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'registrasi.brand':
            values['line_ids'] = [
                Command.create({'brand_id': brand_id}) for brand_id in self.env.context.get('active_ids', [])
            ]
        return values

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_('Hanya Administrator yang boleh mengubah nama brand.'))

        renames = {}  # nama lama (huruf kecil) -> nama baru
        for line in self.line_ids:
            old, new = _clean(line.brand_id.brand_name), _clean(line.new_name)
            if not new or new == old:
                continue
            if renames.setdefault(old.lower(), new) != new:
                raise UserError(_('Brand "%s" diisi dengan dua nama baru yang berbeda.', old))
        if not renames:
            raise UserError(_('Isi Nama Baru minimal untuk satu brand.'))

        env = self.sudo().env

        def matching(model, field):
            records = env[model].with_context(active_test=False).search([(field, '!=', False)])
            return records.filtered(lambda record: _clean(record[field]).lower() in renames)

        # Semua baris dikumpulkan SEBELUM ada yang diubah: sebagian kolom ikut terhitung ulang
        # otomatis, dan nama baru bisa sama dengan nama lama brand lain.
        targets = [('registrasi.brand', 'brand_name', 'Registrasi Brand')] + BRAND_COPIES
        plan = [
            (label, field, [(record, renames[_clean(record[field]).lower()]) for record in matching(model, field)])
            for model, field, label in targets
            if model in env and field in env[model]._fields
        ]
        renamed = env['registrasi.brand'].browse(
            record.id for label, field, rows in plan if label == 'Registrasi Brand' for record, new in rows)

        for label, field, rows in plan:
            for record, new in rows:
                old = record[field]
                if old == new:
                    continue
                record[field] = new
                if label == 'Registrasi Brand':
                    record.message_post(
                        body=Markup('Nama brand diubah oleh %s: %s &rarr; <b>%s</b>') % (self.env.user.name, old, new),
                        subtype_xmlid='mail.mt_note')

        # Nama Data Produk NIE disusun dari nama brand, jadi disusun ulang.
        for line in env['registrasi.produk'].search([('brand_registration_id', 'in', renamed.ids)]).product_line_ids:
            if line.nie_product_id:
                line._sync_nie_product()

        env.flush_all()
        summary = ', '.join('%s: %s' % (label, len(rows)) for label, field, rows in plan if rows)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Nama brand sudah diubah'),
                'message': summary,
                'type': 'success',
                'sticky': True,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class BrandRenameWizardLine(models.TransientModel):
    _name = 'registrasi.brand.rename.line'
    _description = 'Baris Ubah Nama Brand'

    wizard_id = fields.Many2one('registrasi.brand.rename', required=True, ondelete='cascade')
    brand_id = fields.Many2one('registrasi.brand', string='Registrasi Brand', required=True, ondelete='cascade')
    client_id = fields.Many2one(related='brand_id.client_id', string='Client')
    old_name = fields.Char(related='brand_id.brand_name', string='Nama Sekarang')
    new_name = fields.Char(string='Nama Baru')
