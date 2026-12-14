/**
 * ImagePlus Model Cycler — JS checkbox list.
 *
 * Registers the frontend extension for the ImagePlusModelCyclerNode
 * (Python side: imageplus_model_cycler.py). Adds a DOM widget with a
 * search box, Refresh / All / None / Checked buttons and a scrollable
 * checkbox list of the models ComfyUI can see in the selected model
 * type.
 *
 * The checkboxes write into the node's real `selected_models` STRING
 * widget (one filename per line, in backend list order), which is
 * hidden, not removed — so the selection is saved with the workflow,
 * and hand-typing the list still works if this extension fails to
 * load. Checking selects models; it does not reorder them. There is
 * no drag-to-reorder.
 *
 * In fixed mode only one model may be selected: checking a model
 * moves the single check to it, so the selection alternates
 * instead of accumulating.
 *
 * The list is re-fetched after the workflow's saved values are
 * restored, and a fetch superseded by a newer one aborts before it
 * can touch any widget, so switching workflows cannot overwrite
 * the saved settings with the widget defaults. An empty list never
 * overwrites a saved selection.
 */

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "ImagePlusModelCyclerNode";
const ROUTE = "/imageplus_model_cycler/models";
const EXTENSION_NAME = "ImagePlus.ModelCycler";

function findWidget(node, name) {
    return (node.widgets || []).find((w) => w && w.name === name) || null;
}

// The control-after-generate dropdown on model_index: a combo whose
// options include "increment" and "fixed". (model_type / base_model
// combos never contain those values, so this cannot match them.)
function findControlWidget(node) {
    return (node.widgets || []).find((w) => {
        if (!w || w.type !== "combo") return false;
        const values = (w.options && Array.isArray(w.options.values))
            ? w.options.values
            : w.options;
        return Array.isArray(values)
            && values.includes("increment")
            && values.includes("fixed");
    }) || null;
}

const MODE_LABELS = {
    fixed: "fixed",
    increment: "increment (loop)",
    decrement: "decrement (loop)",
    randomize: "randomize",
};

// Set a combo widget's options, whatever shape the frontend stores
// them in (options.values in most versions, a plain array in some).
// A value set on a widget whose options list does not contain it is
// what shows up as a blank dropdown, so this also keeps the current
// value valid.
function setComboValues(widget, values) {
    if (!widget) return;
    if (widget.options && Array.isArray(widget.options.values)) {
        widget.options.values = values;
    } else if (Array.isArray(widget.options)) {
        widget.options = values;
    } else {
        widget.options = { values };
    }
    if (widget.value != null && !values.includes(widget.value)) {
        widget.value = values[0] || "(all)";
    }
}

// Chain a callback onto a widget without clobbering the one ComfyUI
// (or another extension) already put there.
function chainCallback(widget, cb) {
    if (!widget) return;
    const prev = widget.callback;
    widget.callback = (...args) => {
        let out;
        if (typeof prev === "function") {
            try { out = prev.apply(widget, args); } catch (e) { console.error(e); }
        }
        cb.apply(widget, args);
        return out;
    };
}

function toWidgetValue(state) {
    // One filename per line, in the backend's list order. Checked files
    // hidden by the search / base_model filter are kept (they are in
    // state.checked), so filtering never silently drops a selection.
    return state.models
        .filter((m) => state.checked.has(m.name))
        .map((m) => m.name)
        .join("\n");
}

app.registerExtension({
    name: EXTENSION_NAME,

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_ID) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            if (onNodeCreated) onNodeCreated.apply(this, arguments);

            const node = this;
            const typeWidget = findWidget(node, "model_type")
                || findWidget(node, "model_folder");
            const selectedWidget = findWidget(node, "selected_models");
            const baseWidget = findWidget(node, "base_model");
            const indexWidget = findWidget(node, "model_index");
            const controlWidget = findControlWidget(node);

            // The static base_model options from Python (INPUT_TYPES).
            // ComfyUI validates a combo value against this list when
            // a workflow is queued, so the JS must never set the
            // widget to a value outside it ("Krea2" is not in the
            // static list; "Krea 2" is). Captured before anything
            // replaces them.
            const staticBaseOptions = (() => {
                if (!baseWidget) return [];
                const values = (baseWidget.options
                    && Array.isArray(baseWidget.options.values))
                    ? baseWidget.options.values
                    : baseWidget.options;
                return Array.isArray(values) ? [...values] : [];
            })();

            // Repair a saved workflow whose base_model is not in the
            // static list (e.g. "Krea2"): reset it to "Any" now,
            // before the first fetch, so the node can queue again.
            // A valid saved value is left alone.
            if (baseWidget && staticBaseOptions.length > 0
                    && baseWidget.value != null
                    && !staticBaseOptions.includes(baseWidget.value)) {
                baseWidget.value = "Any";
            }

            if (selectedWidget) selectedWidget.type = "hidden";

            // A brand-new node starts in increment mode. This runs in
            // onNodeCreated, before a loaded workflow's saved values
            // are restored by onConfigure, so a saved mode (e.g. a
            // deliberate "fixed") is never overridden. If the frontend
            // has not created the control widget yet at this point,
            // the Python side's "control_after_generate": "increment"
            // is what the frontend uses when it does create it.
            if (controlWidget) {
                controlWidget.value = "increment";
            }

            const state = {
                models: [],          // [{name, architecture, ext}]
                checked: new Set(),  // filenames checked
                search: "",
                showCheckedOnly: false,
                loading: false,
                error: null,
                fetchSeq: 0,         // increments per fetch; a fetch
                                     // superseded by a newer one must
                                     // not touch any widget
            };

            // --- DOM -------------------------------------------------
            const root = document.createElement("div");
            root.style.cssText = [
                "display:flex",
                "flex-direction:column",
                "gap:6px",
                "padding:6px",
                "min-width:280px",
                "box-sizing:border-box",
            ].join(";");

            // The model set to run on the next Queue (the checked
            // model at model_index), above the mode line. Its own
            // line, so a long filename truncates here instead of
            // crowding the status line; the full name is in the
            // hover title.
            const currentLabel = document.createElement("div");
            currentLabel.style.cssText = [
                "font-size:12px",
                "white-space:nowrap",
                "overflow:hidden",
                "text-overflow:ellipsis",
            ].join(";");
            root.appendChild(currentLabel);

            const statusLabel = document.createElement("div");
            statusLabel.style.cssText = "font-size:12px;opacity:0.8;";
            statusLabel.textContent = "No models loaded yet.";
            root.appendChild(statusLabel);

            const searchInput = document.createElement("input");
            searchInput.type = "text";
            searchInput.placeholder = "Search models…";
            searchInput.title = "Filter the model list by filename";
            searchInput.style.cssText = [
                "width:100%",
                "box-sizing:border-box",
                "padding:4px 6px",
                "background:var(--input-bg, #222)",
                "color:var(--input-text, #eee)",
                "border:1px solid var(--border-color, #444)",
                "border-radius:4px",
            ].join(";");
            root.appendChild(searchInput);

            const buttonRow = document.createElement("div");
            buttonRow.style.cssText = "display:flex;gap:6px;";
            const makeButton = (label, onClick, title) => {
                const b = document.createElement("button");
                b.textContent = label;
                if (title) b.title = title;
                b.style.cssText = [
                    "flex:1",
                    "padding:4px 0",
                    "cursor:pointer",
                    "background:var(--input-bg, #2a2a2a)",
                    "color:var(--input-text, #eee)",
                    "border:1px solid var(--border-color, #444)",
                    "border-radius:4px",
                ].join(";");
                b.addEventListener("click", onClick);
                buttonRow.appendChild(b);
                return b;
            };
            makeButton("Refresh", () => fetchModels(false), "Reload the model list from this folder");
            makeButton("All", () => {
                const visible = visibleModels();
                // In fixed mode All still means one model: the first
                // visible one.
                state.checked = isFixedMode() && visible.length > 0
                    ? new Set([visible[0].name])
                    : new Set(visible.map((m) => m.name));
                pushToWidget();
            }, "Tick all models currently shown");
            makeButton("None", () => {
                state.checked = new Set();
                pushToWidget();
            }, "Untick all models");
            const checkedButton = makeButton("Checked", () => {
                state.showCheckedOnly = !state.showCheckedOnly;
                checkedButton.textContent = state.showCheckedOnly
                    ? "Checked ✓" : "Checked";
                checkedButton.style.fontWeight = state.showCheckedOnly
                    ? "bold" : "normal";
                renderList();
            }, "Show only the models you have ticked");
            root.appendChild(buttonRow);

            // Fixed height + its own scrollbar: the list must scroll
            // inside the node, not grow the node indefinitely.
            const listBox = document.createElement("div");
            listBox.style.cssText = [
                "display:flex",
                "flex-direction:column",
                "flex:0 0 auto",
                "gap:2px",
                "height:200px",
                "overflow-y:auto",
                "overflow-x:hidden",
                "padding:2px",
                "border:1px solid var(--border-color, #333)",
                "border-radius:4px",
            ].join(";");
            root.appendChild(listBox);

            // --- helpers ---------------------------------------------
            function visibleModels() {
                let list = state.models;
                if (state.showCheckedOnly) {
                    list = list.filter((m) => state.checked.has(m.name));
                }
                const q = state.search.trim().toLowerCase();
                if (!q) return list;
                return list.filter((m) => m.name.toLowerCase().includes(q));
            }

            function modeLabel() {
                const value = controlWidget ? controlWidget.value : null;
                return (value && MODE_LABELS[value]) || null;
            }

            // The model that will load on the next Queue: the
            // checked model at model_index, wrapping exactly as
            // the Python side does (index % count). Null when
            // nothing is checked.
            function currentModel() {
                const ordered = state.models.filter((m) =>
                    state.checked.has(m.name));
                if (ordered.length === 0) return null;
                const raw = indexWidget ? (indexWidget.value | 0) : 0;
                const idx = ((raw % ordered.length) + ordered.length)
                    % ordered.length;
                return {
                    name: ordered[idx].name,
                    pos: idx + 1,
                    total: ordered.length,
                };
            }

            function renderList() {
                listBox.innerHTML = "";
                const visible = visibleModels();
                const shown = visible.length;
                const total = state.models.length;
                const checkedCount = state.checked.size;
                const mode = modeLabel();
                const modePrefix = mode ? `Mode: ${mode} · ` : "";

                if (state.error) {
                    statusLabel.textContent = `${modePrefix}Error: ${state.error}`;
                } else if (state.loading) {
                    statusLabel.textContent = `${modePrefix}Loading models…`;
                } else if (total === 0) {
                    statusLabel.textContent = `${modePrefix}No models found for this folder / filter.`;
                } else {
                    statusLabel.textContent =
                        modePrefix +
                        `${checkedCount} of ${total} selected` +
                        (shown !== total ? ` (${shown} shown)` : "") +
                        (state.search ? " — filtered" : "");
                }

                const current = currentModel();
                if (current) {
                    currentLabel.textContent =
                        `Next run: ${current.pos} of ${current.total} — ${current.name}`;
                    currentLabel.title = current.name;
                } else {
                    currentLabel.textContent = total > 0
                        ? "Next run: — (none selected)"
                        : "";
                    currentLabel.title = "";
                }

                if (state.loading && total === 0) {
                    const row = document.createElement("div");
                    row.textContent = "Loading…";
                    row.style.cssText = "font-size:12px;opacity:0.7;padding:4px;";
                    listBox.appendChild(row);
                    return;
                }

                for (const model of visible) {
                    const row = document.createElement("label");
                    row.style.cssText = [
                        "display:flex",
                        "align-items:center",
                        "gap:6px",
                        "font-size:12px",
                        "cursor:pointer",
                        "padding:2px 4px",
                        "border-radius:3px",
                        "min-width:0",
                    ].join(";");
                    row.title = model.name;
                    if (current && model.name === current.name) {
                        row.style.background = "rgba(120,160,255,0.18)";
                    }

                    const box = document.createElement("input");
                    box.type = "checkbox";
                    box.checked = state.checked.has(model.name);
                    box.style.cssText = "flex:0 0 auto;";
                    box.addEventListener("change", () => {
                        if (box.checked) {
                            if (isFixedMode()) {
                                state.checked = new Set([model.name]);
                            } else {
                                state.checked.add(model.name);
                            }
                        } else {
                            state.checked.delete(model.name);
                        }
                        pushToWidget();
                    });
                    row.appendChild(box);

                    // The name span is the only truncating element:
                    // flex:1 + min-width:0 lets it shrink inside the
                    // row instead of pushing the tag (and the row)
                    // out of the box, which is what garbled the list.
                    const nameSpan = document.createElement("span");
                    nameSpan.textContent = model.name;
                    nameSpan.style.cssText = [
                        "flex:1 1 auto",
                        "min-width:0",
                        "white-space:nowrap",
                        "overflow:hidden",
                        "text-overflow:ellipsis",
                    ].join(";");
                    if (current && model.name === current.name) {
                        nameSpan.style.fontWeight = "600";
                    }
                    row.appendChild(nameSpan);

                    if (model.architecture) {
                        const tag = document.createElement("span");
                        tag.textContent = model.architecture;
                        tag.style.cssText = "flex:0 0 auto;opacity:0.55;font-size:11px;";
                        row.appendChild(tag);
                    }

                    listBox.appendChild(row);
                }

                if (!state.loading && total > 0 && visible.length === 0) {
                    const row = document.createElement("div");
                    row.textContent = "No models match the search.";
                    row.style.cssText = "font-size:12px;opacity:0.7;padding:4px;";
                    listBox.appendChild(row);
                }
            }

            // In fixed mode only one model may be selected: the
            // checkbox list behaves like radio buttons, so ticking a
            // model moves the single check to it and the selection
            // alternates instead of accumulating.
            function isFixedMode() {
                return controlWidget
                    && String(controlWidget.value) === "fixed";
            }

            // Trim the checked set to a single model in fixed mode —
            // the one at model_index (the model that will actually
            // load), or the first checked model if the index is out
            // of range. No-op in any other mode, or when at most one
            // model is checked.
            function enforceSingleChecked() {
                if (!isFixedMode() || state.checked.size <= 1) return;
                const ordered = state.models.filter((m) =>
                    state.checked.has(m.name));
                if (ordered.length === 0) return;
                const idx = indexWidget
                    ? Math.max(0, Math.min(indexWidget.value | 0,
                        ordered.length - 1))
                    : 0;
                state.checked = new Set(
                    [(ordered[idx] || ordered[0]).name]);
            }

            function pushToWidget() {
                if (!selectedWidget) return;
                selectedWidget.value = toWidgetValue(state);
                if (typeof selectedWidget.callback === "function") {
                    selectedWidget.callback(selectedWidget.value);
                }
                renderList();
            }

            // Restore the checked set from the (hidden) selected_models
            // widget whenever the node is (re)created / a workflow loads.
            function restoreFromWidget() {
                const raw = String(selectedWidget?.value || "");
                state.checked = new Set(
                    raw.split("\n").map((s) => s.trim()).filter(Boolean)
                );
            }

            async function fetchModels(resetCheckedOnFolderChange, _retried = false) {
                const mySeq = ++state.fetchSeq;
                const folder = String(typeWidget?.value || "diffusion_models");
                const baseModel = String(baseWidget?.value || "Any");

                state.loading = true;
                state.error = null;
                renderList();

                try {
                    const url = `${ROUTE}?folder=${encodeURIComponent(folder)}` +
                        `&base_model=${encodeURIComponent(baseModel)}`;
                    const res = await api.fetchApi(url);
                    if (!res.ok) {
                        throw new Error(`HTTP ${res.status}`);
                    }
                    const data = await res.json();
                    if (data.error) throw new Error(data.error);

                    // A newer fetch has superseded this one (e.g. the
                    // fetch started in onNodeCreated with the widget
                    // defaults, overtaken by the onConfigure re-fetch
                    // with the saved values). Abort before touching
                    // any widget — applying stale data is what wiped
                    // the saved settings in v7.
                    if (mySeq !== state.fetchSeq) return;

                    // The base_model options come from the server and
                    // are built from what is actually in this folder.
                    // They are filtered to the static options first:
                    // a value outside the static list would make
                    // ComfyUI refuse to queue the workflow ("Invalid
                    // input … base_model"). If the current filter does
                    // not exist under this model type, it resets to
                    // "Any" and the list is re-fetched once instead
                    // of coming back empty.
                    if (baseWidget && Array.isArray(data.base_models)) {
                        let serverModels = data.base_models;
                        if (staticBaseOptions.length > 0) {
                            serverModels = serverModels.filter((v) =>
                                v === "Any" || staticBaseOptions.includes(v));
                        }
                        setComboValues(baseWidget, serverModels);
                        if (baseWidget.value !== baseModel && !_retried) {
                            await fetchModels(resetCheckedOnFolderChange, true);
                            return;
                        }
                    }

                    if (resetCheckedOnFolderChange) {
                        state.checked = new Set();
                        if (indexWidget) indexWidget.value = 0;
                    }
                    restoreFromWidget();
                    const checkedBefore = new Set(state.checked);
                    state.models = Array.isArray(data.models) ? data.models : [];
                    // Drop checks for files no longer in this folder,
                    // keeping checks that are hidden by search/filter.
                    state.checked = new Set(
                        [...state.checked].filter((name) =>
                            state.models.some((m) => m.name === name))
                    );
                    // In fixed mode a loaded selection with more than
                    // one model is trimmed to the single model that
                    // will actually load. Skipped when the list is
                    // empty: the guard below keeps the saved selection
                    // in that case.
                    if (state.models.length > 0) {
                        enforceSingleChecked();
                    }
                    // An empty list must never wipe a saved selection:
                    // if this fetch came back empty while
                    // selected_models still holds a saved list (e.g.
                    // the folder was wrong at fetch time), keep the
                    // saved value and the checked set instead of
                    // writing an empty one. (A deliberate folder
                    // change clears the selection above, so it is
                    // exempt from this guard.)
                    const savedSelection = String(selectedWidget?.value || "").trim();
                    if (state.models.length === 0 && savedSelection
                            && !resetCheckedOnFolderChange) {
                        console.warn(`[${EXTENSION_NAME}] list came back ` +
                            "empty; keeping the saved selection instead " +
                            "of clearing it.");
                        state.checked = checkedBefore;
                        renderList();
                    } else {
                        pushToWidget();
                    }
                } catch (e) {
                    state.error = String((e && e.message) || e);
                    console.error(`[${EXTENSION_NAME}]`, e);
                    renderList();
                } finally {
                    // Only the newest fetch may clear the loading
                    // state — a superseded one must not.
                    if (mySeq === state.fetchSeq) {
                        state.loading = false;
                        renderList();
                    }
                }
            }

            // --- events ----------------------------------------------
            searchInput.addEventListener("input", () => {
                state.search = searchInput.value;
                renderList();
            });

            // Changing the model type clears the selection and resets
            // the index; the base_model options are refreshed from
            // the fetch (and reset to "Any" if the old filter does
            // not exist under the new type).
            chainCallback(typeWidget, () => {
                if (indexWidget) indexWidget.value = 0;
                fetchModels(true);
            });
            chainCallback(baseWidget, () => fetchModels(false));
            // Keep the "Mode: …" status line current when the
            // control-after-generate dropdown changes. Switching into
            // fixed mode trims the selection to the single model that
            // will actually load; switching out leaves the single
            // check in place.
            chainCallback(controlWidget, () => {
                if (isFixedMode()) {
                    enforceSingleChecked();
                    pushToWidget();
                } else {
                    renderList();
                }
            });
            // Stepping model_index — by hand, or via the
            // control-after-generate dropdown after a Queue — moves
            // the "Next run" label and the row highlight with it.
            chainCallback(indexWidget, () => renderList());

            node.addDOMWidget("imageplus_model_cycler", "model_cycler_list", root, {
                serialize: false,
                onDraw: () => {},
            });

            // A fresh node should open tall enough to cover the
            // whole selection area. LiteGraph's computed size does
            // not account for the DOM list, so the list was clipped
            // at the node's bottom edge. A loaded workflow's saved
            // size is restored by onConfigure afterwards, so this
            // only sets the starting size.
            if (!node.size || node.size[0] < 340 || node.size[1] < 470) {
                node.size = [
                    Math.max(node.size?.[0] || 0, 340),
                    Math.max(node.size?.[1] || 0, 470),
                ];
            }

            // Handle for onConfigure (below) to re-sync the list
            // after the workflow's saved values are restored.
            node._imageplusModelCyclerRefresh = () => fetchModels(false);
            // Handle for onExecuted (below) to refresh the "Next
            // run" label after a generation, in case the index
            // stepped without the widget callback firing.
            node._imageplusModelCyclerRender = () => renderList();

            // Restore any saved selection, then load the list. For a
            // brand-new node this fetch uses the widget defaults,
            // which is correct. For a node loaded from a workflow,
            // the saved values are only restored afterwards by
            // onConfigure — the onConfigure re-fetch below then loads
            // the right folder, and the sequence guard stops this
            // first fetch from overwriting anything if it resolves
            // late.
            restoreFromWidget();
            fetchModels(false);
        };

        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function (info) {
            if (onConfigure) onConfigure.apply(this, arguments);
            // LiteGraph restores the saved widget values before
            // onConfigure runs, so re-sync the list with them now.
            // Without this, the list (and the base_model / selection
            // the first fetch wrote) stays at the widget defaults
            // from onNodeCreated, and the saved settings are lost
            // when switching workflows.
            if (typeof this._imageplusModelCyclerRefresh === "function") {
                this._imageplusModelCyclerRefresh();
            }
        };

        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            if (onExecuted) onExecuted.apply(this, arguments);
            if (typeof this._imageplusModelCyclerRender === "function") {
                this._imageplusModelCyclerRender();
            }
        };
    },
});
