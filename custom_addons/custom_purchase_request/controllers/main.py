import base64
import hashlib
import hmac
import json
import logging
import time

from odoo import fields, http
from odoo.http import request
from odoo.tools import plaintext2html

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


def _env_api():
    """Environment dengan hak penuh tetapi atas nama user API (bukan Public user), supaya 'Dibuat oleh'
    di dokumen tidak tertulis Public user. User dipilih lewat parameter sistem mazta.api_user (login);
    kosong = Administrator."""
    icp = request.env['ir.config_parameter'].sudo()
    login = (icp.get_param('mazta.api_user') or '').strip()
    Users = request.env['res.users'].sudo()
    user = Users.search([('login', '=', login)], limit=1) if login else Users
    user = user or Users.search([('login', '=', 'admin')], limit=1) or Users.browse(2)
    return request.env(user=user.id, su=True)


def _company(env, data):
    entitas = (data.get('entitas') or '').strip()
    return env['res.company'].search([('name', '=ilike', entitas)], limit=1) if entitas else env['res.company']


def _partner(env, nama, company, vals=None):
    """Cari partner lewat nama, HANYA yang tidak terikat company atau company-nya sama dengan dokumen
    (kalau tidak, Odoo menolak: 'no company crossover'). Bila belum ada, dibuat tanpa company."""
    dom = [('name', '=ilike', nama)]
    if company:
        dom += ['|', ('company_id', '=', False), ('company_id', '=', company.id)]
    partner = env['res.partner'].search(dom, limit=1)
    if not partner:
        partner = env['res.partner'].create(dict(vals or {}, name=nama, supplier_rank=1, company_id=False))
    return partner


def _riwayat(env, rec, data):
    """Riwayat approval dari MazTaFinance ditulis ke chatter (sekali, saat dokumen dibuat)."""
    teks = ((data.get('approvals') or {}).get('text') or '').strip()
    if teks and hasattr(rec, "message_post"):
        rec.message_post(body=plaintext2html('Riwayat approval MazTaFinance:\n' + teks),
                         author_id=env.user.partner_id.id)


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


def _vendor_lines(env, data, company=None):
    """Rekomendasi vendor: cocokkan lewat nama (dibuat di Contacts bila belum ada), tanpa dobel."""
    hasil, dipakai = [], set()
    for i, v in enumerate(data.get('vendors') or []):
        nama_v = (v.get('name') or '').strip()
        if not nama_v:
            continue
        partner = _partner(env, nama_v, company, {
            'phone': v.get('phone') or False, 'street': v.get('street') or False, 'city': v.get('city') or False})
        if partner.id in dipakai:
            continue
        dipakai.add(partner.id)
        hasil.append((0, 0, {'partner_id': partner.id, 'sequence': 10 * (i + 1)}))
    return hasil


def _pajak_diskon(env, company, baris):
    """PPN & diskon 1 baris dari MazTaFinance. Diskon di sana rupiah, di Odoo persen.
    Kembalian: (pajak pembelian, diskon %, galat)."""
    kotor = (baris.get('qty') or 0) * (baris.get('price') or 0)
    diskon = (baris.get('discount') or 0) * 100.0 / kotor if kotor else 0.0
    tarif = baris.get('tax_rate') or 0
    pajak = env['account.tax']
    if tarif:
        pajak = pajak.search([('type_tax_use', '=', 'purchase'), ('amount_type', '=', 'percent'),
                              ('amount', '=', tarif), ('company_id', '=', company.id)])
        pajak = pajak.filtered(lambda t: not t.price_include)[:1]
        if not pajak:
            return pajak, diskon, 'Pajak pembelian %s%% (di luar harga) belum ada di Odoo (%s)' % (tarif, company.name)
    return pajak, diskon, None


def _lampiran(env, rec, data):
    """Attachment dari MazTaFinance ditempel ke record (tampil di chatter). Berkas yang sama tidak diulang."""
    Att = env['ir.attachment']
    baru = Att.browse()
    for f in data.get('attachments') or []:
        nama = (f.get('name') or '').strip()
        isi = f.get('data') or ''
        if not nama or not isi:
            continue
        sidik = hashlib.sha1(base64.b64decode(isi)).hexdigest()
        if Att.search_count([('res_model', '=', rec._name), ('res_id', '=', rec.id), ('checksum', '=', sidik)]):
            continue
        baru |= Att.create({'name': nama, 'datas': isi, 'mimetype': f.get('mimetype') or False,
                            'res_model': rec._name, 'res_id': rec.id})
    if baru:
        rec.message_post(body='Attachment dari MazTaFinance', attachment_ids=baru.ids)
    return baru


class MaztaPurchaseController(http.Controller):

    @http.route('/maztafinance/purchase-request', type='http', auth='public', methods=['POST'], csrf=False)
    def purchase_request(self, **kw):
        data, err = _verifikasi()
        if err:
            return _jawab({'ok': False, 'error': err}, 401)
        nomor = (data.get('request_id') or '').strip()
        if not nomor:
            return _jawab({'ok': False, 'error': 'request_id wajib'}, 400)
        env = _env_api()
        Pr = env['purchase.request']
        rec = Pr.search([('mazta_request_id', '=', nomor)], limit=1)
        if rec:  # idempoten; kirim ulang melengkapi vendor yang belum ada
            if not rec.vendor_line_ids:
                rec.with_context(mazta_skip_sync=True).write({'vendor_line_ids': _vendor_lines(env, data, _company(env, data))})
            _lampiran(env, rec, data)
            return _jawab({'ok': True, 'odoo_id': rec.id, 'odoo_name': rec.name, 'state': 'purchase'})
        entitas = (data.get('entitas') or '').strip()
        company = _company(env, data)
        pemohon = (data.get('requested_by') or '').strip()
        # PIC Department = karyawan Odoo dengan nama sama dengan pemohon (bila ada); departemen dicocokkan lewat nama,
        # cadangan: departemen karyawan itu.
        karyawan = env['hr.employee'].search([('name', '=ilike', pemohon)], limit=1) if pemohon else env['hr.employee']
        dept_nama = (data.get('department') or '').strip()
        Dept = env['hr.department']
        dept = Dept.search([('name', '=ilike', dept_nama)], limit=1) if dept_nama else Dept
        if not dept and dept_nama:
            dept = Dept.search([('complete_name', 'ilike', dept_nama)], limit=1)
        if not dept:
            dept = karyawan.department_id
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
        vendor_lines = _vendor_lines(env, data, company)
        vals = {
            'name': nomor, 'mazta_request_id': nomor, 'mazta_entitas': entitas or False,
            'mazta_pemohon': (data.get('requested_by') or '').strip() or False,
            'department_id': dept.id or False, 'request_line_ids': lines, 'vendor_line_ids': vendor_lines,
            'whatsapp_no': data.get('phone') or False, 'pic_dept': karyawan.id or False,
            # Approval sudah selesai di MazTaFinance -> langsung berstatus Purchase Request (final).
            'state': 'pr',
        }
        mata_uang = env['res.currency'].with_context(active_test=False).search(
            [('name', '=', (data.get('currency') or 'IDR').upper())], limit=1)
        if mata_uang:
            mata_uang.active = True  # USD bisa saja nonaktif di Odoo; diaktifkan agar bisa dipakai di PR
            vals['currency_id'] = mata_uang.id
        if data.get('date'):
            vals['date_usulan'] = data['date']
        if company:
            vals['company_id'] = company.id
        rec = Pr.with_context(mazta_skip_sync=True).create(vals)
        if data.get('note'):
            rec.message_post(body='Catatan dari MazTaFinance: %s' % data['note'])
        _riwayat(env, rec, data)
        _lampiran(env, rec, data)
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
        env = _env_api()
        po = env['purchase.order'].search([('mazta_order_id', '=', nomor)], limit=1)
        if po:  # idempoten
            return _jawab({'ok': True, 'odoo_id': po.id, 'odoo_name': po.name, 'state': po.state})
        company = _company(env, data)
        partner = _partner(env, vendor_nama, company, {'street': data.get('vendor_address') or False})
        lines = []
        for l in data.get('lines') or []:
            pajak, diskon, galat = _pajak_diskon(env, company or env.company, l)
            if galat:
                return _jawab({'ok': False, 'error': galat}, 422)
            produk = _produk(env, l.get('name'))
            lines.append((0, 0, {
                'product_id': produk.id, 'name': l.get('name') or produk.display_name,
                'product_qty': l.get('qty') or 0, 'price_unit': l.get('price') or 0,
                # Selalu diisi (juga bila kosong) supaya pajak bawaan produk tidak ikut menempel.
                'discount': diskon, 'tax_ids': [(6, 0, pajak.ids)],
                'mazta_line_id': l.get('line_id') or 0,
                'date_planned': data.get('delivery_date') or data.get('date') or False,
            }))
        vals = {
            'partner_id': partner.id, 'mazta_order_id': nomor, 'mazta_entitas': data.get('entitas') or False,
            'mazta_pemohon': (data.get('requested_by') or '').strip() or False,
            'partner_ref': data.get('reference_no') or False, 'origin': nomor,
            'note': plaintext2html(data['note']) if data.get('note') else False,
            'order_line': lines,
        }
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
        _riwayat(env, po, data)
        return _jawab({'ok': True, 'odoo_id': po.id, 'odoo_name': po.name, 'state': po.state})

    @http.route('/maztafinance/usulan-dana', type='http', auth='public', methods=['POST'], csrf=False)
    def usulan_dana(self, **kw):
        """Usulan Dana Purchase yang sudah disetujui di MazTaFinance -> Usulan Dana Odoo berstatus Approved."""
        data, err = _verifikasi()
        if err:
            return _jawab({'ok': False, 'error': err}, 401)
        nomor = (data.get('usulan_id') or '').strip()
        if not nomor:
            return _jawab({'ok': False, 'error': 'usulan_id wajib'}, 400)
        env = _env_api()
        Usulan = env['usulan.usulan.dana']
        rec = Usulan.search([('mazta_usulan_id', '=', nomor)], limit=1)
        if rec:  # idempoten; kirim ulang melengkapi attachment yang belum ada
            baru = _lampiran(env, rec, data)
            if baru:
                rec.write({'attachment_ids': [(4, a.id) for a in baru]})
            return _jawab({'ok': True, 'odoo_id': rec.id, 'odoo_name': rec.name, 'state': rec.state})
        company = _company(env, data) or env.company

        orders = env['purchase.order']
        per_nomor = {}
        for l in data.get('lines') or []:
            no_po = l.get('po')
            if no_po in per_nomor:
                continue
            po = env['purchase.order'].search([('mazta_order_id', '=', no_po)], limit=1)
            if not po and l.get('po_odoo_id'):
                po = env['purchase.order'].browse(l['po_odoo_id']).exists()
            per_nomor[no_po] = po
            orders |= po

        # Departemen & PIC wajib di Odoo: dicocokkan lewat nama; cadangan dari PR/PO, lalu kepala departemennya.
        pemohon = (data.get('requested_by') or '').strip()
        karyawan = env['hr.employee'].search([('name', '=ilike', pemohon)], limit=1) if pemohon else env['hr.employee']
        requests_ = orders.mapped('purchase_request_id')
        dept_nama = (data.get('department') or '').strip()
        Dept = env['hr.department']
        dept = Dept.search([('name', '=ilike', dept_nama)], limit=1) if dept_nama else Dept
        if not dept and dept_nama:
            dept = Dept.search([('complete_name', 'ilike', dept_nama)], limit=1)
        dept = dept or requests_.mapped('department_id')[:1] or karyawan.department_id
        pic = karyawan or requests_.mapped('pic_dept')[:1] or dept.manager_id
        if not dept or not pic:
            return _jawab({'ok': False, 'error': 'Departemen "%s" / karyawan "%s" tidak ditemukan di Odoo. '
                           'Samakan namanya di Odoo (Employees), lalu kirim ulang.' % (dept_nama or '-', pemohon or '-')}, 422)

        vendor_nama = (data.get('vendor') or '').strip()
        partner = orders.mapped('partner_id')[:1]
        if not partner and vendor_nama:
            partner = _partner(env, vendor_nama, company)
        idr = env['res.currency'].search([('name', '=', 'IDR')], limit=1)

        lines = []
        for l in data.get('lines') or []:
            pajak, diskon, galat = _pajak_diskon(env, company, l)
            if galat:
                return _jawab({'ok': False, 'error': galat}, 422)
            produk = _produk(env, l.get('name'))
            uom = _satuan(env, l.get('unit'))
            vals = {
                'line_type': 'product', 'product_id': produk.id, 'quantity': l.get('qty') or 0,
                'price_unit': l.get('price') or 0,
                'discount': diskon,
                'keterangan': l.get('note') or l.get('name') or produk.display_name,
                'tax_ids': [(6, 0, pajak.ids)],
                'purchase_order_id': per_nomor.get(l.get('po'), env['purchase.order']).id or False,
            }
            if idr:
                vals['currency_id'] = idr.id
            if uom:
                vals['uom_id'] = uom.id
            lines.append((0, 0, vals))

        keterangan = data.get('description') or ''
        if data.get('orders'):
            keterangan = ('%s\nPO MazTaFinance: %s' % (keterangan, ', '.join(data['orders']))).strip()
        vals = {
            'name': nomor, 'mazta_usulan_id': nomor, 'company_id': company.id, 'department_id': dept.id,
            'pic_id': pic.id, 'pemohon': pemohon or False, 'vendor_id': partner.id or False,
            'description': keterangan, 'line_ids': lines, 'is_ppn': any(v[2]['tax_ids'][0][2] for v in lines),
            'purchase_order_ids': [(6, 0, orders.ids)],
            'po_line_ids': [(0, 0, v) for po in orders for v in Usulan._prepare_po_lines(po)],
            # Approval sudah selesai di MazTaFinance -> langsung Approved (lanjut Check Tax / Plan Payment di Odoo).
            'state': 'approve', 'date_submitted': fields.Datetime.now(),
        }
        if data.get('date'):
            vals['tgl_usulan'] = data['date']
        rec = Usulan.with_company(company).create(vals)
        _riwayat(env, rec, data)
        baru = _lampiran(env, rec, data)
        if baru:
            rec.write({'attachment_ids': [(4, a.id) for a in baru]})
        return _jawab({'ok': True, 'odoo_id': rec.id, 'odoo_name': rec.name, 'state': rec.state})
