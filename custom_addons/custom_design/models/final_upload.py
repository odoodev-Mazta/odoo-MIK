import base64

from markupsafe import Markup

from odoo import _, fields, models
from odoo.exceptions import UserError


class DesignFinalUpload(models.TransientModel):
    """Popup upload / ganti File Design Final satu produk."""
    _name = 'design.final.upload'
    _description = 'Upload File Design Final'

    line_id = fields.Many2one('design.usulan.line', string='Produk', required=True, readonly=True,
                              ondelete='cascade')
    current_fname = fields.Char(related='line_id.attachment_final_fname', string='File Sekarang')
    file = fields.Binary(string='File Baru', required=True, attachment=False)
    filename = fields.Char(string='Nama File')
    note = fields.Char(string='Alasan / Catatan')

    def action_save(self):
        self.ensure_one()
        line = self.line_id
        approval = line.usulan_id.approval_id
        if approval.state not in ('upload_form', 'done'):
            raise UserError(_('File final hanya bisa diupload saat approval design yang aktif berada di tahap '
                              'Upload Form Design atau Done.'))
        old = line.with_context(bin_size=False).attachment_final
        old_name = line.attachment_final_fname or _('file-lama')
        line.write({'attachment_final': self.file, 'attachment_final_fname': self.filename})
        body = Markup('File Design Final <b>%s</b> %s: %s') % (
            line.nama_produk, _('diganti') if old else _('diupload'), self.filename or '-')
        if self.note:
            body += Markup('<br/>%s %s') % (_('Catatan:'), self.note)
        # file lama disimpan di chatter supaya tidak hilang
        approval.message_post(body=body, attachments=[(old_name, base64.b64decode(old))] if old else [])
        return {'type': 'ir.actions.act_window_close'}
