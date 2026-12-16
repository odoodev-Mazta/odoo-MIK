from odoo import Command, api, fields, models
from odoo.exceptions import ValidationError


class ProductionPlanDeliveryWizard(models.TransientModel):
    _name = "mrp.production.plan.delivery.wizard"
    _description = "Buat Delivery Produk Jadi (qty sebagian)"

    plan_id = fields.Many2one("mrp.production.plan", string="Plan", required=True, readonly=True)
    line_ids = fields.One2many("mrp.production.plan.delivery.wizard.line", "wizard_id", string="Produk")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        plan = self.env["mrp.production.plan"].browse(res.get("plan_id") or self.env.context.get("default_plan_id"))
        if plan:
            res["line_ids"] = [
                Command.create({
                    "product_id": line["product_id"],
                    "qty_produced": line["qty_produced"],
                    "qty_delivered": line["qty_delivered"],
                    "qty_remaining": line["qty_remaining"],
                    "qty_to_deliver": line["qty_remaining"],
                })
                for line in plan._finished_delivery_status()
                if line["qty_remaining"] > 0
            ]
        return res

    def action_confirm(self):
        self.ensure_one()
        lines = []
        for line in self.line_ids:
            if line.qty_to_deliver < 0:
                raise ValidationError(f"Qty kirim {line.product_id.display_name} tidak boleh negatif.")
            if line.qty_to_deliver > line.qty_remaining:
                raise ValidationError(
                    f"Qty kirim {line.product_id.display_name} ({line.qty_to_deliver:g}) melebihi sisa hasil produksi "
                    f"yang belum dikirim ({line.qty_remaining:g})."
                )
            if line.qty_to_deliver > 0:
                lines.append((line.product_id, line.qty_to_deliver))
        if not lines:
            raise ValidationError("Isi Qty Kirim minimal satu produk.")
        return self.plan_id._create_finished_delivery(lines)


class ProductionPlanDeliveryWizardLine(models.TransientModel):
    _name = "mrp.production.plan.delivery.wizard.line"
    _description = "Baris Delivery Produk Jadi"

    wizard_id = fields.Many2one("mrp.production.plan.delivery.wizard", required=True, ondelete="cascade")
    product_id = fields.Many2one("product.product", string="Produk", required=True, readonly=True)
    qty_produced = fields.Float(string="Hasil Produksi", readonly=True)
    qty_delivered = fields.Float(string="Sudah Dikirim", readonly=True)
    qty_remaining = fields.Float(string="Sisa", readonly=True)
    qty_to_deliver = fields.Float(string="Qty Kirim Sekarang")
