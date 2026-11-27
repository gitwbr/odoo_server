const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
let methods;
const widget = {registry: {}, Widget: {extend(value) { methods = value; return value; }}};
vm.runInNewContext(fs.readFileSync((process.env.DTSC_TEST_ROOT || 'odoo16E/src/odooE/odoo/custom-addons/dtsc') + '/static/src/js/image_resolution_check.js', 'utf8'), {
    odoo: {define(name, factory) { factory(name => name === 'web.public.widget' ? widget : {}); }},
});
function field(value) {
    return {value, val(v) {if (arguments.length) {this.value = v; return this;} return this.value;},
        css() {return this;}, hide(){}, show(){}, attr(){return this;}, scrollLeft(){}, scrollTop(){}};
}
const ctx = {...methods, isMember: true, isProcessing: false, originalWidthPx: 720, originalHeightPx: 360,
    $targetWidth: field(25.4), $targetHeight: field(''), $imagePreview: field(''), $warning: field(''),
    $infoBox: field(''), $previewContainer: field(''),
    $orderEntry: {toggleClass(name, hidden) {this.hidden = hidden;}}};
ctx._updatePreview(); assert.equal(ctx.$orderEntry.hidden, false);
ctx.isMember = false; ctx._updateOrderEntry(); assert.equal(ctx.$orderEntry.hidden, true);
ctx.isMember = true;
for (const value of ['', 0, -1, Infinity, 50.8]) {
    ctx.$targetWidth.val(value); ctx._updatePreview(); assert.equal(ctx.$orderEntry.hidden, true);
}
ctx.$targetWidth.val(20); ctx.isProcessing = true; ctx._updatePreview(); assert.equal(ctx.$orderEntry.hidden, true);
ctx.isProcessing = false; ctx._updatePreview(); assert.equal(ctx.$orderEntry.hidden, false);
ctx._resetTool(); assert.equal(ctx.$orderEntry.hidden, true);
console.log('Member, visitor, invalid dimensions, enlargement, processing and reset checks passed');
