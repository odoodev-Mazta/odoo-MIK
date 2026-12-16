/** @odoo-module **/
import { Component, useState, onWillStart } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const W = 1400;
const H = 900;

/** Tata letak sederhana (gaya pegas): modul yang terhubung berdekatan, yang tidak terhubung saling menjauh. */
function computeLayout(nodes, edges) {
    const pos = {};
    const n = nodes.length;
    nodes.forEach((node, i) => {
        const angle = (2 * Math.PI * i) / Math.max(n, 1);
        pos[node.id] = { x: W / 2 + 300 * Math.cos(angle), y: H / 2 + 300 * Math.sin(angle), dx: 0, dy: 0 };
    });
    const ids = nodes.map((node) => node.id);
    for (let step = 0; step < 300; step++) {
        const cooling = 1 - step / 300;
        for (const id of ids) {
            pos[id].dx = 0;
            pos[id].dy = 0;
        }
        for (let i = 0; i < n; i++) {
            for (let j = i + 1; j < n; j++) {
                const a = pos[ids[i]];
                const b = pos[ids[j]];
                let vx = a.x - b.x;
                let vy = a.y - b.y;
                let dist = Math.sqrt(vx * vx + vy * vy) || 0.01;
                const force = 26000 / (dist * dist);
                vx = (vx / dist) * force;
                vy = (vy / dist) * force;
                a.dx += vx;
                a.dy += vy;
                b.dx -= vx;
                b.dy -= vy;
            }
        }
        for (const edge of edges) {
            const a = pos[edge.source];
            const b = pos[edge.target];
            if (!a || !b) {
                continue;
            }
            const vx = b.x - a.x;
            const vy = b.y - a.y;
            const dist = Math.sqrt(vx * vx + vy * vy) || 0.01;
            const force = (dist - 170) * 0.02;
            a.dx += (vx / dist) * force;
            a.dy += (vy / dist) * force;
            b.dx -= (vx / dist) * force;
            b.dy -= (vy / dist) * force;
        }
        for (const id of ids) {
            const p = pos[id];
            p.dx += (W / 2 - p.x) * 0.004;
            p.dy += (H / 2 - p.y) * 0.004;
            const move = Math.min(Math.sqrt(p.dx * p.dx + p.dy * p.dy), 40 * cooling + 1);
            const len = Math.sqrt(p.dx * p.dx + p.dy * p.dy) || 1;
            p.x = Math.min(W - 80, Math.max(80, p.x + (p.dx / len) * move));
            p.y = Math.min(H - 60, Math.max(50, p.y + (p.dy / len) * move));
        }
    }
    return pos;
}

export class ConnectionMap extends Component {
    static template = "custom_user_access.ConnectionMap";

    setup() {
        this.orm = useService("orm");
        this.W = W;
        this.H = H;
        this.state = useState({
            loading: true,
            nodes: [],
            edges: [],
            positions: {},
            showCore: false,
            search: "",
            selected: null,
            zoom: 1,
        });
        this.raw = { nodes: [], edges: [] };
        onWillStart(async () => {
            this.raw = await this.orm.call("module.connection.map", "get_map", []);
            this.applyFilter();
            this.state.loading = false;
        });
    }

    applyFilter() {
        const nodes = this.raw.nodes.filter((node) => node.custom || this.state.showCore);
        const keep = new Set(nodes.map((node) => node.id));
        const edges = this.raw.edges.filter((edge) => keep.has(edge.source) && keep.has(edge.target));
        // Modul bawaan tanpa garis ke modul custom yang tampil tidak perlu ditampilkan.
        const linked = new Set();
        edges.forEach((edge) => {
            linked.add(edge.source);
            linked.add(edge.target);
        });
        this.state.nodes = nodes.filter((node) => node.custom || linked.has(node.id));
        this.state.edges = edges;
        this.state.positions = computeLayout(this.state.nodes, edges);
        if (this.state.selected && !keep.has(this.state.selected)) {
            this.state.selected = null;
        }
    }

    toggleCore(ev) {
        this.state.showCore = ev.target.checked;
        this.applyFilter();
    }

    onSearch(ev) {
        this.state.search = ev.target.value.trim().toLowerCase();
    }

    zoomIn() {
        this.state.zoom = Math.min(2.5, this.state.zoom + 0.2);
    }

    zoomOut() {
        this.state.zoom = Math.max(0.5, this.state.zoom - 0.2);
    }

    select(id) {
        this.state.selected = this.state.selected === id ? null : id;
    }

    clearSelection() {
        this.state.selected = null;
    }

    // ── tampilan ────────────────────────────────────────────────────────

    pos(id) {
        return this.state.positions[id] || { x: 0, y: 0 };
    }

    degree(id) {
        return this.state.edges.filter((edge) => edge.source === id || edge.target === id).length;
    }

    radius(node) {
        return 11 + Math.min(this.degree(node.id), 10) * 1.4;
    }

    isMatch(node) {
        const q = this.state.search;
        return !q || node.label.toLowerCase().includes(q) || node.id.toLowerCase().includes(q);
    }

    isEdgeActive(edge) {
        const sel = this.state.selected;
        return !sel || edge.source === sel || edge.target === sel;
    }

    isNodeActive(node) {
        const sel = this.state.selected;
        if (!sel) {
            return this.isMatch(node);
        }
        return (
            node.id === sel ||
            this.state.edges.some(
                (edge) =>
                    (edge.source === sel && edge.target === node.id) ||
                    (edge.target === sel && edge.source === node.id)
            )
        );
    }

    edgeWidth(edge) {
        return 1 + Math.min(Math.log2(1 + edge.link + edge.extend), 4);
    }

    edgeColor(edge) {
        if (edge.link + edge.extend > 0) {
            return "#4a7bd0";
        }
        return "#9aa3b2";
    }

    get nodeById() {
        const map = {};
        this.state.nodes.forEach((node) => (map[node.id] = node));
        return map;
    }

    /** Detail modul terpilih: ke mana ia menyambung dan siapa yang memakainya. */
    get detail() {
        const sel = this.state.selected;
        if (!sel) {
            return null;
        }
        const byId = this.nodeById;
        const node = byId[sel];
        if (!node) {
            return null;
        }
        const out = [];
        const incoming = [];
        for (const edge of this.state.edges) {
            if (edge.source === sel) {
                out.push({ other: byId[edge.target], edge });
            } else if (edge.target === sel) {
                incoming.push({ other: byId[edge.source], edge });
            }
        }
        const byLabel = (a, b) => a.other.label.localeCompare(b.other.label);
        return { node, out: out.sort(byLabel), incoming: incoming.sort(byLabel) };
    }

    get isolated() {
        return this.state.nodes.filter((node) => node.custom && this.degree(node.id) === 0);
    }

    describe(edge) {
        const parts = [];
        if (edge.depends) {
            parts.push("butuh modul ini");
        }
        if (edge.extend) {
            parts.push(`menambah ${edge.extend} field ke modelnya`);
        }
        if (edge.link) {
            parts.push(`${edge.link} field menunjuk ke modelnya`);
        }
        return parts.join(", ");
    }
}

registry.category("actions").add("custom_user_access.connection_map", ConnectionMap);
