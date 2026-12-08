from odoo import models,fields,api

class UsulanDanaTax(models.Model):
    _name = 'usulan.dana.tax'
    _description = 'Pajak Usulan Dana'
    _rec_name = 'usulan_dana_id'

    name = fields.Char()
    usulan_dana_id = fields.Many2one('usulan.usulan.dana')

    line_ids = fields.One2many(
        'usulan.dana.tax.line',
        'tax_id'
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('done', 'Done')
    ])

    def action_validate(self):
        for record in self:
            for line in record.line_ids:
                if not line.usulan_line_id:
                    continue

                usulan_line = line.usulan_line_id

                # Harga satuan tidak ditimpa: PPN tetap dari DPP asli, PPh dihitung terpisah
                usulan_line.write({
                    'pph_id': line.pph_id.id,
                    'tax_amount': line.tax_amount,
                    'final_amount': line.final_amount,
                    'pph_terpisah': True,
                    'uom_id': line.uom_id.id,
                })

                # Termin per item = DPP + PPN -/+ PPh (IDR)
                for schedule in usulan_line.payment_schedule_ids:
                    schedule.amount = (
                            usulan_line.grand_total * (schedule.amount_percentage / 100.0)
                    )

            record.state = 'done'
            usulan = record.usulan_dana_id
            usulan.write({'state': 'plan_payment'})

            # Update schedule header jika mode per_usulan
            # Recalculate amount header berdasarkan amount_total terbaru
            if usulan.payment_mode == 'per_usulan':
                new_total = usulan.amount_total
                for header_schedule in usulan.header_schedule_ids:
                    header_schedule.amount = (
                            new_total * (header_schedule.amount_percentage / 100.0)
                    )

class UsulanDanaTaxLine(models.Model):
    _name = 'usulan.dana.tax.line'
    _description = 'Baris Pajak Usulan Dana'

    product_id = fields.Many2one(
        'product.product',
        string='Product'
    )

    uom_id = fields.Many2one(
        'uom.uom',
        string='UoM'
    )

    quantity = fields.Float(
        string='Qty'
    )

    price_unit = fields.Float(
        string='Unit Price'
    )

    currency_id = fields.Many2one(
        'res.currency',
        default=lambda self: self.env.company.currency_id
    )

    tax_id = fields.Many2one('usulan.dana.tax')

    usulan_line_id = fields.Many2one(
        'usulan.usulan.dana.line'
    )

    description = fields.Char()

    original_amount = fields.Float(string='DPP')

    pph_id = fields.Many2one(
        'pph.setup'
    )

    tax_amount = fields.Float(string='Nilai PPh', compute='_compute_final', store=True, readonly=False)

    ppn_amount = fields.Monetary(related='usulan_line_id.ppn_amount', string='PPN 11%',
                                 currency_field='currency_id')
    total_amount = fields.Float(string='Total Dibayar', compute='_compute_total_amount')

    @api.depends('original_amount', 'ppn_amount', 'tax_amount', 'pph_id', 'pph_id.tax_effect')
    def _compute_total_amount(self):
        for line in self:
            pph = line.tax_amount if line.pph_id else 0.0
            if line.pph_id.tax_effect != 'add':
                pph = -pph
            line.total_amount = line.original_amount + line.ppn_amount + pph

    final_amount = fields.Float(
        compute='_compute_final',
        store=True
    )

    @api.depends('original_amount', 'pph_id', 'pph_id.kategori',
                 'pph_id.percent_value', 'pph_id.fixed_value')
    def _compute_final(self):
        for line in self:
            tax = 0.0
            final = line.original_amount

            if line.pph_id:

                if line.pph_id.kategori == '%':
                    tax = line.original_amount * line.pph_id.percent_value / 100.0
                elif line.pph_id.kategori == 'value':
                    tax = line.pph_id.fixed_value

                if line.pph_id.tax_effect == 'deduct':
                    final = line.original_amount - tax
                else:
                    final = line.original_amount + tax
            line.tax_amount = tax
            line.final_amount = final