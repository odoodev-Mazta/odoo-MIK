from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    source_usulan_id = fields.Many2one(
        'usulan.usulan.dana', string='Usulan Dana Sumber', readonly=True, copy=False)


class UsulanPaymentChoiceWizard(models.TransientModel):
    _inherit = 'usulan.payment.choice.wizard'

    def action_confirm(self):
        """Payment diposting sebelum ditautkan ke jadwal termin, jadi Usulan Dananya
        diteruskan sejak payment dibuat agar nomor jurnalnya bisa mengikuti."""
        self.ensure_one()
        if self.payment_choice in ('bank_payment', 'credit_card'):
            schedule = self.schedule_id
            usulan = schedule.line_id.usulan_id or schedule.plan_payment_id.usulan_dana_id
            self = self.with_context(default_source_usulan_id=usulan.id)
        return super(UsulanPaymentChoiceWizard, self).action_confirm()
