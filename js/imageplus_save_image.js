/**
 * ImagePlus Save Image — info lines above the preview.
 * Helper information for viewing cycler config in large workflows.
 */

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "ImagePlusSaveImageNode";
const EXTENSION_NAME = "ImagePlus.SaveImage";

// Height of one info line, and the widget's vertical padding.
const LINE_HEIGHT = 18;
const PADDING = 8;

// Bold label, plain value — labels stand out for quick recognition
// when the LoRA stack gets large.
function setLabeled(line, parts) {
    line.textContent = "";
    for (const [text, bold] of parts) {
        if (bold) {
            const span = document.createElement("span");
            span.style.fontWeight = "700";
            span.textContent = text;
            line.appendChild(span);
        } else {
            line.appendChild(document.createTextNode(text));
        }
    }
}

function makeLine(bold) {
    const line = document.createElement("div");
    line.style.cssText = [
        "font-size:12px",
        "line-height:" + LINE_HEIGHT + "px",
        "height:" + LINE_HEIGHT + "px",
        "flex:0 0 auto",
        "white-space:nowrap",
        "overflow:hidden",
        "text-overflow:ellipsis",
        bold ? "font-weight:600" : "opacity:0.85",
    ].join(";");
    return line;
}

app.registerExtension({
    name: EXTENSION_NAME,

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_ID) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            if (onNodeCreated) onNodeCreated.apply(this, arguments);
            const node = this;

            const root = document.createElement("div");
            root.style.cssText = [
                "display:none",
                "flex-direction:column",
                "padding:4px 6px",
                "box-sizing:border-box",
                "overflow:hidden",
            ].join(";");
            root.style.display = "none";

            const modelLine = makeLine(true);
            const loraBox = document.createElement("div");
            loraBox.style.cssText = [
                "display:none",
                "flex-direction:column",
                "flex:0 0 auto",
            ].join(";");
            loraBox.style.display = "none";
            const samplerLine = makeLine(false);
            root.appendChild(modelLine);
            root.appendChild(loraBox);
            root.appendChild(samplerLine);

            let lineCount = 0;
            const infoHeight = () =>
                lineCount ? lineCount * LINE_HEIGHT + PADDING : 0;

            // Height options are declared up front and read live:
            // setting them after creation left the row locked at
            // the hidden height, squeezing both lines into one.
            const widget = node.addDOMWidget(
                "imageplus_save_info", "save_info", root, {
                    serialize: false,
                    onDraw: () => {},
                    getMinHeight: infoHeight,
                    getMaxHeight: infoHeight,
                });
            widget.computeSize = (width) => [width, infoHeight()];

            // Keep the info lines above the preview widget, right
            // under the filename prefix where they read first.
            const moveBeforePreview = () => {
                const widgets = node.widgets || [];
                const at = widgets.indexOf(widget);
                if (at < 0) return;
                const previewAt = widgets.findIndex((w) =>
                    w && typeof w.name === "string"
                    && w.name.includes("image-preview"));
                if (previewAt < 0 || at === previewAt - 1) return;
                widgets.splice(at, 1);
                const insertAt = widgets.findIndex((w) =>
                    w && typeof w.name === "string"
                    && w.name.includes("image-preview"));
                widgets.splice(insertAt, 0, widget);
                node.setDirtyCanvas(true, true);
            };

            node._imageplusSaveInfoUpdate = (info, restore = false) => {
                const model = info && info.model ? String(info.model) : "";
                const sampler = info && info.sampler
                    ? String(info.sampler) : "";
                const scheduler = info && info.scheduler
                    ? String(info.scheduler) : "";
                const samplerText = sampler && scheduler
                    ? `Sampler: ${sampler} · Scheduler: ${scheduler}`
                    : sampler
                        ? `Sampler: ${sampler}`
                        : scheduler
                            ? `Scheduler: ${scheduler}`
                            : "";

                const loras = info && Array.isArray(info.loras)
                    ? info.loras.filter((l) => l && l.name)
                    : [];

                modelLine.textContent = model;
                modelLine.title = model;
                modelLine.style.display = model ? "" : "none";

                // One line per LoRA, stacked. Folder structure and
                // the file extension are trimmed for readability;
                // the full name stays in the hover title.
                while (loraBox.firstChild) {
                    loraBox.removeChild(loraBox.firstChild);
                }
                loras.forEach((l, i) => {
                    const short = String(l.name)
                        .split(/[\\/]/).pop()
                        .replace(/\.safetensors$/i, "");
                    const strength = typeof l.strength === "number"
                        ? ` (${parseFloat(l.strength.toFixed(2))})`
                        : "";
                    const line = makeLine(false);
                    if (i === 0) {
                        setLabeled(line, [["LoRA:", true],
                                          [" " + short + strength, false]]);
                    } else {
                        line.textContent = "      " + short + strength;
                    }
                    line.title = String(l.name) + strength;
                    loraBox.appendChild(line);
                });
                loraBox.style.display = loras.length ? "flex" : "none";
                const samplerParts = [];
                if (sampler) {
                    samplerParts.push(["Sampler:", true],
                                      [" " + sampler, false]);
                }
                if (scheduler) {
                    if (sampler) samplerParts.push([" · ", false]);
                    samplerParts.push(["Scheduler:", true],
                                      [" " + scheduler, false]);
                }
                setLabeled(samplerLine, samplerParts);
                samplerLine.title = samplerText;
                samplerLine.style.display = samplerText ? "" : "none";

                const newCount = (model ? 1 : 0) + loras.length
                    + (samplerText ? 1 : 0);
                const oldHeight = infoHeight();
                lineCount = newCount;
                const heightDelta = infoHeight() - oldHeight;
                root.style.display = lineCount ? "flex" : "none";
                root.style.height = infoHeight() + "px";
                root.style.minHeight = infoHeight() + "px";

                moveBeforePreview();
                // The frontend adds the preview widget after
                // onExecuted returns; reorder again once it exists.
                setTimeout(moveBeforePreview, 0);
                if (typeof requestAnimationFrame === "function") {
                    requestAnimationFrame(moveBeforePreview);
                }

                // Persist the info with the workflow so the lines
                // survive tab switches and reloads; the DOM widget
                // alone is rebuilt empty.
                node.properties = node.properties || {};
                if (lineCount) {
                    node.properties.imageplus_save_info = info;
                } else {
                    delete node.properties.imageplus_save_info;
                }

                // Grow or shrink the node by exactly the lines'
                // height, preserving whatever size the user set.
                // Restoring skips this: the saved node size already
                // includes the lines.
                if (!restore && heightDelta && node.size) {
                    node.setSize([
                        node.size[0],
                        Math.max(0, node.size[1] + heightDelta),
                    ]);
                }
                node.setDirtyCanvas(true, true);
            };

            // The executed message only reaches the active graph.
            // Queue, switch tabs, come back: preview is new, info
            // lines are the previous image's. The backend records
            // info by saved filename, so re-fetch for whatever
            // image the preview is showing whenever that changes.
            let lastPreviewKey = null;
            let fetchingInfo = false;

            const previewImageRef = () => {
                const candidates = [];
                if (Array.isArray(node.imgs)) {
                    const at = typeof node.imageIndex === "number"
                        ? node.imageIndex : node.imgs.length - 1;
                    candidates.push(node.imgs[at],
                                    node.imgs[node.imgs.length - 1]);
                }
                if (Array.isArray(node.images)) {
                    candidates.push(node.images[node.images.length - 1]);
                }
                const preview = (node.widgets || []).find((w) =>
                    w && typeof w.name === "string"
                    && w.name.includes("image-preview"));
                if (preview) {
                    candidates.push(preview.value);
                    const imgs = preview.options
                        && preview.options.images;
                    if (Array.isArray(imgs)) {
                        candidates.push(imgs[imgs.length - 1]);
                    }
                }
                for (const candidate of candidates) {
                    if (!candidate) continue;
                    if (typeof candidate === "object"
                            && candidate.filename) {
                        return {
                            filename: String(candidate.filename),
                            subfolder: String(
                                candidate.subfolder || ""),
                        };
                    }
                    const src = typeof candidate === "string"
                        ? candidate : candidate.src;
                    if (!src) continue;
                    try {
                        const url = new URL(src, window.location.href);
                        const filename =
                            url.searchParams.get("filename");
                        if (filename) {
                            return {
                                filename,
                                subfolder: url.searchParams
                                    .get("subfolder") || "",
                            };
                        }
                    } catch (e) { /* not a URL we can read */ }
                }
                return null;
            };

            node._imageplusSaveInfoRefresh = async () => {
                if (fetchingInfo) return;
                const ref = previewImageRef();
                if (!ref) return;
                const key = ref.subfolder + "/" + ref.filename;
                if (key === lastPreviewKey) return;
                fetchingInfo = true;
                try {
                    const query = new URLSearchParams(ref);
                    const response = await api.fetchApi(
                        "/imageplus_save_info?" + query.toString());
                    if (!response.ok) return;
                    const data = await response.json();
                    if (data && data.info) {
                        lastPreviewKey = key;
                        node._imageplusSaveInfoUpdate(data.info, true);
                    }
                    // No info recorded (older image, server
                    // restart): leave the restored lines alone and
                    // do not mark the key, so a later save of this
                    // filename can still be picked up.
                } catch (e) { /* backend route unavailable */ }
                finally {
                    fetchingInfo = false;
                }
            };

            // Tab switches do not reliably fire a node callback,
            // so poll the preview identity cheaply and also check
            // when the page regains focus/visibility.
            node._imageplusSaveInfoTimer = setInterval(() => {
                if (!document.hidden) {
                    node._imageplusSaveInfoRefresh();
                }
            }, 2000);
            const onVisible = () => {
                if (!document.hidden) {
                    node._imageplusSaveInfoRefresh();
                }
            };
            document.addEventListener("visibilitychange", onVisible);
            window.addEventListener("focus", onVisible);
            const onRemoved = node.onRemoved;
            node.onRemoved = function () {
                clearInterval(node._imageplusSaveInfoTimer);
                document.removeEventListener(
                    "visibilitychange", onVisible);
                window.removeEventListener("focus", onVisible);
                if (onRemoved) onRemoved.apply(this, arguments);
            };
        };

        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            if (onConfigure) onConfigure.apply(this, arguments);
            const info = this.properties
                && this.properties.imageplus_save_info;
            if (info
                    && typeof this._imageplusSaveInfoUpdate === "function") {
                this._imageplusSaveInfoUpdate(info, true);
            }
            if (typeof this._imageplusSaveInfoRefresh === "function") {
                setTimeout(() => this._imageplusSaveInfoRefresh(), 0);
            }
        };

        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            if (onExecuted) onExecuted.apply(this, arguments);
            if (typeof this._imageplusSaveInfoUpdate === "function") {
                const info = message
                    && Array.isArray(message.imageplus_save_info)
                    ? message.imageplus_save_info[0]
                    : null;
                this._imageplusSaveInfoUpdate(info);
            }
        };
    },
});
