import hashlib
import hmac
import json
import logging
import time

import requests

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# Pasangan parameter yang sama dengan Request Maklon (custom_maklon): mazta.base_url / mazta.token / mazta.secret.


class MaztaSync(models.AbstractModel):
    """Kabar balik Odoo -> MazTaFinance (HMAC-SHA256 atas '<timestamp>.<body>')."""
    _name = 'mazta.sync'
    _description = 'MazTaFinance callback helper'

    @api.model
    def kirim(self, jalur, nomor, payload):
        icp = self.env['ir.config_parameter'].sudo()
        base = (icp.get_param('mazta.base_url') or '').strip().rstrip('/')
        token = (icp.get_param('mazta.token') or '').strip()
        secret = (icp.get_param('mazta.secret') or '').strip()
        if not (base and token and secret):
            _logger.info('MazTaFinance callback dilewati: parameter mazta.* belum diisi')
            return False
        body = json.dumps(payload, separators=(',', ':')).encode()
        ts = str(int(time.time()))
        sig = hmac.new(secret.encode(), ts.encode() + b'.' + body, hashlib.sha256).hexdigest()
        try:
            r = requests.post(
                f'{base}/api/integrasi/v1/{jalur}/{nomor}/status', data=body, timeout=15,
                headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {token}',
                         'X-Timestamp': ts, 'X-Signature': sig})
            if r.status_code != 200:
                _logger.warning('MazTaFinance menjawab %s: %s', r.status_code, r.text[:300])
            return r.status_code == 200
        except Exception as e:  # noqa: BLE001 - callback tidak boleh menggagalkan transaksi Odoo
            _logger.warning('MazTaFinance tidak terjangkau: %s', e)
            return False


class PurchaseRequestMazta(models.Model):
    _inherit = 'purchase.request'

    mazta_request_id = fields.Char('No. PR MazTaFinance', index=True, copy=False, readonly=True)
    mazta_entitas = fields.Char('Entitas (MazTaFinance)', copy=False, readonly=True)
    mazta_pemohon = fields.Char(
        'Pemohon', copy=False, tracking=True, default=lambda self: self.env.user.name,
        help='Pembuat PR. PR yang masuk dari MazTaFinance diisi nama pembuatnya di sana (bukan Administrator).')

    # state Odoo -> kosakata status yang dipahami MazTaFinance
    _MAZTA_STATE = {'draft': 'draft', 'to_approve': 'to approve', 'pr': 'purchase', 'cancelled': 'cancel'}

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals and not self.env.context.get('mazta_skip_sync'):
            for r in self.filtered('mazta_request_id'):
                self.env['mazta.sync'].kirim('purchase-request', r.mazta_request_id, {
                    'request_id': r.mazta_request_id, 'odoo_id': r.id, 'odoo_name': r.name,
                    'state': self._MAZTA_STATE.get(r.state, 'draft')})
        return res


class PurchaseOrderMazta(models.Model):
    _inherit = 'purchase.order'

    mazta_order_id = fields.Char('No. PO MazTaFinance', index=True, copy=False, readonly=True)
    mazta_entitas = fields.Char('Entitas (MazTaFinance)', copy=False, readonly=True)
    mazta_pemohon = fields.Char(
        'Pemohon', copy=False, tracking=True, default=lambda self: self.env.user.name,
        help='Pembuat PO. PO yang masuk dari MazTaFinance diisi nama pembuatnya di sana (bukan Administrator).')

    def _mazta_kirim_status(self):
        for po in self.filtered('mazta_order_id'):
            self.env['mazta.sync'].kirim('purchase-order', po.mazta_order_id, {
                'order_id': po.mazta_order_id, 'odoo_id': po.id, 'odoo_name': po.name, 'state': po.state,
                # Hanya penanda ada penerimaan; angka sebenarnya dibaca MazTaFinance langsung dari
                # purchase.order.line.qty_received supaya tidak bisa dipalsukan.
                'lines': [{'line_id': l.mazta_line_id, 'qty_received': l.qty_received}
                          for l in po.order_line if l.mazta_line_id],
            })

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals and not self.env.context.get('mazta_skip_sync'):
            self._mazta_kirim_status()
        return res


class PurchaseOrderLineMazta(models.Model):
    _inherit = 'purchase.order.line'

    mazta_line_id = fields.Integer('ID baris MazTaFinance', index=True, copy=False)


class StockPickingMazta(models.Model):
    _inherit = 'stock.picking'

    def _action_done(self):
        res = super()._action_done()
        # Receipt divalidasi -> kabari MazTaFinance untuk PO terkait.
        self.mapped('move_ids.purchase_line_id.order_id')._mazta_kirim_status()
        return res
