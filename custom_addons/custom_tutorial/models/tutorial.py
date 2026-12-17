import re

from markupsafe import Markup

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
    _inherit = ['mail.thread']
    _order = 'category_id, sequence, id'

    name = fields.Char(string='Judul', required=True, translate=True, tracking=True)
    category_id = fields.Many2one('tutorial.category', string='Kategori', required=True, ondelete='restrict', tracking=True)
    sequence = fields.Integer(default=10)
    summary = fields.Char(string='Ringkasan', help='Satu kalimat: panduan ini untuk apa.')
    audience = fields.Char(string='Untuk', help='Siapa yang memakai alur ini.')
    menu_path = fields.Char(string='Lokasi Menu', help='Jalur menu untuk membuka fitur ini.')
    body = fields.Html(string='Isi Panduan', sanitize_attributes=False, sanitize_style=False)
    active = fields.Boolean(default=True)

    # ------------------------------------------------------------------ riwayat
    def write(self, vals):
        """Isi lama disimpan di riwayat (chatter) setiap kali diubah, supaya bisa disalin kembali."""
        old = {}
        if 'body' in vals and not self.env.context.get('install_mode'):
            old = {guide.id: guide.body for guide in self}
        result = super().write(vals)
        for guide in self:
            if guide.id in old and old[guide.id] != guide.body:
                guide.message_post(
                    body=Markup('<p><b>Isi panduan diubah.</b> Versi sebelumnya:</p>') + Markup(old[guide.id] or ''),
                    subtype_xmlid='mail.mt_note',
                )
        return result

    # ------------------------------------------------------------------ video
    video_url = fields.Char(
        string='Link Video',
        help='Link YouTube (boleh Unlisted) atau Google Drive. Kosongkan bila video diunggah langsung.',
    )
    video_file = fields.Binary(string='File Video', attachment=True, help='Unggah langsung (mp4/webm).')
    video_filename = fields.Char(string='Nama File Video')
    video_duration = fields.Char(string='Durasi', help='Mis. "4 menit".')
    has_video = fields.Boolean(compute='_compute_has_video', store=True)
    video_embed = fields.Html(string='Video', compute='_compute_video_embed', sanitize=False)
    video_script = fields.Html(
        string='Naskah Video', sanitize_attributes=False, sanitize_style=False,
        groups='custom_tutorial.group_tutorial_manager',
        help='Naskah untuk pembuat video: apa yang tampil di layar dan narasinya.',
    )

    @api.depends('video_url', 'video_file')
    def _compute_has_video(self):
        for guide, sized in zip(self, self.with_context(bin_size=True)):
            guide.has_video = bool(guide.video_url or sized.video_file)

    @api.depends('video_url', 'video_file', 'video_filename')
    def _compute_video_embed(self):
        for guide in self:
            guide.video_embed = guide._build_video_embed()

    def _build_video_embed(self):
        self.ensure_one()
        style = 'width:100%;max-width:960px;aspect-ratio:16/9;border:0;border-radius:6px'
        if self.with_context(bin_size=True).video_file and self.id:
            return Markup('<video controls preload="metadata" style="%s" src="/web/content/tutorial.guide/%s/video_file"></video>') % (
                style, self.id)
        url = (self.video_url or '').strip()
        if not url:
            return False
        youtube = re.search(r'(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/))([\w-]{11})', url)
        if youtube:
            return Markup(
                '<iframe style="%s" src="https://www.youtube.com/embed/%s" allowfullscreen="allowfullscreen" '
                'allow="accelerometer; encrypted-media; picture-in-picture"></iframe>') % (style, youtube.group(1))
        drive = re.search(r'drive\.google\.com/file/d/([\w-]+)', url)
        if drive:
            return Markup('<iframe style="%s" src="https://drive.google.com/file/d/%s/preview" allowfullscreen="allowfullscreen"></iframe>') % (
                style, drive.group(1))
        return Markup('<a href="%s" target="_blank" rel="noopener" class="btn btn-primary">Tonton video</a>') % url
