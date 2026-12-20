/**
 * ImagePlus Save Image — info lines above the preview.
 * Helper information for viewing cycler config in large workflows.
 */

import { app } from "../../scripts/app.js";

const NODE_ID = "ImagePlusSaveImageNode";
const EXTENSION_NAME = "ImagePlus.SaveImage";

// Height of one info line, and the widget's vertical padding.
const LINE_HEIGHT = 18;
const PADDING = 8;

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
            const samplerLine = makeLine(false);
            root.appendChild(modelLine);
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

            // Keep the info lines after the preview widget so they
            // sit under the picture (and its size line).
            const moveAfterPreview = () => {
                const widgets = node.widgets || [];
                const at = widgets.indexOf(widget);
                if (at < 0) return;
                const previewAt = widgets.findIndex((w) =>
                    w && typeof w.name === "string"
                    && w.name.includes("image-preview"));
                const target = previewAt >= 0
                    ? previewAt
                    : widgets.length - 1;
                if (at !== target) {
                    widgets.splice(at, 1);
                    const insertAt = widgets.findIndex((w) =>
                        w && typeof w.name === "string"
                        && w.name.includes("image-preview"));
                    if (insertAt >= 0) {
                        widgets.splice(insertAt + 1, 0, widget);
                    } else {
                        widgets.push(widget);
                    }
                    node.setDirtyCanvas(true, true);
                }
            };

            node._imageplusSaveInfoUpdate = (info) => {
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

                modelLine.textContent = model;
                modelLine.title = model;
                modelLine.style.display = model ? "" : "none";
                samplerLine.textContent = samplerText;
                samplerLine.title = samplerText;
                samplerLine.style.display = samplerText ? "" : "none";

                const newCount = (model ? 1 : 0) + (samplerText ? 1 : 0);
                const oldHeight = infoHeight();
                lineCount = newCount;
                const heightDelta = infoHeight() - oldHeight;
                root.style.display = lineCount ? "flex" : "none";
                root.style.height = infoHeight() + "px";
                root.style.minHeight = infoHeight() + "px";

                moveAfterPreview();
                // The frontend adds the preview widget after
                // onExecuted returns; reorder again once it exists.
                setTimeout(moveAfterPreview, 0);
                if (typeof requestAnimationFrame === "function") {
                    requestAnimationFrame(moveAfterPreview);
                }

                // Grow or shrink the node by exactly the lines'
                // height, preserving whatever size the user set.
                if (heightDelta && node.size) {
                    node.setSize([
                        node.size[0],
                        Math.max(0, node.size[1] + heightDelta),
                    ]);
                }
                node.setDirtyCanvas(true, true);
            };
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
