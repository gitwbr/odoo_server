import os
"""Isolated endpoint contract tests; no Odoo server or database writes."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = Path(__file__).resolve().parents[1] / os.environ.get('DTSC_TEST_ROOT', 'odoo16E/src/odooE/odoo/custom-addons/dtsc') / 'controllers/print_calculator.py'


class Records(list):
    def filtered(self, predicate):
        return Records(item for item in self if predicate(item))

    def __getitem__(self, key):
        result = super().__getitem__(key)
        return Records(result) if isinstance(key, slice) else result

    @property
    def base_price(self):
        return self[0].base_price


class EstimateTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(SOURCE.read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == 'print_area_estimate')
        method.decorator_list = []
        conversion = SimpleNamespace(conversion_formula='param1 * param2 / 900')
        model = SimpleNamespace(sudo=lambda: model, search=lambda *a, **k: conversion)
        namespace = {'math': math, 'request': SimpleNamespace(env={'dtsc.unit_conversion': model}),
                     'safe_eval': lambda formula, values: eval(formula, {'__builtins__': {}}, values)}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(SOURCE), 'exec'), namespace)
        self.endpoint = namespace['print_area_estimate']
        self.partner = True
        self.role = 'main'
        self.records = Records([SimpleNamespace(product_id=SimpleNamespace(id=7), base_price=50)])
        self.controller = SimpleNamespace(_calculator_page_available=lambda: True, _get_frontend_partner=lambda: self.partner,
            _get_custom_login_role=lambda: self.role, _calculator_quotations=lambda partner: self.records)

    def estimate(self, **values):
        args = dict(width=120, height=240, quantity=1, product_id=7)
        args.update(values)
        return self.endpoint(self.controller, **args)

    def test_reference_example(self):
        self.assertEqual(self.estimate(), {'units': 32, 'amount': 1600})

    def test_per_piece_rounding_and_minimum(self):
        self.assertEqual(self.estimate(width=31, height=30, quantity=3), {'units': 2, 'amount': 300})
        self.assertEqual(self.estimate(width=1, height=1)['units'], 1)

    def test_public_estimate_and_subaccount_price_restriction(self):
        self.partner = False
        self.assertEqual(self.estimate(), {'units': 32, 'amount': 1600})
        self.partner, self.role = True, 'sub'
        self.assertIn('error', self.estimate())

    def test_unknown_product_and_unpriced_product(self):
        self.assertIn('error', self.estimate(product_id=999))
        self.records[0].base_price = 0
        self.assertIn('error', self.estimate())

    def test_invalid_input(self):
        for values in ({'width': -1}, {'height': 0}, {'width': 'nan'}, {'height': 'inf'},
                       {'quantity': 1.5}, {'quantity': None}, {'product_id': 'bad'}, {'width': 100001}):
            with self.subTest(values=values):
                self.assertIn('error', self.estimate(**values))


class PageRoutingTests(unittest.TestCase):
    def test_visitor_uses_estimate_template(self):
        self.check_route(False)

    def test_member_uses_estimate_template(self):
        self.check_route(True)

    def check_route(self, member):
        tree = ast.parse(SOURCE.read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == 'print_area_calculator')
        method.decorator_list = []
        original_page = object()
        calls = []
        def render(template, values, **kwargs):
            calls.append(template)
            return 'member-page'
        request = SimpleNamespace(env={'ir.http': SimpleNamespace(_serve_page=lambda: original_page)}, render=render)
        namespace = {'request': request}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(SOURCE), 'exec'), namespace)
        controller = SimpleNamespace(_calculator_page_available=lambda: True, _get_frontend_partner=lambda: member,
            _get_custom_login_role=lambda: 'main',
            _calculator_quotations=lambda partner: SimpleNamespace(mapped=lambda name: SimpleNamespace(sorted=lambda field: [])))
        result = namespace['print_area_calculator'](controller)
        self.assertEqual(result, 'member-page')
        self.assertEqual(calls, ['dtsc.print_area_calculator'])


class PublicationTests(unittest.TestCase):
    def test_publication_and_designer_preview(self):
        tree = ast.parse(SOURCE.read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == '_calculator_page_available')
        for exists, visible, designer, expected in [
            (True, True, False, True), (True, False, False, False),
            (True, False, True, True), (False, False, True, False),
        ]:
            with self.subTest(exists=exists, visible=visible, designer=designer):
                page = SimpleNamespace(is_visible=visible) if exists else False
                model = SimpleNamespace(sudo=lambda: model, search=lambda *a, **k: page)
                class Env(dict):
                    user = SimpleNamespace(has_group=lambda group: designer)
                request = SimpleNamespace(env=Env({'website.page': model}), website=SimpleNamespace(website_domain=lambda: []))
                scope = {'request': request}
                exec(compile(ast.Module(body=[method], type_ignores=[]), str(SOURCE), 'exec'), scope)
                self.assertEqual(scope['_calculator_page_available'](None), expected)

    def test_unpublished_blocks_page_and_estimate(self):
        tree = ast.parse(SOURCE.read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        scope = {'request': SimpleNamespace(not_found=lambda: '404')}
        controller = SimpleNamespace(_calculator_page_available=lambda: False)
        for name in ['print_area_calculator', 'print_area_estimate']:
            method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)
            method.decorator_list = []
            exec(compile(ast.Module(body=[method], type_ignores=[]), str(SOURCE), 'exec'), scope)
            result = scope[name](controller)
            if name == 'print_area_calculator':
                self.assertEqual(result, '404')
            else:
                self.assertIn('error', result)


class QuotationScopeTests(unittest.TestCase):
    def test_server_selects_public_or_member_class(self):
        tree = ast.parse(SOURCE.read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_calculator_quotations')
        class Category(list):
            @property
            def id(self):
                return self[0]
        for partner, categories, expected in [(False, Category([97]), 97),
                (SimpleNamespace(customclass_id=Category([45])), Category([97]), 45),
                (False, Category([]), None), (False, Category([97,98]), None),
                (SimpleNamespace(customclass_id=Category([])), Category([97]), None)]:
            calls = []
            def find_class(domain, **kwargs):
                self.assertEqual(domain, [('name', '=', '非會員網路客')])
                return categories
            category_model = SimpleNamespace(sudo=lambda: category_model, _search=find_class, browse=lambda ids: ids)
            quote_model = SimpleNamespace(sudo=lambda: quote_model, browse=lambda: [], search=lambda domain: calls.append(domain))
            scope = {'SUPERUSER_ID': 1, 'request': SimpleNamespace(env={'dtsc.customclass': category_model, 'dtsc.quotation': quote_model})}
            exec(compile(ast.Module(body=[method], type_ignores=[]), str(SOURCE), 'exec'), scope)
            scope['_calculator_quotations'](None, partner)
            if expected is None:
                self.assertFalse(calls)
            else:
                self.assertIn(('customer_class_id', '=', expected), calls[0])


if __name__ == '__main__':
    unittest.main()
