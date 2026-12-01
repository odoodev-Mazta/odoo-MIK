from odoo import _, models
from odoo.exceptions import UserError, ValidationError

class MrpWorkorder(models.Model):
    _inherit = "mrp.workorder"

    def _check_run_from_stage(self, allow_running=False):
        """Work Order milik tahap Proses Produksi dijalankan dari tahapnya. Jeda dan
        lanjutkan (allow_running) boleh dari Work Order selama tahapnya Berjalan atau
        Menunggu QC (waktu pemeriksaan QC ikut dihitung)."""
        # stage_flow_done: Perintah Produksi ditutup otomatis oleh alur tahap (Packing selesai).
        if self.env.context.get("from_production_stage") or self.env.context.get("stage_flow_done"):
            return
        stages = self._get_open_stages()
        if not stages or (allow_running and all(s.state in ("in_progress", "waiting_qc") for s in stages)):
            return
        if allow_running:
            raise UserError(_(
                "Jeda atau lanjutkan hanya bisa saat tahapnya Berjalan atau Menunggu QC. "
                "Mulai tahapnya dulu dari tab Proses Produksi."
            ))
        raise UserError(_(
            "Work Order ini diselesaikan dari tab Proses Produksi (Ajukan QC, QC Lulus) "
            "supaya statusnya selalu sama dengan tahap. Tombol Jeda tetap bisa dipakai di sini."
        ))

    def _get_open_stages(self):
        return self.env["mrp.production.plan.stage"].sudo().search(
            [("workorder_id", "in", self.ids), ("state", "!=", "done")])

    def button_pending(self, *args, **kwargs):
        self._check_run_from_stage(allow_running=True)
        res = super().button_pending(*args, **kwargs)
        # Timer tahap bisa atas nama PIC atau user lain: Jeda menghentikan semuanya.
        self.filtered(lambda wo: wo._get_open_stages()).end_all()
        return res

    def button_start(self, *args, **kwargs):
        self._check_run_from_stage(allow_running=True)
        resumed = self.browse()
        if not self.env.context.get("from_production_stage"):
            resumed = self.filtered(lambda wo: wo._get_open_stages())
        # Enterprise: operator sudah dicatat di PIC tahap, pemeriksaan Employee dilewati.
        if resumed and hasattr(self, "start_employee"):
            kwargs["bypass"] = True
        res = super().button_start(*args, **kwargs)
        for workorder in resumed:
            workorder._get_open_stages()[:1].sudo(False)._start_workorder_timer(workorder)

        schedules = self.env[
            "mrp.production.machine.schedule"
        ].search([
            ("workorder_id", "in", self.ids)
        ])

        schedules.write({
            "state": "running"
        })

        return res

    def button_finish(self):

        self._check_run_from_stage()
        res = super().button_finish()

        for wo in self:

            plan = wo.production_id.production_plan_id

            # Plan berbasis tahap proses: status Done ditentukan oleh tahap & QC, bukan Work Order.
            if plan and not plan.stage_ids:

                workorders = plan.manufacturing_order_ids.mapped(
                    "workorder_ids"
                )

                if all(
                    w.state == "done"
                    for w in workorders
                ):
                    plan.state = "done"

        return res

    def action_cancel(self):
        res = super().action_cancel()

        schedules = self.env[
            "mrp.production.machine.schedule"
        ].search([
            ("workorder_id", "in", self.ids)
        ])

        schedules.write({
            "state": "planned"
        })

        return res