import math

from odoo import http
from odoo.http import request
from odoo.tools.safe_eval import safe_eval

from .main import Checkout


class PrintCalculator(Checkout):
    def _calculator_page_available(self):
        page = request.env['website.page'].sudo().search(
            [('url', '=', '/print-area-calculator')] + request.website.website_domain(),
            order='website_id asc', limit=1,
        )
        # Match Odoo's website page publication/scheduled-publication behavior.
        # Website designers may preview an unpublished page.
        return bool(page and (page.is_visible or request.env.user.has_group(
            'website.group_website_designer')))

    def _calculator_quotations(self, partner):
        if partner:
            customer_class = partner.customclass_id
        else:
            # Public pricing is selected by the server, never by a client class ID.
            # Bypass only the salesperson-specific search override for this
            # fixed public class; never accept a class name/ID from the client.
            classes = request.env['dtsc.customclass'].sudo()
            customer_class = classes.browse(classes._search([
                ('name', '=', '非會員網路客'),
            ], limit=2))
        if len(customer_class) != 1:
            return request.env['dtsc.quotation'].sudo().browse()
        return request.env['dtsc.quotation'].sudo().search([
            ('customer_class_id', '=', customer_class.id),
            ('product_id.sale_ok', '=', True),
            ('product_id.active', '=', True),
        ])

    @http.route('/print-area-calculator', type='http', auth='public', website=True, sitemap=True)
    def print_area_calculator(self, **kwargs):
        if not self._calculator_page_available():
            return request.not_found()
        partner = self._get_frontend_partner()
        return request.render('dtsc.print_area_calculator', {
            'is_member': bool(partner),
            'show_price': not partner or self._get_custom_login_role() != 'sub',
            'materials': self._calculator_quotations(partner).mapped('product_id').sorted('name'),
        }, headers={'Cache-Control': 'no-store'})

    @http.route('/dtsc/print-area-calculator/estimate', type='json', auth='public', website=True)
    def print_area_estimate(self, width=None, height=None, quantity=None, product_id=None):
        if not self._calculator_page_available():
            return {'error': '此計算機目前未開放。'}
        partner = self._get_frontend_partner()
        if partner and self._get_custom_login_role() == 'sub':
            return {'error': '目前帳號無法查看會員估價。'}
        try:
            width, height, quantity = float(width), float(height), float(quantity)
            if not all(math.isfinite(v) and v > 0 for v in (width, height, quantity)):
                raise ValueError()
            if width > 100000 or height > 100000 or quantity > 100000 or not quantity.is_integer():
                raise ValueError()
            product_id = int(product_id)
        except (ValueError, TypeError, OverflowError):
            return {'error': '請輸入有效尺寸及正整數數量。'}
        quotation = self._calculator_quotations(partner).filtered(
            lambda q: q.product_id.id == product_id)[:1]
        if not quotation or not math.isfinite(quotation.base_price) or quotation.base_price <= 0:
            return {'error': '此材質尚無可用報價，請洽客服。'}
        conversion = request.env['dtsc.unit_conversion'].sudo().search([
            ('name', '=', '單位轉換計算(才數)'),
        ], limit=1)
        try:
            units = float(safe_eval(conversion.conversion_formula or '', {
                'param1': width, 'param2': height,
            }))
            if not math.isfinite(units) or units <= 0:
                raise ValueError()
        except Exception:
            return {'error': '才數換算設定暫時無法使用，請洽客服。'}
        # Match checkout's normal per-piece rounding (mergecai=False).
        billable = math.ceil(units)
        amount = billable * int(quantity) * quotation.base_price
        if not math.isfinite(amount):
            return {'error': '估價超出範圍，請洽客服。'}
        return {'units': billable, 'amount': amount}
