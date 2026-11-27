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
        self.controller = SimpleNamespace(_get_frontend_partner=lambda: self.partner,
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

    def test_visitor_and_subaccount_never_receive_price(self):
        self.partner = False
        self.assertIn('error', self.estimate())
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
    def test_visitor_uses_original_website_page(self):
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
        controller = SimpleNamespace(_get_frontend_partner=lambda: member,
            _get_custom_login_role=lambda: 'main',
            _calculator_quotations=lambda partner: SimpleNamespace(mapped=lambda name: SimpleNamespace(sorted=lambda field: [])))
        result = namespace['print_area_calculator'](controller)
        if member:
            self.assertEqual(result, 'member-page')
            self.assertEqual(calls, ['dtsc.print_area_calculator'])
        else:
            self.assertIs(result, original_page)
            self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
