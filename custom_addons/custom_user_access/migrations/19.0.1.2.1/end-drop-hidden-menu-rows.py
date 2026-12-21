from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    # "end-" = dijalankan setelah semua modul termuat, supaya hak asli tiap menu terbaca benar.
    api.Environment(cr, SUPERUSER_ID, {})["user.menu.access"]._drop_hidden_menu_rows()
