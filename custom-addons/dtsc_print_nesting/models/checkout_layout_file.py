# -*- coding: utf-8 -*-
import base64
import logging
from io import BytesIO

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


class CheckoutLayoutFile(models.Model):
    _name = 'dtsc.checkout.layout.file'
    _description = '大圖項次印刷圖（可多張）'
    _order = 'sequence, id'

    checkout_line_id = fields.Many2one(
        'dtsc.checkoutline',
        string='大圖項次',
        required=True,
        ondelete='cascade',
        index=True,
    )
    sequence = fields.Integer(string='序', default=10, index=True)
    layout_tiff = fields.Binary(string='排版 TIFF', attachment=True, copy=False)
    layout_tiff_filename = fields.Char(string='印刷圖檔', copy=False)
    layout_tiff_preview = fields.Binary(
        string='預覽', attachment=True, copy=False,
    )
    layout_tiff_colorspace = fields.Char(string='色彩模式', copy=False, readonly=True)
    layout_bleed_width = fields.Char(string='出血後寬', copy=False)
    layout_bleed_height = fields.Char(string='出血後高', copy=False)

    def _has_layout_tiff_file(self):
        self.ensure_one()
        if self.layout_tiff_filename:
            return True
        return bool(self.env['ir.attachment'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('res_field', '=', 'layout_tiff'),
            ('file_size', '>', 0),
        ], limit=1))

    def _preview_attachment(self):
        self.ensure_one()
        return self.env['ir.attachment'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('res_field', '=', 'layout_tiff_preview'),
            ('file_size', '>', 0),
        ], limit=1)

    def _read_layout_tiff_raw(self):
        """回傳 (raw_bytes|None, filename|None)。"""
        self.ensure_one()
        Att = self.env['ir.attachment'].sudo()
        att = Att.search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('res_field', '=', 'layout_tiff'),
        ], limit=1)
        if att and att.datas:
            raw = base64.b64decode(att.with_context(bin_size=False).datas)
            return raw, att.name or self.layout_tiff_filename
        data = self.with_context(bin_size=False).layout_tiff
        if not data:
            return None, None
        if isinstance(data, bytes):
            try:
                raw = base64.b64decode(data)
            except Exception:  # noqa: BLE001
                raw = data
        else:
            raw = base64.b64decode(data)
        return raw, self.layout_tiff_filename

    def _store_preview_b64(self, preview_b64):
        """把 JPEG base64 預覽寫成附件（避免 Binary write 被圖片管線吃掉）。"""
        self.ensure_one()
        if not preview_b64:
            return False
        if isinstance(preview_b64, bytes):
            preview_b64 = preview_b64.decode('ascii')
        raw = base64.b64decode(preview_b64)
        Att = self.env['ir.attachment'].sudo().with_context(image_no_postprocess=True)
        Att.search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('res_field', '=', 'layout_tiff_preview'),
        ]).unlink()
        Att.create({
            'name': 'preview.jpg',
            'res_model': self._name,
            'res_id': self.id,
            'res_field': 'layout_tiff_preview',
            'type': 'binary',
            'raw': raw,
            'mimetype': 'image/jpeg',
        })
        self.invalidate_recordset(['layout_tiff_preview'])
        return True

    def _ensure_preview_attachment(self):
        """沒有預覽時從印刷 TIFF 現場生成（修復多圖後印刷池只見綠塊）。"""
        self.ensure_one()
        att = self._preview_attachment()
        if att:
            return att
        if Image is None:
            return self.env['ir.attachment']
        raw, _fname = self._read_layout_tiff_raw()
        if not raw:
            return self.env['ir.attachment']
        try:
            Line = self.env['dtsc.checkoutline']
            info = Line._process_layout_tiff(raw, need_size=False, need_preview=True)
            preview = info.get('preview')
            if not preview:
                return self.env['ir.attachment']
            self._store_preview_b64(preview)
            return self._preview_attachment()
        except Exception as err:  # noqa: BLE001
            _logger.warning('layout file %s regenerate preview failed: %s', self.id, err)
            return self.env['ir.attachment']

    def _preview_url(self):
        self.ensure_one()
        att = self._ensure_preview_attachment()
        if not att:
            return False
        unique = att.write_date or att.id
        return (
            '/web/image/dtsc.checkout.layout.file/%s/layout_tiff_preview'
            '?unique=%s'
        ) % (self.id, unique)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.mapped('checkout_line_id')._sync_layout_files_to_line()
        return records

    def write(self, vals):
        res = super().write(vals)
        self.mapped('checkout_line_id')._sync_layout_files_to_line()
        return res

    def unlink(self):
        lines = self.mapped('checkout_line_id')
        res = super().unlink()
        lines._sync_layout_files_to_line()
        return res
