from odoo import models
from odoo.http import request

from ..utils.site_urls import local_url, localize_html


class WebsiteLocalUrls(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _post_dispatch(cls, response):
        if getattr(request, 'is_frontend', False):
            location = response.headers.get('Location')
            if location:
                response.headers['Location'] = local_url(location)
            if response.mimetype == 'text/html' and not response.is_streamed and not response.direct_passthrough:
                original = response.get_data(as_text=True)
                normalized = localize_html(original)
                if normalized != original:
                    response.set_data(normalized)
                    response.headers.pop('ETag', None)
        return super()._post_dispatch(response)
