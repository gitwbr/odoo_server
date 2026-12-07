/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";
import { _t } from "@web/core/l10n/translation";
import { sprintf } from "@web/core/utils/strings";
import { formatFloat } from "@web/views/fields/formatters";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

import { Component, useRef, useState, onWillStart, onWillUpdateProps } from "@odoo/owl";

/**
 * 多圖上傳／預覽：縮圖橫排 + 單張刪除（×）+ 一次多選追加。
 */
export class LayoutTiffUploadField extends Component {
    setup() {
        this.rpc = useService("rpc");
        this.notification = useService("notification");
        this.fileInputRef = useRef("fileInput");
        this.state = useState({
            uploading: false,
            phase: "",
            progress: 0,
            files: [],
            fileCount: this.props.record.data.layout_file_count || 0,
            batchIndex: 0,
            batchTotal: 0,
        });
        onWillStart(() => this._loadGallery());
        onWillUpdateProps(async (nextProps) => {
            const nextId = nextProps.record.resId;
            const prevId = this.props.record.resId;
            const nextCount = nextProps.record.data.layout_file_count || 0;
            if (nextId !== prevId || nextCount !== this.state.fileCount) {
                this.state.fileCount = nextCount;
                await this._loadGallery(nextId);
            }
        });
    }

    get maxUploadSize() {
        const sessionMax = session.max_file_upload_size || 0;
        return Math.max(sessionMax, 512 * 1024 * 1024);
    }

    get uploadTitle() {
        return _t("可一次多選；印刷池塊數＝圖張數×項次數量");
    }

    get deleteTitle() {
        return _t("刪除此圖");
    }

    get progressText() {
        const batch =
            this.state.batchTotal > 1
                ? ` (${this.state.batchIndex}/${this.state.batchTotal})`
                : "";
        if (this.state.phase === "processing") {
            return _t("處理中（轉 TIFF／尺寸／預覽）...") + batch;
        }
        if (this.state.phase === "uploading") {
            return `${_t("上傳中")} ${this.state.progress}%` + batch;
        }
        return _t("上載中...") + batch;
    }

    async _loadGallery(lineId) {
        const id = lineId || this.props.record.resId;
        if (!id) {
            this.state.files = [];
            this.state.fileCount = 0;
            return;
        }
        try {
            const result = await this.rpc("/dtsc_print_nesting/layout_tiff/list", {
                line_id: id,
            });
            if (result && result.error) {
                console.warn("layout gallery", result.error);
                return;
            }
            this.state.files = (result && result.files) || [];
            this.state.fileCount = (result && result.file_count) || this.state.files.length;
        } catch (e) {
            console.warn("layout gallery load failed", e);
        }
    }

    onSelectClick() {
        if (this.state.uploading || this.props.readonly) {
            return;
        }
        this.fileInputRef.el.click();
    }

    _postWithProgress(url, formData, onProgress) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open("POST", url);
            xhr.responseType = "text";
            xhr.upload.onprogress = (ev) => {
                if (ev.lengthComputable && onProgress) {
                    onProgress(Math.round((ev.loaded / ev.total) * 100));
                }
            };
            xhr.onload = () => {
                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve(xhr.responseText);
                } else {
                    reject(new Error(sprintf(_t("上傳失敗（HTTP %s）"), xhr.status)));
                }
            };
            xhr.onerror = () => reject(new Error(_t("網路上傳失敗")));
            xhr.onabort = () => reject(new Error(_t("上傳已取消")));
            xhr.send(formData);
        });
    }

    async onFileChange(ev) {
        const files = ev.target.files ? Array.from(ev.target.files) : [];
        ev.target.value = "";
        if (!files.length) {
            return;
        }
        const lineId = this.props.record.resId;
        if (!lineId) {
            this.notification.add(_t("請先保存訂單後再上傳圖檔。"), { type: "warning" });
            return;
        }
        const allowed = [".tif", ".tiff", ".jpg", ".jpeg", ".png", ".pdf", ".ai"];
        const valid = [];
        for (const file of files) {
            const lower = (file.name || "").toLowerCase();
            if (!allowed.some((ext) => lower.endsWith(ext))) {
                this.notification.add(
                    sprintf(_t("略過不支援檔案：%s"), file.name || ""),
                    { type: "warning" }
                );
                continue;
            }
            if (file.size > this.maxUploadSize) {
                this.notification.add(
                    sprintf(
                        _t("檔案超過大小上限（%s）：%s"),
                        formatFloat(this.maxUploadSize, { humanReadable: true }),
                        file.name || ""
                    ),
                    { type: "danger" }
                );
                continue;
            }
            valid.push(file);
        }
        if (!valid.length) {
            return;
        }

        this.state.uploading = true;
        this.state.batchTotal = valid.length;
        let ok = 0;
        let lastResult = null;
        try {
            for (let i = 0; i < valid.length; i++) {
                const file = valid[i];
                this.state.batchIndex = i + 1;
                this.state.phase = "uploading";
                this.state.progress = 0;
                const formData = new FormData();
                formData.append("csrf_token", odoo.csrf_token);
                formData.append("line_id", String(lineId));
                formData.append("ufile", file, file.name);
                const raw = await this._postWithProgress(
                    "/dtsc_print_nesting/layout_tiff/upload",
                    formData,
                    (pct) => {
                        this.state.progress = pct;
                        if (pct >= 100) {
                            this.state.phase = "processing";
                        }
                    }
                );
                this.state.phase = "processing";
                const result = JSON.parse(raw);
                if (result.error) {
                    this.notification.add(result.error, { type: "danger" });
                    continue;
                }
                ok += 1;
                lastResult = result;
            }
            await this._loadGallery(lineId);
            if (lastResult) {
                await this._applyUploadResultToRecord(lastResult);
            }
            if (ok > 0) {
                this.notification.add(
                    sprintf(_t("已上傳 %s 張印刷圖"), ok),
                    { type: "success" }
                );
            }
        } catch (err) {
            console.error(err);
            this.notification.add((err && err.message) || _t("上傳失敗"), { type: "danger" });
        } finally {
            this.state.uploading = false;
            this.state.phase = "";
            this.state.progress = 0;
            this.state.batchIndex = 0;
            this.state.batchTotal = 0;
        }
    }

    async onDeleteOne(ev, fileId) {
        ev.stopPropagation();
        if (this.state.uploading || this.props.readonly) {
            return;
        }
        const lineId = this.props.record.resId;
        if (!lineId || !fileId) {
            return;
        }
        this.state.uploading = true;
        this.state.phase = "processing";
        try {
            const result = await this.rpc("/dtsc_print_nesting/layout_tiff/delete_one", {
                line_id: lineId,
                file_id: fileId,
            });
            if (result && result.error) {
                this.notification.add(result.error, { type: "danger" });
                return;
            }
            this.state.files = (result && result.files) || [];
            this.state.fileCount = (result && result.file_count) || 0;
            await this._applyUploadResultToRecord({
                filename: (result && result.filename) || false,
                file_count: this.state.fileCount,
                preview: false,
                has_preview: false,
            });
            // 刪後再拉一次，保證預覽 URL 與首張同步
            await this._loadGallery(lineId);
            this.notification.add(_t("已刪除該圖"), { type: "success" });
        } catch (err) {
            console.error(err);
            this.notification.add(
                (err && err.data && err.data.message) || (err && err.message) || _t("刪除失敗"),
                { type: "danger" }
            );
        } finally {
            this.state.uploading = false;
            this.state.phase = "";
        }
    }

    async onClearClick(ev) {
        ev.stopPropagation();
        if (this.state.uploading || this.props.readonly) {
            return;
        }
        const lineId = this.props.record.resId;
        if (!lineId) {
            return;
        }
        this.state.uploading = true;
        this.state.phase = "processing";
        try {
            const result = await this.rpc("/dtsc_print_nesting/layout_tiff/clear", {
                line_id: lineId,
            });
            if (result && result.error) {
                this.notification.add(result.error, { type: "danger" });
                return;
            }
            this.state.files = [];
            this.state.fileCount = 0;
            await this._applyUploadResultToRecord({
                filename: false,
                file_count: 0,
                colorspace: false,
                preview: false,
                has_preview: false,
            });
            this.notification.add(_t("已清除全部圖檔"), { type: "success" });
        } catch (err) {
            console.error(err);
            this.notification.add(
                (err && err.data && err.data.message) || (err && err.message) || _t("清除失敗"),
                { type: "danger" }
            );
        } finally {
            this.state.uploading = false;
            this.state.phase = "";
        }
    }

    async _applyUploadResultToRecord(result) {
        const record = this.props.record;
        if (!record || !result) {
            return;
        }
        const patch = {};
        if ("filename" in result) {
            patch.layout_tiff_filename = result.filename || false;
        }
        if ("file_count" in result) {
            patch.layout_file_count = result.file_count || 0;
            this.state.fileCount = result.file_count || 0;
        }
        if (result.bleed_width) {
            patch.layout_bleed_width = result.bleed_width;
        }
        if (result.bleed_height) {
            patch.layout_bleed_height = result.bleed_height;
        }
        if ("colorspace" in result) {
            patch.layout_tiff_colorspace = result.colorspace || false;
        }
        if ("preview" in result || "has_preview" in result) {
            patch.layout_tiff_preview = result.preview || false;
        }
        if (Object.keys(patch).length) {
            try {
                await record.update(patch);
            } catch (e) {
                console.warn("layout patch record", e);
            }
        }
        try {
            if (typeof record.load === "function") {
                await record.load();
            } else if (record.model && record.model.root) {
                await record.model.root.load();
            }
        } catch (e) {
            console.warn("layout tiff reload after upload", e);
        }
    }
}

LayoutTiffUploadField.template = "dtsc_print_nesting.LayoutTiffUploadField";
LayoutTiffUploadField.props = {
    ...standardFieldProps,
};
LayoutTiffUploadField.supportedTypes = ["binary", "char"];

registry.category("fields").add("layout_tiff_upload", LayoutTiffUploadField);
