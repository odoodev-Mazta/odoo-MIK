from collections import defaultdict

from odoo import api, models
from odoo.exceptions import AccessError

# Modul dasar yang dipakai semua orang: ditampilkan hanya akan membuat peta penuh garis tanpa arti.
NOISE_MODULES = frozenset({"base", "web", "mail", "bus", "base_setup", "web_tour", "html_editor", "web_editor"})
MAX_SAMPLES = 60


class ModuleConnectionMap(models.AbstractModel):
    _name = "module.connection.map"
    _description = "Peta Koneksi Antar Modul"

    @api.model
    def get_map(self):
        """Hubungan antar modul terpasang, dibaca langsung dari Odoo (bukan daftar tulisan tangan).

        Garis ada dua jenis:
        - depends: modul A menyatakan butuh modul B di manifest-nya.
        - data: modul A menambah field di model milik modul B (extend), atau field A menunjuk ke model
          milik modul B (link).
        """
        if not self.env.user.has_group("base.group_system"):
            raise AccessError("Hanya Administrator yang boleh membuka Peta Koneksi.")
        modules = self.env["ir.module.module"].sudo().search([("state", "=", "installed")])
        by_name = {m.name: m for m in modules}
        custom = {
            m.name for m in modules
            if m.author and "Odoo S.A." not in m.author and m.name not in NOISE_MODULES
        }

        pairs = defaultdict(lambda: {"depends": False, "link": 0, "extend": 0, "samples": []})

        for name in custom:
            for dep in by_name[name].dependencies_id:
                if dep.name in by_name and dep.name not in NOISE_MODULES and dep.name != name:
                    pairs[(name, dep.name)]["depends"] = True

        registry = self.env.registry
        for model_name in list(registry):
            model_cls = registry[model_name]
            owner = getattr(model_cls, "_original_module", None)
            for field_name, field in model_cls._fields.items():
                source = field._module
                if source not in custom:
                    continue
                if owner and owner != source and owner not in NOISE_MODULES and owner in by_name:
                    entry = pairs[(source, owner)]
                    entry["extend"] += 1
                    if len(entry["samples"]) < MAX_SAMPLES:
                        entry["samples"].append(
                            {"type": "extend", "text": f"{model_name} ← field {field_name}"})
                comodel = getattr(field, "comodel_name", None)
                if not comodel or comodel not in registry:
                    continue
                target = getattr(registry[comodel], "_original_module", None)
                if target and target != source and target not in NOISE_MODULES and target in by_name:
                    entry = pairs[(source, target)]
                    entry["link"] += 1
                    if len(entry["samples"]) < MAX_SAMPLES:
                        entry["samples"].append(
                            {"type": "link", "text": f"{model_name}.{field_name} → {comodel}"})

        used = set(custom)
        edges = []
        for (source, target), entry in pairs.items():
            if source in by_name and target in by_name:
                used.update((source, target))
                edges.append({"source": source, "target": target, **entry})

        nodes = []
        for name in sorted(used):
            module = by_name[name]
            nodes.append({
                "id": name,
                "label": module.shortdesc or name,
                "custom": name in custom,
                "category": module.category_id.name or "",
                "summary": module.summary or "",
            })
        return {"nodes": nodes, "edges": edges}
