/**
 * ImagePlus Family Loader — picking a model family fills in the
 * text encoder, CLIP type and VAE that belong to it.
 *
 * Resolved filenames are written into the widgets (not left on
 * "Auto") so the workflow records exactly what will load.
 * Overrides are remembered per family in node properties:
 * switch Krea 2 -> Z-Image -> back and your Krea picks return.
 */

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "ImagePlusFamilyLoaderNode";
const FIELDS = ["clip_name", "clip_name_2", "clip_type",
                "vae_name"];
const RESOLVED_KEYS = {
    clip_name: "clip",
    clip_name_2: "clip2",
    clip_type: "type",
    vae_name: "vae",
};

app.registerExtension({
    name: "ImagePlus.FamilyLoader",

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
            // Storage for remembered overrides, not a control.
            const picks = () => {
                node.properties.imageplus_family_picks_v2 =
                    node.properties.imageplus_family_picks_v2 || {};
                return node.properties.imageplus_family_picks_v2;
            };
            // Drop poisoned v1 picks and their backend mirror.
            if (node.properties.imageplus_family_picks) {
                delete node.properties.imageplus_family_picks;
            }

            let currentFamily = familyWidget.value;
            const priorOnConfigure = node.onConfigure;
            node.onConfigure = function () {
                if (priorOnConfigure) {
                    priorOnConfigure.apply(this, arguments);
                }
                currentFamily = familyWidget.value;
                appliedFamily = currentFamily;
                // Restored nodes show clip_name_2/vae_name_2
                // rows until the first apply; hide unused ones.
                setTimeout(() => refreshSecondRows(), 0);
            };
            let applying = false;
            // Which family's values the fields currently hold,
            // and a token so a slow resolve fetch for an earlier
            // switch can never overwrite a later family's fields.
            let appliedFamily = null;
            let applyToken = 0;

            // Mirror remembered picks into a widget so the
            // backend can use them when base_model_in auto-
            // switches to a family other than the dropdown's.
            const syncPicksJson = () => {};

            const remember = (family) => {
                // Never remember fields that belong to another
                // family (switch happened before its resolve
                // fetch landed) — that poisoned picks before.
                if (!family || appliedFamily !== family) return;
                const saved = {};
                for (const field of FIELDS) {
                    const w = widget(field);
                    if (w) saved[field] = w.value;
                }
                picks()[family] = saved;
                syncPicksJson();
            };

            // clip_name_2 / vae_name_2 only exist for families
            // that use them (Flux.1 and SDXL dual encoders,
            // MiniMax H3 audio VAE). Hide them the rest of the
            // time instead of showing permanent "None" rows.
            const setWidgetVisible = (name, visible) => {
                const w = widget(name);
                if (!w) return;
                // hidden alone; a computeSize override offsets
                // the input socket rendering in this frontend.
                w.hidden = !visible;
            };
            const refreshSecondRows = () => {
                const clip2 = widget("clip_name_2");
                setWidgetVisible("clip_name_2",
                    !!clip2 && clip2.value
                    && clip2.value !== "None");
                if (node.computeSize) {
                    node.setSize(node.computeSize());
                }
                node.setDirtyCanvas(true, true);
            };

            const applyFamily = async (family) => {
                const token = ++applyToken;
                appliedFamily = null;
                applying = true;
                try {
                const saved = picks()[family];
                let resolved = null;
                try {
                    const response = await api.fetchApi(
                        "/imageplus_family/resolve?base_model="
                        + encodeURIComponent(family));
                    if (response.ok) resolved = await response.json();
                } catch (e) { /* leave widgets as they are */ }
                // A newer switch superseded this one while the
                // fetch was in flight; its fields win, not ours.
                if (token !== applyToken) return;

                for (const field of FIELDS) {
                    const w = widget(field);
                    if (!w) continue;
                    if (saved && saved[field] !== undefined) {
                        w.value = saved[field];
                    } else if (resolved) {
                        const value = resolved[RESOLVED_KEYS[field]];
                        // Second encoder/VAE: None when the family
                        // has none, so dual loading stays off.
                        w.value = value
                            || (field.endsWith("_2") ? "None"
                                                     : "Auto");
                    }
                    if (w.callback) w.callback(w.value);
                }
                appliedFamily = family;
                refreshSecondRows();
                } finally {
                    if (token === applyToken) applying = false;
                }
            };

            // Manual override of any field is remembered for the
            // current family immediately, not only on switch.
            for (const field of FIELDS) {
                const w = widget(field);
                if (!w) continue;
                const original = w.callback;
                w.callback = function (value) {
                    if (original) original.apply(this, arguments);
                    if (!applying) {
                        remember(currentFamily);
                        refreshSecondRows();
                    }
                };
            }

            const originalCallback = familyWidget.callback;
            familyWidget.callback = function (value) {
                if (originalCallback) {
                    originalCallback.apply(this, arguments);
                }
                if (value === currentFamily) return;
                remember(currentFamily);
                currentFamily = value;
                applyFamily(value);
            };

            // Auto-switch is backend-driven; when it fires, move
            // the dropdown and fields to match what actually
            // loaded, so the node never displays a stale family.
            const onExecuted = node.onExecuted;
            node.onExecuted = function (message) {
                if (onExecuted) onExecuted.apply(this, arguments);
                const data = message
                    && message.imageplus_family;
                const family = Array.isArray(data) ? data[0] : null;
                if (family && family !== currentFamily) {
                    remember(currentFamily);
                    currentFamily = family;
                    familyWidget.value = family;
                    applyFamily(family);
                }
            };

            // Live follow: the backend auto-switch only fires at
            // Queue time, which leaves the dropdown showing the
            // previous family while you tick models in the
            // Cycler. Poll the linked Cycler's widgets, work out
            // which model is next, and follow its family in the
            // UI immediately. Backend remains authoritative.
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
            const norm = (t) => String(t || "").toLowerCase()
                .replace(/[^a-z0-9]/g, "");
            const KNOWN_FAMILIES = [
                "Krea 2", "Z-Image", "Qwen Image 2.1",
                "Qwen Image", "MOSS Image", "Ideogram 4",
                "Flux.2 Klein", "Flux.1", "Chroma",
                "MiniMax H3", "Anima", "Wan", "SDXL", "SD 1.5",
            ];
            const supported = () => {
                const opts = familyWidget.options
                    && familyWidget.options.values;
                // A restored node can carry a stale options list
                // (saved before a family was added); the backend
                // table is authoritative, so never let stale
                // options block a known family.
                const list = Array.isArray(opts) ? opts : [];
                return [...new Set([...list, ...KNOWN_FAMILIES])];
            };
            let lastFollowState = "";
            const followLog = (state) => {
                if (state !== lastFollowState) {
                    lastFollowState = state;
                    console.debug(
                        "[ImagePlus Family Loader] follow:",
                        state);
                }
            };
            const followCycler = () => {
                // Restored nodes can carry a duplicate
                // base_model_in (converted widget + optional
                // input); take the one that actually has a link.
                const inputs = (node.inputs || [])
                    .filter((i) => i.name === "base_model_in");
                const input = inputs.find(
                    (i) => i.link != null) || inputs[0];
                let origin = null;
                if (input && input.link != null) {
                    const link = app.graph
                        && app.graph.links[input.link];
                    if (link) {
                        origin = app.graph.getNodeById(
                            link.origin_id);
                    }
                }
                if (!origin) {
                    // Restored nodes can show a wire on
                    // base_model_in while node.inputs reports
                    // no link (slot reconstruction mismatch).
                    // If the graph has exactly one Cycler, it is
                    // unambiguously the one to follow.
                    const cyclers = (app.graph._nodes || [])
                        .filter((n) => n.type
                            === "ImagePlusModelCyclerNode"
                            || n.comfyClass
                            === "ImagePlusModelCyclerNode");
                    if (cyclers.length === 1) {
                        origin = cyclers[0];
                        followLog("no link in inputs "
                            + JSON.stringify((node.inputs || [])
                                .map((i) => [i.name, i.link]))
                            + "; following sole cycler");
                    } else {
                        followLog("no link on base_model_in, "
                            + cyclers.length + " cyclers");
                        return;
                    }
                }
                if (!origin || !origin.widgets
                        || !origin.widgets.some(
                            (w) => w.name === "selected_models")) {
                    // Fall back to any Cycler in the graph.
                    origin = (app.graph._nodes || []).find(
                        (n) => n.type
                            === "ImagePlusModelCyclerNode"
                            || n.comfyClass
                            === "ImagePlusModelCyclerNode");
                }
                if (!origin || !origin.widgets) {
                    followLog("cycler origin not found");
                    return;
                }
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
                if (!family) {
                    followLog("no family detected from "
                        + picked[index]);
                    return;
                }
                if (!supported().includes(family)) {
                    followLog("unsupported family " + family);
                    return;
                }
                followLog("detected " + family
                    + ", dropdown " + familyWidget.value
                    + ", current " + currentFamily);
                // Compare against the dropdown itself, not the
                // cached currentFamily, which can be stale after
                // a workflow restore.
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
            node._imageplusFamilyFollowTimer =
                setInterval(followCycler, 700);
            const priorOnRemoved = node.onRemoved;
            node.onRemoved = function () {
                clearInterval(node._imageplusFamilyFollowTimer);
                if (priorOnRemoved) {
                    priorOnRemoved.apply(this, arguments);
                }
            };

            // Fresh node: fill in the starting family's files so
            // what will load is visible before the first Queue.
            // A restored workflow keeps its saved widget values;
            // onConfigure runs after creation and overwrites them.
            setTimeout(() => {
                const clip = widget("clip_name");
                if (clip && clip.value === "Auto") {
                    applyFamily(currentFamily);
                }
            }, 0);
        };
    },
});
