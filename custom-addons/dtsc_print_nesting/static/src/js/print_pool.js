/** @odoo-module **/

import { Component, onWillStart, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";

export class PrintPoolAction extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.bufferFileInputRef = useRef("bufferFileInput");
        this.state = useState({
            loading: true,
            error: "",
            materials: [],
            materialFilter: "",
            selectedId: null, // material id | "buffer"
            layout: null,
            cutoffs: {}, // stripKey -> cutoff_mm
            archiving: false,
            locking: false,
            packingStrip: false,
            // 本捲材間距／邊距（可覆蓋系統預設）
            nestGapCm: 0.5,
            nestGapDiffFilmCm: 5,
            nestMarginCm: 0,
            nestParamsOverride: false,
            nestSaving: false,
            // 圖塊互動
            pinning: false,
            transforming: false,
            dragging: false,
            dragLabel: "",
            moveTargets: [],
            dragFromMaterialId: null,
            dragFromBuffer: false,
            dockHover: null,
            // 同捲拖移預覽
            repositioning: false,
            reposition: null, // {stripKey, pieceKey, x, y, w, h, guidesX, guidesY}
            // 緩衝池
            bufferPieces: [],
            bufferCount: 0,
            bufferUploadingKey: "",
            // 區分點擊釘選 vs 拖動
            _pressMoved: false,
        });
        this._dragPayload = null;
        this._bufferReplacePiece = null;
        this._ptr = null;
        this._onPtrMove = null;
        this._onPtrUp = null;
        onWillStart(() => this.reloadOverview(true));
    }

    get isBufferSelected() {
        return this.state.selectedId === "buffer";
    }

    /** 抽出 RPC / UserError 真實原因，避免只顯示「Odoo Server Error」。 */
    _rpcErrorMessage(err) {
        if (!err) {
            return "未知錯誤";
        }
        const data = err.data || err.exception || {};
        const candidates = [
            data.message,
            Array.isArray(data.arguments) ? data.arguments[0] : null,
            data.debug && typeof data.debug === "string"
                ? data.debug.split("\n").find((l) => l && !l.startsWith("Traceback"))
                : null,
            err.message,
            err.data && err.data.name,
        ];
        for (const c of candidates) {
            if (!c || typeof c !== "string") {
                continue;
            }
            const msg = c.trim();
            if (!msg) {
                continue;
            }
            if (/^odoo server error$/i.test(msg)) {
                continue;
            }
            if (/^rpc_error$/i.test(msg)) {
                continue;
            }
            return msg;
        }
        return err.message || String(err);
    }

    /**
     * @param {boolean} optimize  true=重新整理：清未釘選手動門幅並重算最優分配
     */
    async reloadOverview(optimize = true) {
        this.state.loading = true;
        this.state.error = "";
        try {
            const method = optimize ? "optimize_and_refresh" : "get_pool_overview";
            const data = await this.orm.call("dtsc.print.pool", method, []);
            this.state.materials = data.materials || [];
            this._applyBuffer(data);
            this.state.loading = false;
            if (this.state.selectedId === "buffer") {
                await this.selectBuffer();
            } else {
                const stillThere = this.state.materials.some((m) => m.id === this.state.selectedId);
                if (stillThere) {
                await this.selectMaterial(this.state.selectedId);
            } else if (this.state.materials.length) {
                await this.selectMaterial(this.state.materials[0].id);
                } else if (this.state.bufferCount) {
                    await this.selectBuffer();
            } else {
                this.state.layout = null;
                    this.state.selectedId = null;
                }
            }
        } catch (e) {
            this.state.loading = false;
            this.state.error = this._rpcErrorMessage(e);
        }
    }

    _applyBuffer(data) {
        this.state.bufferPieces = data.buffer_pieces || [];
        this.state.bufferCount = data.buffer_count || this.state.bufferPieces.length || 0;
    }

    async selectBuffer() {
        this.state.selectedId = "buffer";
        this.state.layout = null;
        this.state.loading = true;
        this.state.error = "";
        try {
            const data = await this.orm.call("dtsc.print.pool", "get_buffer_pieces", []);
            this._applyBuffer(data);
            this.state.loading = false;
        } catch (e) {
            this.state.loading = false;
            this.state.error = this._rpcErrorMessage(e);
        }
    }

    async selectMaterial(matId) {
        this.state.selectedId = matId;
        this.state.loading = true;
        this.state.error = "";
        try {
            const layout = await this.orm.call("dtsc.print.pool", "get_material_layout", [matId]);
            this._applyLayout(layout);
            this.state.loading = false;
        } catch (e) {
            this.state.loading = false;
            this.state.error = this._rpcErrorMessage(e);
            this.state.layout = null;
        }
    }

    _applyLayout(layout) {
        this.state.layout = layout;
        const cutoffs = {};
        for (const s of layout.strips || []) {
            // 整毫米顯示：向上取整，避免 481.161→481 把最後一塊踢出截斷範圍
            cutoffs[s.key] = Math.ceil(Number(s.default_cutoff_mm || s.used_mm || 0) - 1e-9);
        }
        this.state.cutoffs = cutoffs;
        const np = layout.nest_params || {};
        this.state.nestGapCm = Number(np.gap_cm ?? 0.5);
        this.state.nestGapDiffFilmCm = Number(np.gap_diff_film_cm ?? 5);
        this.state.nestMarginCm = Number(np.margin_cm || 0);
        this.state.nestParamsOverride = Boolean(np.override ?? np.margin_override);
    }

    onCutoffInput(stripKey, ev) {
        const val = parseFloat(ev.target.value);
        this.state.cutoffs[stripKey] = Number.isFinite(val) ? Math.round(val) : 0;
    }

    onMaterialFilterInput(ev) {
        this.state.materialFilter = (ev.target.value || "").trim();
    }

    clearMaterialFilter() {
        this.state.materialFilter = "";
    }

    filteredMaterials() {
        const q = (this.state.materialFilter || "").trim().toLowerCase();
        const list = this.state.materials || [];
        if (!q) {
            return list;
        }
        // 去掉空白／引號方便對 PVC51in、PVC-51 等模糊匹配
        const compact = q.replace(/[\s"'\[\]]+/g, "");
        return list.filter((m) => {
            const name = (m.name || "").toLowerCase();
            const code = (m.default_code || "").toLowerCase();
            const hay = `${name} ${code}`;
            const hayCompact = hay.replace(/[\s"'\[\]]+/g, "");
            return hay.includes(q) || hayCompact.includes(compact);
        });
    }

    onNestParamInput(field, ev) {
        const val = parseFloat(ev.target.value);
        this.state[field] = Number.isFinite(val) ? Math.max(val, 0) : 0;
    }

    async applyNestParams() {
        if (!this.state.selectedId) {
            return;
        }
        this.state.nestSaving = true;
        this.state.error = "";
        try {
            const layout = await this.orm.call("dtsc.print.pool", "set_material_nest_params", [
                this.state.selectedId,
                {
                    override: true,
                    gap_cm: this.state.nestGapCm,
                    gap_diff_film_cm: this.state.nestGapDiffFilmCm,
                    margin_cm: this.state.nestMarginCm,
                },
            ]);
            this._applyLayout(layout);
            this.notification.add("已套用本捲材間距並重排", { type: "success" });
        } catch (e) {
            this.state.error = this._rpcErrorMessage(e);
        } finally {
            this.state.nestSaving = false;
        }
    }

    async resetNestParams() {
        if (!this.state.selectedId) {
            return;
        }
        this.state.nestSaving = true;
        this.state.error = "";
        try {
            const layout = await this.orm.call("dtsc.print.pool", "set_material_nest_params", [
                this.state.selectedId,
                { override: false },
            ]);
            this._applyLayout(layout);
            this.notification.add("已恢復系統預設並重排", { type: "success" });
        } catch (e) {
            this.state.error = this._rpcErrorMessage(e);
        } finally {
            this.state.nestSaving = false;
        }
    }

    mmToM(mm) {
        return (Number(mm || 0) / 1000).toFixed(2);
    }

    _pct(printed, consumed) {
        if (!consumed || consumed <= 0) {
            return null;
        }
        return Math.round((1000 * printed) / consumed) / 10;
    }

    _area(p) {
        return Number(p.w || 0) * Number(p.h || 0);
    }

    /**
     * 整卷利用率：各已占用印刷單面積 + 截斷將印面積 / (門幅×已占用總長)
     * （各單利用率標在灰色／綠色區間上方，不重複「當前排版」）
     */
    stripRollUtil(strip) {
        const width = Number(strip.width_mm || 0);
        const cut = Number(this.state.cutoffs[strip.key] || 0);
        const yOff = Number(strip.y_offset_mm || 0);
        if (width <= 0) {
            return null;
        }
        let histArea = 0;
        let histEnd = 0;
        for (const p of strip.history_pieces || []) {
            histArea += this._area(p);
            histEnd = Math.max(histEnd, Number(p.y || 0) + Number(p.h || 0));
        }
        let pendingArea = 0;
        let freeUsed = 0;
        for (const p of strip.pieces || []) {
            freeUsed = Math.max(freeUsed, Number(p.y || 0) + Number(p.h || 0));
            if (cut > 0 && p.y + p.h <= cut + 0.001) {
                pendingArea += this._area(p);
            }
        }
        freeUsed = Math.max(freeUsed, Number(strip.used_mm || 0), 0);
        const occupied = Math.max(yOff, histEnd);
        const addLen = cut > 0 ? cut : freeUsed;
        const addArea = cut > 0 ? pendingArea : 0;
        const rollLen = occupied + addLen;
        if (rollLen <= 0 || histArea + addArea <= 0) {
            return null;
        }
        return {
            pct: this._pct(histArea + addArea, width * rollLen),
            printed: histArea + addArea,
            consumed: width * rollLen,
        };
    }

    materialRollUtil() {
        const layout = this.state.layout;
        if (!layout || !layout.strips) {
            return null;
        }
        let printed = 0;
        let consumed = 0;
        for (const strip of layout.strips) {
            const u = this.stripRollUtil(strip);
            if (u && u.consumed > 0) {
                printed += u.printed;
                consumed += u.consumed;
            }
        }
        if (consumed <= 0) {
            return null;
        }
        return { pct: this._pct(printed, consumed) };
    }

    utilClass(pct) {
        if (pct == null) {
            return "text-muted";
        }
        if (pct >= 70) {
            return "o_print_util high";
        }
        if (pct >= 45) {
            return "o_print_util mid";
        }
        return "o_print_util low";
    }

    formatUtil(u) {
        if (!u || u.pct == null) {
            return "—";
        }
        return `${u.pct}%`;
    }

    stripScale(strip) {
        // 橫軸=捲長；縱軸=門幅。兩軸用同一 px/mm，圖塊外觀比例才正確。
        // 總長 = 已占用(歷史) + 剩餘可排區；門幅方向加高以便看清小圖縮圖。
        const yOff = Number(strip.y_offset_mm || 0);
        const free = Math.max(strip.capacity_mm || 1, strip.used_mm || 1, 1);
        const totalLen = Math.max(yOff + free, 1);
        const widthMm = Math.max(strip.width_mm || 1, 1);
        const displayHeight = 320;
        const pxPerMm = displayHeight / widthMm;
        return {
            yOff,
            free,
            totalLen,
            displayHeight,
            pxPerMm,
            pxPerMmLen: pxPerMm,
            pxPerMmWidth: pxPerMm,
        };
    }

    pieceStyle(strip, piece, absolute = false) {
        const { pxPerMm, yOff } = this.stripScale(strip);
        const repo = this.state.reposition;
        let x = Number(piece.x || 0);
        let y = Number(piece.y || 0);
        let w = Number(piece.w || 0);
        let h = Number(piece.h || 0);
        if (
            !absolute &&
            repo &&
            repo.stripKey === strip.key &&
            repo.pieceKey === piece.key
        ) {
            x = Number(repo.x);
            y = Number(repo.y);
            w = Number(repo.w);
            h = Number(repo.h);
        }
        // 池內新塊座標相對剩餘區；歷史塊為捲上絕對 y
        const yAbs = absolute ? y : yOff + y;
        return `
            left: ${yAbs * pxPerMm}px;
            top: ${x * pxPerMm}px;
            width: ${h * pxPerMm}px;
            height: ${w * pxPerMm}px;
        `;
    }

    snapGuideStyles(strip) {
        const repo = this.state.reposition;
        if (!repo || repo.stripKey !== strip.key) {
            return [];
        }
        const { pxPerMm, yOff } = this.stripScale(strip);
        const out = [];
        for (const gx of repo.guidesX || []) {
            out.push({
                key: `gx-${gx}`,
                cls: "o_print_snap_guide x",
                style: `top: ${Number(gx) * pxPerMm}px;`,
            });
        }
        for (const gy of repo.guidesY || []) {
            out.push({
                key: `gy-${gy}`,
                cls: "o_print_snap_guide y",
                style: `left: ${(yOff + Number(gy)) * pxPerMm}px;`,
            });
        }
        return out;
    }

    historyDividerStyle(strip) {
        const { pxPerMm, yOff } = this.stripScale(strip);
        if (yOff <= 0) {
            return "display:none;";
        }
        return `left: ${yOff * pxPerMm}px;`;
    }

    /**
     * 已占用區上方：每張印刷單一個標籤 = 單號 + 該單利用率
     * 利用率 = 該單圖塊面積合計 / (門幅 × 該單占用長度跨度)
     */
    historyOrderBands(strip) {
        const hist = strip.history_pieces || [];
        const width = Number(strip.width_mm || 0);
        const map = {};
        for (const p of hist) {
            const name = p.order_name || p.label || "";
            if (!name) {
                continue;
            }
            const y0 = Number(p.y || 0);
            const y1 = y0 + Number(p.h || 0);
            if (!map[name]) {
                map[name] = { order_name: name, y0, y1, area: 0, kind: "history" };
            } else {
                map[name].y0 = Math.min(map[name].y0, y0);
                map[name].y1 = Math.max(map[name].y1, y1);
            }
            map[name].area += this._area(p);
        }
        return Object.values(map)
            .map((b) => {
                const span = Math.max(b.y1 - b.y0, 0);
                const pct = width > 0 && span > 0 ? this._pct(b.area, width * span) : null;
                return { ...b, pct, text: pct != null ? `${b.order_name} ${pct}%` : b.order_name };
            })
            .sort((a, b) => a.y0 - b.y0);
    }

    /**
     * 剩餘區上方：即將生成的這一批（紅線內綠塊）單號待定，標「待生成」+利用率
     */
    pendingOrderBand(strip) {
        const width = Number(strip.width_mm || 0);
        const cut = Number(this.state.cutoffs[strip.key] || 0);
        const yOff = Number(strip.y_offset_mm || 0);
        if (width <= 0 || cut <= 0) {
            return null;
        }
        let area = 0;
        let count = 0;
        let y0 = null;
        let y1 = null;
        for (const p of strip.pieces || []) {
            if (p.y + p.h <= cut + 0.001) {
                area += this._area(p);
                count += 1;
                const a0 = yOff + Number(p.y || 0);
                const a1 = a0 + Number(p.h || 0);
                y0 = y0 == null ? a0 : Math.min(y0, a0);
                y1 = y1 == null ? a1 : Math.max(y1, a1);
            }
        }
        if (count <= 0) {
            return null;
        }
        // 分母用截斷長度（與生成印刷單消耗一致）
        const pct = this._pct(area, width * cut);
        return {
            order_name: "待生成",
            kind: "pending",
            y0: yOff,
            y1: yOff + cut,
            pct,
            text: pct != null ? `待生成 ${pct}%` : "待生成",
        };
    }

    orderBands(strip) {
        const bands = this.historyOrderBands(strip);
        const pending = this.pendingOrderBand(strip);
        if (pending) {
            bands.push(pending);
        }
        return bands;
    }

    historyLabelsRowStyle(strip) {
        const { totalLen, pxPerMm } = this.stripScale(strip);
        return `width: ${totalLen * pxPerMm}px;`;
    }

    historyBandStyle(strip, band) {
        const { pxPerMm } = this.stripScale(strip);
        const w = Math.max((band.y1 - band.y0) * pxPerMm, 48);
        return `
            left: ${band.y0 * pxPerMm}px;
            width: ${w}px;
        `;
    }

    stripBoxStyle(strip) {
        const { totalLen, pxPerMm, displayHeight } = this.stripScale(strip);
        return `
            width: ${totalLen * pxPerMm}px;
            height: ${displayHeight}px;
        `;
    }

    cutoffLineStyle(strip) {
        const { pxPerMm, yOff } = this.stripScale(strip);
        const cut = this.state.cutoffs[strip.key] || 0;
        // 紅線在「剩餘可排區」內，需加上已占用偏移
        return `left: ${(yOff + cut) * pxPerMm}px;`;
    }

    isInCutoff(strip, piece) {
        const cut = this.state.cutoffs[strip.key] || 0;
        return piece.y + piece.h <= cut + 0.001;
    }

    pieceClass(strip, piece) {
        const parts = ["o_print_piece"];
        parts.push(this.isInCutoff(strip, piece) ? "locked" : "open");
        if (piece.pinned) {
            parts.push("pinned");
        }
        if (piece.preview_url) {
            parts.push("has-thumb");
        }
        if (piece.flip_h) {
            parts.push("flip-h");
        }
        if (
            (this.state.dragging || this.state.repositioning) &&
            this._dragPayload &&
            this._dragPayload.key === piece.key
        ) {
            parts.push("dragging");
        }
        if (
            this.state.reposition &&
            this.state.reposition.stripKey === strip.key &&
            this.state.reposition.pieceKey === piece.key
        ) {
            parts.push("repositioning");
        }
        return parts.join(" ");
    }

    pieceThumbStyle(piece) {
        // 條帶畫面：CSS width←h、height←w（捲長向右、門幅向下），
        // 等於相對「直立 TIFF 預覽」多轉了 90°。
        // 因此 rotation=90 時預覽剛好鋪滿；其他角度要再轉 (rot-90)。
        const rot = ((Number(piece.rotation) || (piece.rotated ? 90 : 0)) % 360 + 360) % 360;
        const cssRot = (rot - 90 + 360) % 360;
        const flip = piece.flip_h ? " scaleX(-1)" : "";

        if (cssRot === 0) {
            return piece.flip_h
                ? "object-fit:fill;transform:scaleX(-1);"
                : "object-fit:fill;";
        }
        if (cssRot === 180) {
            return `object-fit:fill;transform:rotate(180deg)${flip};`;
        }
        // 90 / 270：先按對邊尺寸鋪滿再旋轉，避免綠邊或裁切
        const boxW = Math.max(Number(piece.h) || 1, 1e-6);
        const boxH = Math.max(Number(piece.w) || 1, 1e-6);
        return [
            "inset:auto",
            "left:50%",
            "top:50%",
            `width:${(boxH / boxW) * 100}%`,
            `height:${(boxW / boxH) * 100}%`,
            "object-fit:fill",
            `transform:translate(-50%,-50%) rotate(${cssRot}deg)${flip}`,
        ].join(";");
    }

    /**
     * 工具列貼在圖塊上，但必須留在捲料條帶可視區內：
     * 靠左/上的圖 → 向右/下展開；靠右/下的圖 → 向左/上展開。
     */
    pieceToolsStyle(strip, piece) {
        const { pxPerMm, yOff, totalLen, displayHeight } = this.stripScale(strip);
        const leftPx = (yOff + Number(piece.y || 0)) * pxPerMm;
        const topPx = Number(piece.x || 0) * pxPerMm;
        const wPx = Number(piece.h || 0) * pxPerMm;
        const hPx = Number(piece.w || 0) * pxPerMm;
        const stripW = totalLen * pxPerMm;
        const stripH = displayHeight;
        const toolsW = 140;
        const toolsH = 36;

        const spaceRight = Math.max(stripW - (leftPx + Math.min(wPx, toolsW)), 0);
        const spaceLeft = leftPx;
        // 右側不夠放下整列按鈕時改貼右側往左長，否則預設貼左往右長（避免超出捲料左緣）
        const alignRight = spaceRight < 4 && spaceLeft + wPx >= toolsW;

        const spaceBelow = Math.max(stripH - (topPx + Math.min(hPx, toolsH)), 0);
        const spaceAbove = topPx;
        const alignBottom = spaceBelow < 4 && spaceAbove + hPx >= toolsH;

        const parts = [];
        if (alignRight) {
            parts.push("left:auto", "right:2px");
        } else {
            parts.push("left:2px", "right:auto");
        }
        if (alignBottom) {
            parts.push("top:auto", "bottom:2px");
        } else {
            parts.push("top:2px", "bottom:auto");
        }
        return parts.join(";");
    }

    async onPieceTransform(strip, piece, action, ev) {
        if (ev) {
            ev.preventDefault();
            ev.stopPropagation();
        }
        if (this.state.transforming || this.state.pinning || piece.makeinline_id == null) {
            return;
        }
        this.state.transforming = true;
        try {
            const occupied = (strip.pieces || [])
                .filter((p) => p.key !== piece.key)
                .map((p) => ({
                    key: p.key,
                    makeinline_id: p.makeinline_id,
                    piece_idx: p.piece_idx ?? p.line_qty_index ?? 0,
                    x: p.x,
                    y: p.y,
                    w: p.w,
                    h: p.h,
                    gap_group: p.gap_group || "",
                }));
            const res = await this.orm.call("dtsc.print.pool", "transform_pool_piece", [
                piece.makeinline_id,
                piece.piece_idx ?? piece.line_qty_index ?? 0,
                action,
                {
                    material_id: this.state.selectedId,
                    strip_key: strip.key,
                    lot_id: strip.lot_id || false,
                    x: piece.x,
                    y: piece.y,
                    w: piece.w,
                    h: piece.h,
                    rotated: !!piece.rotated,
                    rotation: piece.rotation || (piece.rotated ? 90 : 0),
                    flip_h: !!piece.flip_h,
                    gap_group: piece.gap_group || "",
                    capacity_mm: strip.capacity_mm,
                    occupied,
                },
            ]);
            if (res && res.layout) {
                this._applyLayout(res.layout);
            } else {
                await this.selectMaterial(this.state.selectedId);
            }
            const tip =
                action === "flip_h"
                    ? "已水平翻轉"
                    : action === "rotate_cw"
                      ? "已右轉 90°"
                      : "已左轉 90°";
            this.notification.add(tip, { type: "success" });
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        } finally {
            this.state.transforming = false;
        }
    }

    async onPiecePinToggle(strip, piece, ev) {
        if (ev) {
            ev.preventDefault();
            ev.stopPropagation();
        }
        if (this.state.pinning || this.state.transforming || piece.makeinline_id == null) {
            return;
        }
        this.state.pinning = true;
        try {
            const res = await this.orm.call("dtsc.print.pool", "toggle_piece_pin", [
                piece.makeinline_id,
                piece.piece_idx ?? piece.line_qty_index ?? 0,
                {
                    material_id: this.state.selectedId,
                    strip_key: strip.key,
                    lot_id: strip.lot_id || false,
                    x: piece.x,
                    y: piece.y,
                    w: piece.w,
                    h: piece.h,
                    rotated: !!piece.rotated,
                    rotation: piece.rotation || (piece.rotated ? 90 : 0),
                    flip_h: !!piece.flip_h,
                },
            ]);
            this.notification.add(
                res.pinned ? "已釘選位置，重排不會移動此塊" : "已解除釘選",
                { type: "success" }
            );
            await this.selectMaterial(this.state.selectedId);
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        } finally {
            this.state.pinning = false;
        }
    }

    pieceTitle(piece) {
        if (piece.history) {
            const bits = [];
            if (piece.order_name) {
                bits.push(`印刷單 ${piece.order_name}`);
            }
            if (piece.piece_label) {
                bits.push(piece.piece_label);
            }
            bits.push("已鎖定（不可改）");
            const w = Number(piece.w || 0).toFixed(1);
            const h = Number(piece.h || 0).toFixed(1);
            bits.push(`排版 ${w}*${h}`);
            return bits.join("\n");
        }
        const bits = [piece.label || ""];
        const w = Number(piece.w || 0).toFixed(1);
        const h = Number(piece.h || 0).toFixed(1);
        bits.push(`排版 ${w}*${h}`);
        const rot = Number(piece.rotation || (piece.rotated ? 90 : 0)) % 360;
        if (rot) {
            bits.push(`旋轉 ${rot}°`);
        }
        if (piece.flip_h) {
            bits.push("水平翻轉");
        }
        if (piece.pinned) {
            bits.push("已釘選（重排不會移動）");
        } else {
            bits.push("未釘選：右上角 🔒 可鎖定位置");
        }
        bits.push("拖移可同捲挪位（按圖間距吸附）；拖到頂部可改門幅／緩衝池；右上角可翻轉/旋轉/鎖定");
        return bits.join("\n");
    }

    // 點擊圖塊本身不再釘選（改走右上角鎖按鈕），避免誤鎖

    // ---- 同捲 pointer 拖移（吸附）+ 頂部停靠改門幅 ----
    _nestGapMm() {
        return Math.max(Number(this.state.nestGapCm || 0.5), 0) * 10;
    }

    _nestGapDiffMm() {
        return Math.max(Number(this.state.nestGapDiffFilmCm || 5), 0) * 10;
    }

    _nestMarginMm() {
        return Math.max(Number(this.state.nestMarginCm || 0), 0) * 10;
    }

    _gapFor(groupA, groupB) {
        const gap = this._nestGapMm();
        const gapDiff = this._nestGapDiffMm();
        if (gapDiff > gap && String(groupA || "") !== String(groupB || "")) {
            return gapDiff;
        }
        return gap;
    }

    _snapLocal(strip, piece, x, y) {
        const margin = this._nestMarginMm();
        const gapSelf = this._gapFor(piece.gap_group, piece.gap_group);
        const snapDist = Math.max(gapSelf * 0.6, 2);
        const rollW = Number(strip.width_mm || 0);
        const capacity = Number(strip.capacity_mm || 0);
        const w = Number(piece.w || 0);
        const h = Number(piece.h || 0);
        const demandGroup = piece.gap_group || "";
        const occupied = (strip.pieces || [])
            .filter((p) => p.key !== piece.key)
            .map((p) => [
                Number(p.x || 0),
                Number(p.y || 0),
                Number(p.w || 0),
                Number(p.h || 0),
                p.gap_group || "",
            ]);

        const xCands = new Set([margin, Math.max(rollW - margin - w, margin)]);
        const yCands = new Set([margin, Math.max(capacity - h, margin), 0]);
        for (const [ox, oy, ow, oh, og] of occupied) {
            const g = this._gapFor(demandGroup, og);
            xCands.add(ox + ow + g);
            xCands.add(ox - w - g);
            yCands.add(oy + oh + g);
            yCands.add(oy - h - g);
        }

        const nearest = (val, cands) => {
            let best = val;
            let guide = null;
            let bestD = snapDist + 1;
            for (const c of cands) {
                const d = Math.abs(Number(c) - val);
                if (d <= snapDist + 1e-9 && d < bestD) {
                    best = Number(c);
                    bestD = d;
                    guide = Number(c);
                }
            }
            return [best, guide];
        };

        let [sx, xGuide] = nearest(x, xCands);
        let [sy, yGuide] = nearest(y, yCands);
        const maxX = Math.max(rollW - margin - w, margin);
        const maxY = Math.max(capacity - h, margin);
        sx = Math.min(Math.max(sx, margin), maxX);
        sy = Math.min(Math.max(sy, margin), maxY);

        const collides = (cx, cy) => {
            for (const [ox, oy, ow, oh, og] of occupied) {
                const g = this._gapFor(demandGroup, og);
                const ok =
                    cx + w + g <= ox ||
                    ox + ow + g <= cx ||
                    cy + h + g <= oy ||
                    oy + oh + g <= cy;
                if (!ok) {
                    return true;
                }
            }
            return false;
        };

        if (collides(sx, sy)) {
            const pairs = [];
            for (const cx of xCands) {
                for (const cy of yCands) {
                    const nx = Number(cx);
                    const ny = Number(cy);
                    if (nx < margin - 1e-6 || ny < margin - 1e-6) {
                        continue;
                    }
                    if (nx > maxX + 1e-6 || ny > maxY + 1e-6) {
                        continue;
                    }
                    pairs.push([(nx - x) ** 2 + (ny - y) ** 2, nx, ny]);
                }
            }
            pairs.sort((a, b) => a[0] - b[0]);
            for (const [_d, nx, ny] of pairs) {
                if (!collides(nx, ny)) {
                    sx = nx;
                    sy = ny;
                    xGuide = nx;
                    yGuide = ny;
                    break;
                }
            }
        }

        return {
            x: sx,
            y: sy,
            guidesX: xGuide != null ? [xGuide] : [],
            guidesY: yGuide != null ? [yGuide] : [],
            colliding: collides(sx, sy),
        };
    }

    _clearPointerListeners() {
        if (this._onPtrMove) {
            window.removeEventListener("pointermove", this._onPtrMove);
        }
        if (this._onPtrUp) {
            window.removeEventListener("pointerup", this._onPtrUp);
            window.removeEventListener("pointercancel", this._onPtrUp);
        }
        this._onPtrMove = null;
        this._onPtrUp = null;
    }

    onPiecePointerDown(strip, piece, ev) {
        if (ev.button != null && ev.button !== 0) {
            return;
        }
        if (!piece.makeinline_id && piece.makeinline_id !== 0) {
            return;
        }
        if (this.state.pinning || this.state.transforming || this.state.locking) {
            return;
        }
        this.state._pressMoved = false;
        const box = ev.currentTarget && ev.currentTarget.closest
            ? ev.currentTarget.closest(".o_print_strip_box")
            : null;
        if (!box) {
            return;
        }
        const { pxPerMm, yOff } = this.stripScale(strip);
        const rect = box.getBoundingClientRect();
        const pieceLeft = (yOff + Number(piece.y || 0)) * pxPerMm;
        const pieceTop = Number(piece.x || 0) * pxPerMm;
        this._ptr = {
            strip,
            piece,
            box,
            startClientX: ev.clientX,
            startClientY: ev.clientY,
            grabOffLen: ev.clientX - rect.left - pieceLeft,
            grabOffCross: ev.clientY - rect.top - pieceTop,
        };
        this._onPtrMove = (e) => this.onPiecePointerMove(e);
        this._onPtrUp = (e) => this.onPiecePointerUp(e);
        window.addEventListener("pointermove", this._onPtrMove);
        window.addEventListener("pointerup", this._onPtrUp);
        window.addEventListener("pointercancel", this._onPtrUp);
        try {
            ev.currentTarget.setPointerCapture(ev.pointerId);
        } catch (_e) {
            // ignore
        }
        ev.preventDefault();
    }

    onPiecePointerMove(ev) {
        const ptr = this._ptr;
        if (!ptr) {
            return;
        }
        const dx = ev.clientX - ptr.startClientX;
        const dy = ev.clientY - ptr.startClientY;
        if (!this.state.repositioning) {
            if (Math.hypot(dx, dy) < 6) {
                return;
            }
            this.state._pressMoved = true;
            this.state.repositioning = true;
            const piece = ptr.piece;
            const strip = ptr.strip;
            const payload = {
                key: piece.key,
                makeinline_id: piece.makeinline_id,
                piece_idx: piece.piece_idx ?? piece.line_qty_index ?? 0,
                label: piece.label,
                from_material_id: this.state.selectedId,
                from_buffer: false,
                strip_key: strip.key,
                lot_id: strip.lot_id || false,
                x: piece.x,
                y: piece.y,
                w: piece.w,
                h: piece.h,
                rotated: piece.rotated,
                rotation: piece.rotation,
                flip_h: piece.flip_h,
                gap_group: piece.gap_group || "",
                pinned: !!piece.pinned,
            };
            this._dragPayload = payload;
            this.state.dragging = true;
            this.state.dragLabel = piece.label || "";
            this.state.dragFromMaterialId = this.state.selectedId;
            this.state.dragFromBuffer = false;
            this._loadMoveTargets(payload);
        }

        const strip = ptr.strip;
        const piece = ptr.piece;
        const rect = ptr.box.getBoundingClientRect();
        const { pxPerMm, yOff } = this.stripScale(strip);
        const yAbs = (ev.clientX - rect.left - ptr.grabOffLen) / pxPerMm;
        const xRaw = (ev.clientY - rect.top - ptr.grabOffCross) / pxPerMm;
        const yRaw = yAbs - yOff;
        const snapped = this._snapLocal(strip, piece, xRaw, yRaw);
        this.state.reposition = {
            stripKey: strip.key,
            pieceKey: piece.key,
            x: snapped.x,
            y: snapped.y,
            w: Number(piece.w || 0),
            h: Number(piece.h || 0),
            guidesX: snapped.guidesX,
            guidesY: snapped.guidesY,
            colliding: snapped.colliding,
        };

        // 頂部停靠區 hover（改門幅／緩衝池）
        const el = document.elementFromPoint(ev.clientX, ev.clientY);
        const dock = el && el.closest ? el.closest("[data-dock-kind]") : null;
        if (dock) {
            const kind = dock.getAttribute("data-dock-kind");
            if (kind === "buffer") {
                this.state.dockHover = "buffer";
            } else if (kind === "mat") {
                this.state.dockHover = `mat:${dock.getAttribute("data-dock-id")}`;
            } else {
                this.state.dockHover = null;
            }
        } else {
            this.state.dockHover = null;
        }
    }

    _patchPieceGeometry(stripKey, pieceKey, vals) {
        const layout = this.state.layout;
        if (!layout || !stripKey || !pieceKey) {
            return false;
        }
        for (const s of layout.strips || []) {
            if (s.key !== stripKey) {
                continue;
            }
            for (const p of s.pieces || []) {
                if (p.key === pieceKey) {
                    Object.assign(p, vals);
                    return true;
                }
            }
        }
        return false;
    }

    async onPiecePointerUp(ev) {
        const ptr = this._ptr;
        this._clearPointerListeners();
        this._ptr = null;
        const wasRepositioning = this.state.repositioning;
        const repo = this.state.reposition;
        const payload = this._dragPayload;
        const dockHover = this.state.dockHover;

        // 先收起拖拽 UI；同捲落點先樂觀寫入，避免松手回閃原位
        this.state.repositioning = false;
        this.state.dockHover = null;
        this.state.dragging = false;
        this.state.moveTargets = [];
        this.state.dragLabel = "";
        this.state.dragFromMaterialId = null;
        this.state.dragFromBuffer = false;

        if (!wasRepositioning || !payload || !ptr) {
            this.state.reposition = null;
            setTimeout(() => {
                this._dragPayload = null;
                this.state._pressMoved = false;
            }, 0);
            return;
        }

        try {
            if (dockHover === "buffer") {
                this.state.reposition = null;
                const res = await this.orm.call("dtsc.print.pool", "move_piece_to_buffer", [
                    payload.makeinline_id,
                    payload.piece_idx,
                    payload.from_material_id || false,
                ]);
                if (res.overview) {
                    this.state.materials = res.overview.materials || [];
                    this._applyBuffer(res.overview);
                } else {
                    this._applyBuffer(res);
                }
                this.notification.add("已移入緩衝池（暫不排版、不可轉印刷單）", { type: "success" });
                await this.reloadOverview(false);
                await this.selectBuffer();
            } else if (dockHover && String(dockHover).startsWith("mat:")) {
                this.state.reposition = null;
                const matId = parseInt(String(dockHover).slice(4), 10);
                const targetMat = (this.state.moveTargets || []).find((t) => t.id === matId) || {
                    id: matId,
                };
                const res = await this.orm.call("dtsc.print.pool", "move_piece_to_material", [
                    payload.makeinline_id,
                    payload.piece_idx,
                    matId,
                ]);
                if (res.overview) {
                    this.state.materials = res.overview.materials || [];
                    this._applyBuffer(res.overview);
                }
                this.notification.add(
                    `已移至 ${res.material_name || targetMat.name || matId}（未釘選；點重新整理會重算最優門幅）`,
                    { type: "success" }
                );
                await this.reloadOverview(false);
                if (matId) {
                    await this.selectMaterial(matId);
                }
            } else if (repo) {
                // 樂觀停在 B：先寫進 layout，再清 preview，存檔期間不會跳回 A
                this._patchPieceGeometry(ptr.strip.key, payload.key, {
                    x: repo.x,
                    y: repo.y,
                    w: repo.w,
                    h: repo.h,
                    pinned: true,
                });
                this.state.reposition = null;
                const occupied = (ptr.strip.pieces || [])
                    .filter((p) => p.key !== payload.key)
                    .map((p) => ({
                        key: p.key,
                        makeinline_id: p.makeinline_id,
                        piece_idx: p.piece_idx ?? p.line_qty_index ?? 0,
                        x: p.x,
                        y: p.y,
                        w: p.w,
                        h: p.h,
                        gap_group: p.gap_group || "",
                    }));
                const res = await this.orm.call("dtsc.print.pool", "relocate_piece_on_strip", [
                    payload.makeinline_id,
                    payload.piece_idx,
                    {
                        material_id: this.state.selectedId,
                        strip_key: ptr.strip.key,
                        lot_id: ptr.strip.lot_id || false,
                        x: repo.x,
                        y: repo.y,
                        w: repo.w,
                        h: repo.h,
                        rotation: payload.rotation,
                        rotated: payload.rotated,
                        flip_h: payload.flip_h,
                        gap_group: payload.gap_group || "",
                        width_mm: ptr.strip.width_mm,
                        capacity_mm: ptr.strip.capacity_mm,
                        occupied,
                    },
                ]);
                if (res.layout) {
                    this._applyLayout(res.layout);
                } else if (res.x != null && res.y != null) {
                    // 後端吸附微調時對齊最終座標
                    this._patchPieceGeometry(ptr.strip.key, payload.key, {
                        x: res.x,
                        y: res.y,
                        pinned: true,
                    });
                }
                this.notification.add("已挪位並釘選（按圖間距吸附）", { type: "success" });
            } else {
                this.state.reposition = null;
            }
        } catch (e) {
            this.state.reposition = null;
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
            if (this.state.selectedId && this.state.selectedId !== "buffer") {
                await this.selectMaterial(this.state.selectedId);
            }
        } finally {
            this._dragPayload = null;
            this.state._pressMoved = false;
        }
    }

    onPieceDragStart(strip, piece, ev) {
        // 緩衝池仍用 HTML5 拖放；捲上圖塊改走 pointer
        if (!piece.makeinline_id && piece.makeinline_id !== 0) {
            ev.preventDefault();
            return;
        }
        this.state._pressMoved = true;
        const fromBuffer = !!piece.from_buffer || this.state.selectedId === "buffer";
        const payload = {
            key: piece.key,
            makeinline_id: piece.makeinline_id,
            piece_idx: piece.piece_idx ?? piece.line_qty_index ?? 0,
            label: piece.label,
            from_material_id: fromBuffer
                ? piece.from_material_id || false
                : this.state.selectedId,
            from_buffer: fromBuffer,
            strip_key: strip ? strip.key : false,
            lot_id: strip ? strip.lot_id || false : false,
            x: piece.x,
            y: piece.y,
            w: piece.w || piece.bleed_w_mm,
            h: piece.h || piece.bleed_h_mm,
            rotated: piece.rotated,
            pinned: !!piece.pinned,
        };
        this._dragPayload = payload;
        try {
            ev.dataTransfer.effectAllowed = "move";
            ev.dataTransfer.setData("text/plain", piece.key);
        } catch (_e) {
            // ignore
        }
        this.state.dragging = true;
        this.state.dragLabel = piece.label || "";
        this.state.dragFromMaterialId = fromBuffer ? null : this.state.selectedId;
        this.state.dragFromBuffer = fromBuffer;
        this._loadMoveTargets(payload);
    }

    onBufferPieceDragStart(piece, ev) {
        this.onPieceDragStart(null, { ...piece, from_buffer: true }, ev);
    }

    async _loadMoveTargets(payload) {
        try {
            const res = await this.orm.call("dtsc.print.pool", "get_piece_move_targets", [
                payload.makeinline_id,
                payload.piece_idx,
                payload.from_material_id || false,
            ]);
            if (!this.state.dragging) {
                return;
            }
            this.state.moveTargets = res.targets || [];
            if (res.label) {
                this.state.dragLabel = res.label;
            }
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "warning" });
            this.state.moveTargets = [];
        }
    }

    onPieceDragEnd() {
        this.state.dragging = false;
        this.state.moveTargets = [];
        this.state.dragLabel = "";
        this.state.dragFromMaterialId = null;
        this.state.dragFromBuffer = false;
        // 稍後清 payload，讓 click 能判斷是否剛拖過
        setTimeout(() => {
            this._dragPayload = null;
            this.state._pressMoved = false;
        }, 0);
    }

    onDockDragOver(ev) {
        ev.preventDefault();
        try {
            ev.dataTransfer.dropEffect = "move";
        } catch (_e) {
            // ignore
        }
    }

    async onDockDrop(targetMat, ev) {
        ev.preventDefault();
        const payload = this._dragPayload;
        this.state.dragging = false;
        this.state.moveTargets = [];
        this.state.dragFromBuffer = false;
        if (!payload || !targetMat) {
            return;
        }
        try {
            const method = payload.from_buffer ? "restore_piece_from_buffer" : "move_piece_to_material";
            const res = await this.orm.call("dtsc.print.pool", method, [
                payload.makeinline_id,
                payload.piece_idx,
                targetMat.id,
            ]);
            if (res.overview) {
                this.state.materials = res.overview.materials || [];
                this._applyBuffer(res.overview);
            }
            this.notification.add(
                payload.from_buffer
                    ? `已從緩衝池移回 ${res.material_name}`
                    : `已移至 ${res.material_name}（未釘選；點重新整理會重算最優門幅）`,
                { type: "success" }
            );
            this._dragPayload = null;
            await this.reloadOverview(false);
            if (targetMat.id) {
                await this.selectMaterial(targetMat.id);
            }
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        }
    }

    async onBufferDockDrop(ev) {
        ev.preventDefault();
        const payload = this._dragPayload;
        this.state.dragging = false;
        this.state.moveTargets = [];
        if (!payload || payload.from_buffer) {
            return;
        }
        try {
            const res = await this.orm.call("dtsc.print.pool", "move_piece_to_buffer", [
                payload.makeinline_id,
                payload.piece_idx,
                payload.from_material_id || false,
            ]);
            if (res.overview) {
                this.state.materials = res.overview.materials || [];
                this._applyBuffer(res.overview);
            } else {
                this._applyBuffer(res);
            }
            this.notification.add("已移入緩衝池（暫不排版、不可轉印刷單）", { type: "success" });
            this._dragPayload = null;
            await this.reloadOverview(false);
            await this.selectBuffer();
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        }
    }

    async restoreBufferPiece(piece, matId) {
        if (!piece) {
            return;
        }
        try {
            const res = await this.orm.call("dtsc.print.pool", "restore_piece_from_buffer", [
                piece.makeinline_id,
                piece.piece_idx,
                matId || piece.from_material_id || false,
            ]);
            this.notification.add(`已移回 ${res.material_name}`, { type: "success" });
            await this.reloadOverview(false);
            if (res.material_id) {
                await this.selectMaterial(res.material_id);
            }
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        }
    }

    onBufferReplaceClick(piece, ev) {
        if (ev) {
            ev.preventDefault();
            ev.stopPropagation();
        }
        if (!piece || !piece.checkout_line_id || this.state.bufferUploadingKey) {
            if (piece && !piece.checkout_line_id) {
                this.notification.add("此項次沒有對應大圖訂單行，無法更換圖片。", { type: "warning" });
            }
            return;
        }
        this._bufferReplacePiece = piece;
        const input = this.bufferFileInputRef.el;
        if (input) {
            input.value = "";
            input.click();
        }
    }

    _postBufferUpload(url, formData) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open("POST", url);
            xhr.responseType = "text";
            xhr.onload = () => {
                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve(xhr.responseText);
                } else {
                    reject(new Error(`上傳失敗（HTTP ${xhr.status}）`));
                }
            };
            xhr.onerror = () => reject(new Error("網路上傳失敗"));
            xhr.onabort = () => reject(new Error("上傳已取消"));
            xhr.send(formData);
        });
    }

    async onBufferFileChange(ev) {
        const file = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        const piece = this._bufferReplacePiece;
        this._bufferReplacePiece = null;
        if (!file || !piece || !piece.checkout_line_id) {
            return;
        }
        const lower = (file.name || "").toLowerCase();
        const allowed = [".tif", ".tiff", ".jpg", ".jpeg", ".png", ".pdf", ".ai"];
        if (!allowed.some((ext) => lower.endsWith(ext))) {
            this.notification.add("僅允許上傳 TIFF／PDF／AI／JPG／PNG", { type: "danger" });
            return;
        }
        const maxSize = Math.max(session.max_file_upload_size || 0, 512 * 1024 * 1024);
        if (file.size > maxSize) {
            this.notification.add("檔案超過上傳大小上限。", { type: "danger" });
            return;
        }
        this.state.bufferUploadingKey = piece.key;
        try {
            const formData = new FormData();
            formData.append("csrf_token", odoo.csrf_token);
            formData.append("line_id", String(piece.checkout_line_id));
            formData.append("ufile", file, file.name);
            const raw = await this._postBufferUpload(
                "/dtsc_print_nesting/layout_tiff/upload",
                formData
            );
            const result = JSON.parse(raw);
            if (result.error) {
                this.notification.add(result.error, { type: "danger" });
                return;
            }
            const note = result.convert_note ? `（${result.convert_note}）` : "";
            if (result.has_preview === false) {
                this.notification.add(
                    "圖檔已替換大圖訂單，但預覽產生失敗，請回大圖訂單檢查。" + note,
                    { type: "warning" }
                );
            } else {
                this.notification.add("已更換圖片並更新預覽" + note, { type: "success" });
            }
            // 重新讀緩衝池（預覽 URL / 出血尺寸會變）
            await this.selectBuffer();
        } catch (err) {
            this.notification.add(this._rpcErrorMessage(err) || "上傳失敗", { type: "danger" });
        } finally {
            this.state.bufferUploadingKey = "";
        }
    }

    async onPieceClick(strip, piece, ev) {
        // 點擊圖塊不再自動釘選；鎖定請用右上角 🔒
        if (this.state._pressMoved) {
            return;
        }
        ev.stopPropagation();
    }

    async archiveStripLot(strip) {
        if (!strip || !strip.lot_id || !this.state.selectedId) {
            return;
        }
        if (!window.confirm(`確定材料耗盡並歸檔捲料「${strip.lot_name || strip.lot_id}」？\n殘量將依扣料表「材料耗盡」清掉，且不再出現在印刷池。`)) {
            return;
        }
        this.state.archiving = true;
        try {
            const res = await this.orm.call("dtsc.print.pool", "archive_strip_lot", [
                this.state.selectedId,
                strip.lot_id,
            ]);
            this.notification.add(`已歸檔 ${res.lot_name || ""}`, { type: "success" });
            if (res.layout) {
                this._applyLayout(res.layout);
            } else {
                await this.selectMaterial(this.state.selectedId);
            }
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        } finally {
            this.state.archiving = false;
        }
    }

    async packToStrip(strip) {
        if (!strip || !this.state.selectedId) {
            return;
        }
        if (!window.confirm(`確定把本材料待排圖塊全部改排到「${strip.lot_name || strip.label}」？`)) {
            return;
        }
        this.state.packingStrip = true;
        try {
            const res = await this.orm.call("dtsc.print.pool", "pack_all_pending_to_strip", [
                this.state.selectedId,
                strip.key,
            ]);
            if (res && res.layout) {
                this._applyLayout(res.layout);
            } else {
                await this.selectMaterial(this.state.selectedId);
            }
            const tip =
                res && res.unplaced
                    ? `已排到此捲 ${res.placed || 0} 塊，尚有 ${res.unplaced} 塊放不下`
                    : `已排到此捲 ${res.placed || 0} 塊`;
            this.notification.add(tip, { type: res && res.unplaced ? "warning" : "success" });
        } catch (e) {
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        } finally {
            this.state.packingStrip = false;
        }
    }

    async lockStrip(strip, printOutputMode = "single") {
        if (!strip || !this.state.selectedId || !this.state.layout) {
            return;
        }
        if (strip.packable === false) {
            this.notification.add("此捲不可排版／生成印刷單", { type: "warning" });
            return;
        }
        const cutoff = Number(this.state.cutoffs[strip.key] || 0);
        if (!(cutoff > 0)) {
            this.notification.add("請先設定此捲的截斷位置（mm）", { type: "warning" });
            return;
        }
        const mode = printOutputMode === "multi" ? "multi" : "single";
        const modeLabel = mode === "multi" ? "多面PDF" : "單面TIFF";
        const label = strip.lot_name || strip.label || strip.key;
        if (
            !window.confirm(
                `只對「${label}」生成「${modeLabel}」印刷單？（其他捲不受影響）\n` +
                    (mode === "multi"
                        ? "多面：各圖源 PDF 遍數須一致；成稿為 ABC1／ABC2／ABC3 結構的 PDF。"
                        : "單面：合成排版 TIFF 供下載印刷。")
            )
        ) {
            return;
        }
        this.state.locking = true;
        try {
            const res = await this.orm.call("dtsc.print.pool", "lock_cutoff_to_print_order", [
                this.state.selectedId,
                [{ key: strip.key, cutoff_mm: cutoff }],
                mode,
            ]);
            let fileHint = "";
            if (mode === "multi") {
                fileHint =
                    res.pdf_ok === false
                        ? "（排版 PDF 合成失敗，可在印刷單上重新合成）"
                        : `（已附 ${res.print_pass_count || "?"} 遍排版 PDF）`;
            } else {
                fileHint =
                    res.tiff_ok === false
                        ? "（排版 TIFF 合成失敗，可在印刷單捲料上「重新合成」）"
                        : "（已附排版 TIFF）";
            }
            this.notification.add(
                `「${label}」已鎖定 ${res.piece_count} 塊，印刷單 ${res.order_name}${fileHint}`,
                { type: "success" }
            );
            this.state.locking = false;
            if (res.action) {
                await this.action.doAction(res.action);
            } else {
                try {
                    await this.reloadOverview(false);
                } catch (_e) {
                    // ignore
                }
            }
        } catch (e) {
            this.state.locking = false;
            this.notification.add(this._rpcErrorMessage(e), { type: "danger" });
        }
    }
}

PrintPoolAction.template = "dtsc_print_nesting.PrintPoolAction";

registry.category("actions").add("dtsc_print_pool", PrintPoolAction);
