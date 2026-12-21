{
    'name': 'Import Jurnal Umum',
    'version': '19.0.1.5.0',
    'category': 'Accounting',
    'summary': 'Import Jurnal Umum dan Cash In dari Excel, penomoran jurnal dan invoice',
    'author': 'Mazta',
    'depends': ['account', 'custom_usulandana', 'custom_mou'],
    'data': [
        'security/ir.model.access.csv',
        'wizard/journal_import_views.xml',
        'wizard/cash_in_settle_views.xml',
        'wizard/cash_in_import_views.xml',
        'views/account_move_views.xml',
        'report/invoice_bank_info.xml',
    ],
    'external_dependencies': {'python': ['openpyxl']},
    'installable': True,
    'license': 'LGPL-3',
}
