import hashlib
import hmac
import json
import logging
import time

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

PARAM_TOKEN = 'mazta.token'     # pasangan yang sama dengan Request Maklon
PARAM_SECRET = 'mazta.secret'


def _jawab(data, status=200):
    return request.make_json_response(data, status=status)


def _verifikasi():
    """Token (Bearer) + HMAC-SHA256(secret, timestamp + '.' + body). Kembalian: (body dict, galat)."""
    icp = request.env['ir.config_parameter'].sudo()
    token = (icp.get_param(PARAM_TOKEN) or '').strip()
    secret = (icp.get_param(PARAM_SECRET) or '').strip()
    if not token or not secret:
        return None, 'integrasi belum dikonfigurasi'
    hdr = request.httprequest.headers
    auth = (hdr.get('Authorization') or '').replace('Bearer ', '', 1).strip()
    if not hmac.compare_digest(auth, token):
        return None, 'token tidak valid'
    ts = (hdr.get('X-Timestamp') or '').strip()
    try:
        if abs(time.time() - int(ts)) > 300:
            return None, 'X-Timestamp kedaluwarsa'
    except ValueError:
        return None, 'X-Timestamp tidak valid'
    raw = request.httprequest.get_data()
    want = hmac.new(secret.encode(), ts.encode() + b'.' + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest((hdr.get('X-Signature') or '').strip().lower(), want):
        return None, 'tanda tangan tidak valid'
    try:
        return json.loads(raw or b'{}'), None
    except ValueError:
        return None, 'isi bukan JSON'


def _produk(env, nama):
    Produk = env['product.product']
    p = Produk.search([('name', '=ilike', nama)], limit=1)
    if not p:
        # Produk belum ada di Odoo: dibuat supaya baris bisa terbentuk (rapikan kategori/satuannya di Odoo).
        p = Produk.create({'name': nama or '-', 'purchase_ok': True})
    return p


def _satuan(env, teks):
    teks = (teks or '').strip()
    return env['uom.uom'].search([('name', '=ilike', teks)], limit=1) if teks else env['uom.uom']


class MaztaPurchaseController(http.Controller):

    @http.route('/maztafinance/purchase-request', type='http', auth='public', methods=['POST'], csrf=False)
    def purchase_request(self, **kw):
        data, err = _verifikasi()
        if err:
            return _jawab({'ok': False, 'error': err}, 401)
        nomor = (data.get('request_id') or '').strip()
        if not nomor:
            return _jawab({'ok': False, 'error': 'request_id wajib'}, 400)
        env = request.env(su=True)
        Pr = env['purchase.request']
        rec = Pr.search([('mazta_request_id', '=', nomor)], limit=1)
        if rec:  # idempoten
            return _jawab({'ok': True, 'odoo_id': rec.id, 'odoo_name': rec.name, 'state': 'purchase'})
        entitas = (data.get('entitas') or '').strip()
        company = env['res.company'].search([('name', '=ilike', entitas)], limit=1) if entitas else env['res.company']
        dept = env['hr.department'].search([('name', '=ilike', (data.get('department') or '').strip())], limit=1) \
            if data.get('department') else env['hr.department']
        lines = []
        for l in data.get('lines') or []:
            produk = _produk(env, l.get('name'))
            uom = _satuan(env, l.get('unit'))
            vals = {
                'line_type': 'product', 'product_id': produk.id, 'description': l.get('name') or produk.display_name,
                'product_qty': l.get('qty') or 0, 'price_unit': l.get('price') or 0,
            }
            if uom:
                vals['product_uom'] = uom.id
            lines.append((0, 0, vals))
        vals = {
            'name': nomor, 'mazta_request_id': nomor, 'mazta_entitas': entitas or False,
            'mazta_pemohon': (data.get('requested_by') or '').strip() or False,
            'department_id': dept.id or False, 'request_line_ids': lines,
            # Approval sudah selesai di MazTaFinance -> langsung berstatus Purchase Request (final).
            'state': 'pr',
        }
        if data.get('date'):
            vals['date_usulan'] = data['date']
        if company:
            vals['company_id'] = company.id
        rec = Pr.with_context(mazta_skip_sync=True).create(vals)
        if data.get('note'):
            rec.message_post(body='Catatan dari MazTaFinance: %s' % data['note'])
        return _jawab({'ok': True, 'odoo_id': rec.id, 'odoo_name': rec.name, 'state': 'purchase'})

    @http.route('/maztafinance/purchase-order', type='http', auth='public', methods=['POST'], csrf=False)
    def purchase_order(self, **kw):
        data, err = _verifikasi()
        if err:
            return _jawab({'ok': False, 'error': err}, 401)
        nomor = (data.get('order_id') or '').strip()
        vendor_nama = (data.get('vendor') or '').strip()
        if not nomor or not vendor_nama:
            return _jawab({'ok': False, 'error': 'order_id dan vendor wajib'}, 400)
        env = request.env(su=True)
        po = env['purchase.order'].search([('mazta_order_id', '=', nomor)], limit=1)
        if po:  # idempoten
            return _jawab({'ok': True, 'odoo_id': po.id, 'odoo_name': po.name, 'state': po.state})
        partner = env['res.partner'].search([('name', '=ilike', vendor_nama)], limit=1)
        if not partner:
            partner = env['res.partner'].create({'name': vendor_nama, 'supplier_rank': 1,
                                                 'street': data.get('vendor_address') or False})
        lines = []
        for l in data.get('lines') or []:
            produk = _produk(env, l.get('name'))
            lines.append((0, 0, {
                'product_id': produk.id, 'name': l.get('name') or produk.display_name,
                'product_qty': l.get('qty') or 0, 'price_unit': l.get('price') or 0,
                'mazta_line_id': l.get('line_id') or 0,
                'date_planned': data.get('delivery_date') or data.get('date') or False,
            }))
        vals = {
            'partner_id': partner.id, 'mazta_order_id': nomor, 'mazta_entitas': data.get('entitas') or False,
            'mazta_pemohon': (data.get('requested_by') or '').strip() or False,
            'partner_ref': data.get('reference_no') or False, 'origin': nomor, 'notes': data.get('note') or False,
            'order_line': lines,
        }
        entitas = (data.get('entitas') or '').strip()
        company = env['res.company'].search([('name', '=ilike', entitas)], limit=1) if entitas else env['res.company']
        if company:
            vals['company_id'] = company.id
        pr = env['purchase.request'].search([('name', '=', (data.get('reference_no') or '').strip())], limit=1) \
            if data.get('reference_no') else env['purchase.request']
        if pr:
            vals['purchase_request_id'] = pr.id
        # Approval sudah selesai di MazTaFinance -> PO langsung FINAL (state 'purchase'), bukan RFQ draft.
        po = env['purchase.order'].with_context(mazta_skip_sync=True).create(vals)
        po.with_context(mazta_skip_sync=True).button_confirm()
        if po.state == 'to approve':  # double validation Odoo: dilewati, sudah disetujui di MazTaFinance
            po.with_context(mazta_skip_sync=True).button_approve(force=True)
        return _jawab({'ok': True, 'odoo_id': po.id, 'odoo_name': po.name, 'state': po.state})
