/**
 * ImagePlus Family Sampler — steps/cfg/sampler/scheduler/shift
 * follow the model family, mirroring the Family Loader.
 * Presets come from the backend (built-in table overridden by
 * imageplus_family_presets.json); manual changes are remembered
 * per family in node properties and mirrored to a hidden widget
 * so the backend can apply them on auto-switch.
 */

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "ImagePlusFamilySamplerNode";
const FIELDS = ["steps", "cfg", "sampler_name", "scheduler",
                "shift"];
const PRESET_KEYS = {
    steps: "steps",
    cfg: "cfg",
    sampler_name: "sampler",
    scheduler: "scheduler",
    shift: "shift",
};
const DETECT = [
    ["MiniMax H3", ["minimaxh3", "minimax"]],
    ["Qwen Image 2.1", ["qwen21", "qwenimage21"]],
    ["Krea 2", ["krea2"]],
    ["Z-Image", ["zimage"]],
    ["MOSS Image", ["moss"]],
    ["Ideogram 4", ["ideogram"]],
    ["Flux.2 Klein", ["flux2"]],
    ["Anima", ["anima"]],
    ["Qwen Image", ["qwenimage", "qwen"]],
    ["SDXL", ["sdxl", "stablediffusionxl"]],
    ["SD 1.5", ["sd15", "stablediffusionv1"]],
    ["Flux.1", ["flux"]],
    ["Wan", ["wan21", "wan22", "wan"]],
    ["Kandinsky", ["kandinsky"]],
    ["Ming", ["ming"]],
];
const FILTER_NAMES = {
    "Zimage": "Z-Image", "Qwen 2.1": "Qwen Image 2.1",
    "MOSS": "MOSS Image", "ideogram": "Ideogram 4",
    "Flux": "Flux.1",
};

app.registerExtension({
    name: "ImagePlus.FamilySampler",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_ID) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            if (onNodeCreated) onNodeCreated.apply(this, arguments);
            const node = this;
            const widget = (name) => (node.widgets || [])
                .find((w) => w.name === name);
            const familyWidget = widget("base_model");
            if (!familyWidget) return;

            node.properties = node.properties || {};
            const picks = () => {
                node.properties.imageplus_sampler_picks =
                    node.properties.imageplus_sampler_picks || {};
                return node.properties.imageplus_sampler_picks;
            };

            let currentFamily = familyWidget.value;
            const priorOnConfigure = node.onConfigure;
            node.onConfigure = function () {
                if (priorOnConfigure) {
                    priorOnConfigure.apply(this, arguments);
                }
                currentFamily = familyWidget.value;
                appliedFamily = currentFamily;
            };
            let applying = false;
            let appliedFamily = null;
            let applyToken = 0;

            const syncPicksJson = () => {};

            const remember = (family) => {
                if (!family || appliedFamily !== family) return;
                const saved = {};
                for (const field of FIELDS) {
                    const w = widget(field);
                    if (w) saved[field] = w.value;
                }
                picks()[family] = saved;
                syncPicksJson();
            };

            const applyFamily = async (family) => {
                const token = ++applyToken;
                appliedFamily = null;
                applying = true;
                try {
                    const saved = picks()[family];
                    let preset = null;
                    try {
                        const response = await api.fetchApi(
                            "/imageplus_family/resolve?base_model="
                            + encodeURIComponent(family));
                        if (response.ok) {
                            preset = (await response.json()).preset;
                        }
                    } catch (e) { /* keep fields as they are */ }
                    if (token !== applyToken) return;
                    for (const field of FIELDS) {
                        const w = widget(field);
                        if (!w) continue;
                        if (saved && saved[field] !== undefined) {
                            w.value = saved[field];
                        } else if (preset
                                && preset[PRESET_KEYS[field]]
                                    !== undefined) {
                            w.value = preset[PRESET_KEYS[field]];
                        }
                        if (w.callback) w.callback(w.value);
                    }
                    appliedFamily = family;
                    node.setDirtyCanvas(true, true);
                } finally {
                    if (token === applyToken) applying = false;
                }
            };

            for (const field of FIELDS) {
                const w = widget(field);
                if (!w) continue;
                const original = w.callback;
                w.callback = function (value) {
                    if (original) original.apply(this, arguments);
                    if (!applying) remember(currentFamily);
                };
            }

            const switchTo = (family) => {
                if (!family) return;
                if (family === familyWidget.value
                        && family === currentFamily) return;
                if (appliedFamily === null) {
                    appliedFamily = familyWidget.value;
                }
                remember(familyWidget.value);
                currentFamily = family;
                familyWidget.value = family;
                applyFamily(family);
            };

            const originalCallback = familyWidget.callback;
            familyWidget.callback = function (value) {
                if (originalCallback) {
                    originalCallback.apply(this, arguments);
                }
                switchTo(value);
            };

            const onExecuted = node.onExecuted;
            node.onExecuted = function (message) {
                if (onExecuted) onExecuted.apply(this, arguments);
                const data = message && message.imageplus_family;
                const family = Array.isArray(data) ? data[0] : null;
                if (family) switchTo(family);
            };

            // Live follow the linked Cycler, same as the loader.
            const norm = (t) => String(t || "").toLowerCase()
                .replace(/[^a-z0-9]/g, "");
            const followCycler = () => {
                const inputs = (node.inputs || [])
                    .filter((i) => i.name === "base_model_in");
                const input = inputs.find(
                    (i) => i.link != null) || inputs[0];
                if (!input || input.link == null) return;
                const link = app.graph
                    && app.graph.links[input.link];
                if (!link) return;
                const origin = app.graph.getNodeById(
                    link.origin_id);
                if (!origin || !origin.widgets) return;
                const ow = (name) => origin.widgets
                    .find((w) => w.name === name);
                const selected = ow("selected_models");
                const indexW = ow("model_index");
                if (!selected) return;
                const picked = [...new Set(
                    String(selected.value || "").split("\n")
                        .map((x) => x.trim())
                        .filter((x) => x && !x.startsWith("#")))];
                if (!picked.length) return;
                const index = Math.abs(
                    parseInt(indexW && indexW.value, 10) || 0)
                    % picked.length;
                // Folder segment wins: SD1.5\revAnimated
                // contains "anima" but is not an Anima model.
                const segments = String(picked[index])
                    .split(/[\\/]/).filter(Boolean);
                const haystacks = segments.length > 1
                    ? [norm(segments[0]), norm(picked[index])]
                    : [norm(picked[index])];
                let family = null;
                for (const haystack of haystacks) {
                    for (const [name, markers] of DETECT) {
                        if (markers.some(
                                (m) => haystack.includes(m))) {
                            family = name;
                            break;
                        }
                    }
                    if (family) break;
                }
                if (!family) {
                    const filter = ow("base_model");
                    const value = filter && filter.value;
                    if (value && value !== "Any") {
                        family = FILTER_NAMES[value] || value;
                    }
                }
                const opts = familyWidget.options
                    && familyWidget.options.values;
                if (family && Array.isArray(opts)
                        && opts.includes(family)) {
                    switchTo(family);
                }
            };
            node._imageplusSamplerFollowTimer =
                setInterval(followCycler, 700);
            const priorOnRemoved = node.onRemoved;
            node.onRemoved = function () {
                clearInterval(node._imageplusSamplerFollowTimer);
                if (priorOnRemoved) {
                    priorOnRemoved.apply(this, arguments);
                }
            };

            setTimeout(() => applyFamily(currentFamily), 0);
        };
    },
});
