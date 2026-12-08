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

    # Form Design Final per produk, diupload di Approval Design (tahap Upload Form)
    attachment_final = fields.Binary(string='File Design Final', attachment=True, copy=False)
    attachment_final_fname = fields.Char(string='Nama File Final', copy=False)
    has_final_file = fields.Boolean(string='Ada File Final', compute='_compute_has_final_file', store=True)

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

    @api.depends('attachment_final', 'usulan_id.approval_id.attachment_form')
    def _compute_has_final_file(self):
        for line in self:
            # design lama: satu Form Design Final untuk semua produk
            line.has_final_file = bool(line.attachment_final or line.usulan_id.approval_id.attachment_form)

    @api.model
    def _migrate_legacy_final(self):
        """Salin Form Design Final lama (satu file per approval) ke tiap produk.

        Hanya mengisi produk yang belum punya file, jadi aman dijalankan berulang.
        """
        approvals = self.env['design.approval'].search([
            ('state', 'in', ('upload_form', 'done')),
            ('attachment_form', '!=', False),
        ])
        for approval in approvals.with_context(bin_size=False):
            # approval lama yang sudah diganti pengajuan ulang tidak ikut disalin
            if approval.usulan_id.approval_id.id != approval.id:
                continue
            lines = approval.usulan_id.product_line_ids.filtered(lambda l: not l.attachment_final)
            lines.write({
                'attachment_final': approval.attachment_form,
                'attachment_final_fname': approval.attachment_form_fname or 'Design Final',
            })

    def action_upload_final(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Upload File Design Final',
            'res_model': 'design.final.upload',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_line_id': self.id},
        }

    def action_preview_final(self):
        """Lihat File Design Final produk ini; design lama memakai Form Final milik approval."""
        self.ensure_one()
        approval = self.usulan_id.approval_id
        if not self.attachment_final and approval.attachment_form:
            return approval.action_preview_form()
        return self.env['design.file.preview'].open_for(self, 'attachment_final', self.attachment_final_fname)

    def action_preview_attachment(self):
        """Lihat attachment produk di popup dulu; unduh lewat tombol Download."""
        self.ensure_one()
        return self.env['design.file.preview'].open_for(self, 'attachment', self.attachment_fname)
