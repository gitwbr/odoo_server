odoo.define('dtsc.print_area_calculator', function (require) {
    'use strict';
    const publicWidget = require('web.public.widget');
    const ajax = require('web.ajax');
    publicWidget.registry.PrintAreaCalculator = publicWidget.Widget.extend({
        selector: '.dtsc-print-calculator',
        events: {'input input': '_update', 'change select': '_update', 'submit form': '_record'},
        start: function () {
            this.revision = 0;
            this.history = [];
            this._update();
            return this._super.apply(this, arguments);
        },
        destroy: function () {
            clearTimeout(this.timer);
            this.revision++;
            return this._super.apply(this, arguments);
        },
        _update: function () {
            clearTimeout(this.timer);
            const revision = ++this.revision;
            const form = this.el.querySelector('form');
            const width = Number(form.elements.width.value);
            const height = Number(form.elements.height.value);
            const valid = form.checkValidity() && Number.isFinite(width * height);
            this.$('.pc-status').text(valid ? '' : '請輸入有效尺寸及正整數數量。');
            this.$('.pc-units').text(valid ? Math.max(1, Math.ceil(width * height / 900)).toFixed(2) + ' 才' : '—');
            if (this.el.dataset.price !== '1') { return; }
            const productId = form.elements.product_id.value;
            this.$('.pc-amount').text(valid && productId ? '計算中…' : '—');
            if (!valid || !productId) { return; }
            this.$('.pc-units').text('—');
            this.timer = setTimeout(() => {
                ajax.jsonRpc('/dtsc/print-area-calculator/estimate', 'call', {
                    width: width, height: height, quantity: Number(form.elements.quantity.value), product_id: productId,
                }).then(result => {
                    if (revision !== this.revision) { return; }
                    this.$('.pc-status').text(result.error || '');
                    this.$('.pc-amount').text(result.error ? '—' : 'NT$ ' + result.amount.toLocaleString('zh-TW', {maximumFractionDigits: 2}));
                    this.$('.pc-units').text(result.error ? '—' : result.units.toFixed(2) + ' 才');
                }).catch(() => {
                    if (revision !== this.revision) { return; }
                    this.$('.pc-amount').text('—');
                    this.$('.pc-status').text('暫時無法取得估價，請稍後重試。');
                });
            }, 250);
        },
        _record: function (event) {
            event.preventDefault();
            const form = this.el.querySelector('form');
            if (this.el.dataset.member === '1' || !form.reportValidity()) { return; }
            this.history.unshift(form.elements.width.value + ' × ' + form.elements.height.value + ' cm：' + this.$('.pc-units').text());
            this.history = this.history.slice(0, 10);
            const list = this.el.querySelector('.pc-history ol');
            list.replaceChildren();
            this.history.forEach(text => {
                const item = document.createElement('li');
                item.textContent = text;
                list.appendChild(item);
            });
        },
    });
});
