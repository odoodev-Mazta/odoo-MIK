{
    'name': 'Panduan Pengguna',
    'version': '19.0.1.0.0',
    'category': 'Productivity',
    'summary': 'Panduan langkah demi langkah memakai Odoo Mazta, dibaca langsung di dalam Odoo',
    'description': """
        Aplikasi "Panduan": kumpulan artikel cara pakai tiap alur kerja (MOU, Design, Registrasi BPOM,
        Pembelian, Usulan Dana, Produksi & QC, Akuntansi, Inventory), dikelompokkan per topik dan bisa dicari.
        Pengelola dapat menambah atau mengubah panduan tanpa coding.
    """,
    'author': 'Staff Dev',
    'license': 'LGPL-3',
    'depends': ['base', 'web', 'mail'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/tutorial_views.xml',
        'data/tutorial_category_data.xml',
        'data/tutorial_start_data.xml',
        'data/tutorial_sales_data.xml',
        'data/tutorial_registration_data.xml',
        'data/tutorial_purchase_data.xml',
        'data/tutorial_finance_data.xml',
        'data/tutorial_production_data.xml',
        'data/tutorial_accounting_data.xml',
        'data/tutorial_inventory_data.xml',
        'data/tutorial_general_data.xml',
        'data/tutorial_video_guide_data.xml',
        'data/tutorial_video_script_data.xml',
    ],
    'installable': True,
    'application': True,
}
