from odoo import api, fields, models
from odoo.exceptions import UserError

class MrpProduction(models.Model):
    _inherit = "mrp.production"

    # Status "To Close" ditampilkan sebagai "Progress": produksi masih berlangsung sampai ditutup.
    state = fields.Selection(selection_add=[("to_close", "Progress")])

    # Nomor boleh diketik sendiri; dikosongkan / "New" = tetap otomatis dari sequence.
    name = fields.Char(readonly=False)

    production_plan_id = fields.Many2one(
        "mrp.production.plan",
        string="Production Plan",
        domain="[('state', '!=', 'cancel')]",
        index=True,
    )

    plan_mou_id = fields.Many2one(
        related="production_plan_id.mou_id",
        string="No. MOU",
    )

    plan_brand_name = fields.Char(
        related="production_plan_id.brand_name",
        string="Nama Brand",
    )

    plan_origin_type = fields.Selection(
        related="production_plan_id.origin_type",
        string="Tipe Produksi",
    )

    # Pilihan Product dan Bill of Material dibatasi ke produk yang akan dibuat di plan.
    plan_product_ids = fields.Many2many(
        "product.product", compute="_compute_plan_products", compute_sudo=True,
    )
    plan_product_tmpl_ids = fields.Many2many(
        "product.template", compute="_compute_plan_products", compute_sudo=True,
    )

    @api.depends("production_plan_id.product_line_ids.bom_product_id")
    def _compute_plan_products(self):
        for mo in self:
            products = mo.production_plan_id.sudo().product_line_ids.bom_product_id
            mo.plan_product_ids = products
            mo.plan_product_tmpl_ids = products.product_tmpl_id

    def _free_plan_product_lines(self):
        self.ensure_one()
        plan = self.production_plan_id._origin.sudo()
        if not plan:
            return self.env["mrp.production.plan.product.line"]
        return plan._get_effective_product_lines().filtered(
            lambda line: not (line.manufacturing_order_ids - self._origin).filtered(lambda o: o.state != "cancel")
        )

    def _find_plan_product_line(self):
        self.ensure_one()
        product = self.product_id._origin
        return self._free_plan_product_lines().filtered(lambda line: line.bom_product_id == product)[:1]

    @api.onchange("production_plan_id")
    def _onchange_plan_products(self):
        if not self.production_plan_id or self.state != "draft":
            return
        products = self.plan_product_ids._origin
        if self.product_id._origin not in products:
            # Terisi otomatis bila tinggal satu produk yang belum punya Perintah Produksi.
            free = self._free_plan_product_lines().bom_product_id
            self.bom_id = False
            self.product_id = free if len(free) == 1 else False

    plan_duplicate_note = fields.Char(compute="_compute_plan_duplicate_note")

    @api.depends("production_plan_id", "product_id", "state")
    def _compute_plan_duplicate_note(self):
        for mo in self:
            note = False
            product = mo.product_id._origin
            if mo.production_plan_id and product and mo.state not in ("done", "cancel"):
                others = mo.production_plan_id._origin.sudo().manufacturing_order_ids - mo._origin
                others = others.filtered(lambda o: o.product_id == product and o.state != "cancel")
                if others:
                    note = (f"{product.display_name} di plan ini sudah punya Perintah Produksi: "
                            f"{', '.join(others.mapped('name'))}. Pastikan tidak diproduksi dua kali.")
            mo.plan_duplicate_note = note

    @api.onchange("production_plan_id", "product_id")
    def _onchange_plan_product_taken(self):
        if self.state == "draft" and self.plan_duplicate_note:
            return {"warning": {"title": "Kemungkinan produksi dobel", "message": self.plan_duplicate_note}}

    @api.depends("bom_id", "production_plan_id")
    def _compute_product_qty(self):
        """Quantity mengikuti baris produk di plan (bukan quantity BoM). Tetap bisa diubah manual."""
        super()._compute_product_qty()
        for mo in self:
            if mo.state != "draft" or not mo.production_plan_id or not mo.product_id:
                continue
            if mo._origin.bom_id == mo.bom_id and mo._origin.production_plan_id == mo.production_plan_id:
                continue
            line = mo._find_plan_product_line()
            if line:
                mo.product_qty = line.production_qty

    # ------------------------------------------------------------- sambungan ke plan
    def _link_plan_product_line(self):
        """Sambungkan Perintah Produksi ke baris produk di plan, supaya Proses Produksi tampil
        dan plan tahu produk itu sudah dibuatkan."""
        for mo in self:
            plan = mo.production_plan_id.sudo()
            current = mo.production_plan_product_line_id.sudo()
            if current and mo.state == "draft" and (
                current.plan_id != plan or current.bom_product_id != mo.product_id
            ):
                mo.production_plan_product_line_id = False
            if not plan or mo.production_plan_product_line_id or mo.state in ("done", "cancel"):
                continue
            line = mo._find_plan_product_line()
            if not line:
                # Produk sudah punya Perintah Produksi: boleh disimpan, hanya diperingatkan di form.
                continue
            # Perintah Produksi lama yang batal dilepas supaya tahap pindah ke yang baru.
            line.manufacturing_order_ids.production_plan_product_line_id = False
            line.stage_ids.filtered(
                lambda s: s.state != "done" and s.workorder_id.production_id != mo
            ).workorder_id = False
            mo.production_plan_product_line_id = line
            if mo.state != "draft":
                mo._start_plan_stages()

    def _start_plan_stages(self):
        """Sesudah Confirm: tiap tahap jadi Work Order dan plan yang sudah Approve menjadi Running."""
        for mo in self:
            line = mo.production_plan_product_line_id.sudo()
            if not line:
                continue
            line.stage_ids._ensure_workorder()
            if line.plan_id.state == "approved":
                line.plan_id.state = "running"

    def action_confirm(self):
        result = super().action_confirm()
        self._start_plan_stages()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders._link_plan_product_line()
        return orders

    def write(self, vals):
        relink = "production_plan_id" in vals or "product_id" in vals
        result = super().write(vals)
        if relink:
            self._link_plan_product_line()
        return result

    @api.model
    def _link_manual_plan_orders(self):
        """Tiap Upgrade: Perintah Produksi manual yang sudah memilih plan ikut disambungkan."""
        self.search([
            ("production_plan_id", "!=", False),
            ("production_plan_product_line_id", "=", False),
            ("state", "not in", ("done", "cancel")),
        ])._link_plan_product_line()

    production_plan_line_id = fields.Many2one(
        "mrp.production.plan.line",
        string="Production Plan Line",
    )

    production_plan_product_line_id = fields.Many2one(
        "mrp.production.plan.product.line",
        string="Production Plan Product",
        ondelete="set null",
    )

    def button_mark_done(self):
        """Perintah Produksi dari plan bertahap hanya boleh selesai lewat tahap Packing (setelah QC lulus)."""
        if not self.env.context.get("stage_flow_done"):
            for order in self:
                stages = order.production_plan_product_line_id.stage_ids
                pending = stages.filtered(lambda s: s.state != "done")
                if pending:
                    raise UserError(
                        f"{order.name} belum bisa diselesaikan: proses produksi belum selesai. "
                        f"Tahap yang belum selesai: {', '.join(pending.sorted('sequence').mapped('stage_id.name'))}. "
                        "Jalankan tahap dari tab Proses Produksi. Perintah Produksi selesai otomatis "
                        "setelah tahap terakhir lulus QC."
                    )
        return super().button_mark_done()

    def action_open_production_plan(self):
        self.ensure_one()

        return {
            "type": "ir.actions.act_window",
            "name": "Production Plan",
            "res_model": "mrp.production.plan",
            "view_mode": "form",
            "res_id": self.production_plan_id.id,
            "target": "current",
        }

    stage_ids = fields.One2many(
        "mrp.production.plan.stage",
        "production_id",
        string="Proses Produksi",
    )

    plan_sibling_mo_ids = fields.Many2many(
        "mrp.production",
        compute="_compute_plan_sibling_mo_ids",
        string="Produk Lain di Plan",
    )

    @api.depends("production_plan_id.manufacturing_order_ids")
    def _compute_plan_sibling_mo_ids(self):
        for mo in self:
            mo.plan_sibling_mo_ids = mo.production_plan_id.manufacturing_order_ids - mo
