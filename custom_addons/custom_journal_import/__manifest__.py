{
    'name': 'Import Jurnal Umum',
    'version': '19.0.1.0.1',
    'category': 'Accounting',
    'summary': 'Import Jurnal Umum dari Excel dan penomoran jurnal mengikuti nomor dokumen',
    'author': 'Mazta',
    'depends': ['account', 'custom_usulandana'],
    'data': [
        'security/ir.model.access.csv',
        'wizard/journal_import_views.xml',
        'views/account_move_views.xml',
    ],
    'external_dependencies': {'python': ['openpyxl']},
    'installable': True,
    'license': 'LGPL-3',
}
