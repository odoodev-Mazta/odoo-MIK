from odoo import api, fields, models


class TutorialCategory(models.Model):
    _name = 'tutorial.category'
    _description = 'Kategori Panduan'
    _order = 'sequence, id'

    name = fields.Char(string='Kategori', required=True, translate=True)
    sequence = fields.Integer(default=10)
    description = fields.Char(string='Keterangan')
    icon = fields.Char(string='Ikon', default='fa-book', help='Nama ikon Font Awesome, mis. fa-book.')
    guide_ids = fields.One2many('tutorial.guide', 'category_id', string='Panduan')
    guide_count = fields.Integer(compute='_compute_guide_count')

    @api.depends('guide_ids')
    def _compute_guide_count(self):
        for category in self:
            category.guide_count = len(category.guide_ids)


class TutorialGuide(models.Model):
    _name = 'tutorial.guide'
    _description = 'Panduan Pengguna'
    _order = 'category_id, sequence, id'

    name = fields.Char(string='Judul', required=True, translate=True)
    category_id = fields.Many2one('tutorial.category', string='Kategori', required=True, ondelete='restrict')
    sequence = fields.Integer(default=10)
    summary = fields.Char(string='Ringkasan', help='Satu kalimat: panduan ini untuk apa.')
    audience = fields.Char(string='Untuk', help='Siapa yang memakai alur ini.')
    menu_path = fields.Char(string='Lokasi Menu', help='Jalur menu untuk membuka fitur ini.')
    body = fields.Html(string='Isi Panduan', sanitize_attributes=False, sanitize_style=False)
    active = fields.Boolean(default=True)
