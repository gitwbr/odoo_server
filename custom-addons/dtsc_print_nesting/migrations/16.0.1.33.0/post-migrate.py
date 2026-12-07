# -*- coding: utf-8 -*-
"""把舊行級 layout_tiff 遷到 dtsc.checkout.layout.file 子表。"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        SELECT id FROM dtsc_checkoutline
         WHERE layout_tiff_filename IS NOT NULL
           AND BTRIM(layout_tiff_filename) <> ''
           AND id NOT IN (
               SELECT DISTINCT checkout_line_id
                 FROM dtsc_checkout_layout_file
                WHERE checkout_line_id IS NOT NULL
           )
        """
    )
    line_ids = [r[0] for r in cr.fetchall()]
    if not line_ids:
        _logger.info('layout multi-file migrate: nothing to do')
        return

    env = None
    try:
        from odoo import api, SUPERUSER_ID
        env = api.Environment(cr, SUPERUSER_ID, {})
    except Exception:
        _logger.exception('layout multi-file migrate: cannot build env')
        return

    Line = env['dtsc.checkoutline']
    for line in Line.browse(line_ids):
        try:
            line._ensure_legacy_layout_file()
        except Exception:
            _logger.exception('layout multi-file migrate failed for line %s', line.id)
    _logger.info('layout multi-file migrate: processed %s lines', len(line_ids))
