from odoo import models, fields, api
from odoo.exceptions import UserError


KEMASAN_TYPE = [
    ('botol', 'Botol'),
    ('tube',    'Tube'),
    ('jar',     'Jar'),
    ('sachet',  'Sachet'),
    ('pump', 'Tube Pump'),
]


class DesignUsulanLine(models.Model):
    _name = 'design.usulan.line'
    _description = 'Baris Produk Usulan Design'
    _order = 'sequence, id'

    usulan_id = fields.Many2one(
        'design.usulan',
        string='Usulan Design',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)

    nama_produk = fields.Char(string='Nama Produk', required=True)
    kemasan = fields.Selection(KEMASAN_TYPE, string='Jenis Kemasan')
    keterangan = fields.Char(string='Keterangan')

    attachment = fields.Binary(string='Attachment', attachment=True)
    attachment_fname = fields.Char(string='Nama File')

    partner_id = fields.Many2one(related='usulan_id.partner_id', string='Pelanggan')
    mou_id = fields.Many2one(related='usulan_id.mou_id', string='No. MOU')
    brand = fields.Char(related='usulan_id.approval_id.brand', string='Brand')

    _rec_names_search = ['nama_produk', 'usulan_id.name']

    @api.depends('nama_produk', 'kemasan', 'keterangan', 'usulan_id.name')
    def _compute_display_name(self):
        """Produk - kemasan - keterangan (No. Design), supaya mudah dipilih di PR / PO."""
        labels = dict(KEMASAN_TYPE)
        for line in self:
            text = ' - '.join(p for p in (line.nama_produk, labels.get(line.kemasan), line.keterangan) if p)
            line.display_name = '%s (%s)' % (text, line.usulan_id.name) if line.usulan_id.name else text

    def action_preview_attachment(self):
        """Lihat attachment produk di popup dulu; unduh lewat tombol Download."""
        self.ensure_one()
        return self.env['design.file.preview'].open_for(self, 'attachment', self.attachment_fname)
