import { app } from "../../scripts/app.js";

const EXTENSION_NAME = "ComfyUI.TextProcessor.AdvancedTextFilterInputOrder";
const NODE_ID = "AdvancedTextFilter";
const FIELD = "insert_text";
const SHOWN_AFTER = "replace_with_text";
const SAVED_AFTER = "replacement_rules";
const WRAPPED_NODE_TYPES = new WeakSet();

// CRITICAL: workflows store widget values by position. The Python node declares insert_text last, so workflows
// saved before it existed still fit, and saved data keeps that order. Only the place on screen changes here. Do not
// move the input in the Python node instead: every later value of a saved workflow would land in the wrong field.

function showFieldInPlace(node) {
  const widgets = [...(node.widgets ?? [])];
  const from = widgets.findIndex((widget) => widget?.name === FIELD);
  if (from < 0 || !widgets.some((widget) => widget?.name === SHOWN_AFTER)) {
    return;
  }
  const [field] = widgets.splice(from, 1);
  widgets.splice(widgets.findIndex((widget) => widget?.name === SHOWN_AFTER) + 1, 0, field);
  // One splice: newer frontends copy every change of this list into their own store.
  node.widgets.splice(0, node.widgets.length, ...widgets);
}

/** The places of the field among the stored values: on screen and in saved data. Null when they are the same. */
function fieldPositions(node) {
  const stored = (node.widgets ?? []).filter((widget) => widget && widget.serialize !== false);
  const shown = stored.findIndex((widget) => widget.name === FIELD);
  const saved = stored.findIndex((widget) => widget.name === SAVED_AFTER);
  return shown >= 0 && shown < saved ? { shown, saved, value: stored[shown].value } : null;
}

function toShownOrder(values, { shown, saved, value }) {
  const result = [...values];
  // A workflow saved before the field existed ends earlier: the field keeps the value it has.
  const own = result.length > saved ? result.splice(saved, 1)[0] : value;
  if (result.length >= shown) {
    result.splice(shown, 0, own);
  }
  return result;
}

function toSavedOrder(values, { shown, saved }) {
  const result = [...values];
  if (result.length > saved) {
    result.splice(saved, 0, ...result.splice(shown, 1));
  }
  return result;
}

function wrapTargetNode(nodeType, nodeData) {
  // A second wrapping would translate the values twice.
  if (!nodeType?.prototype || nodeData?.name !== NODE_ID || WRAPPED_NODE_TYPES.has(nodeType)) {
    return;
  }
  const prototype = nodeType.prototype;
  const { onNodeCreated, configure, onSerialize } = prototype;

  prototype.onNodeCreated = function onNodeCreatedWrapper(...args) {
    const result = onNodeCreated?.apply(this, args);
    showFieldInPlace(this);
    return result;
  };

  prototype.configure = function configureWrapper(info, ...rest) {
    const positions = Array.isArray(info?.widgets_values) ? fieldPositions(this) : null;
    const shownInfo = positions
      ? { ...info, widgets_values: toShownOrder(info.widgets_values, positions) }
      : info;
    return configure.call(this, shownInfo, ...rest);
  };

  prototype.onSerialize = function onSerializeWrapper(data, ...rest) {
    const result = onSerialize?.call(this, data, ...rest);
    const positions = Array.isArray(data?.widgets_values) ? fieldPositions(this) : null;
    if (positions) {
      data.widgets_values = toSavedOrder(data.widgets_values, positions);
    }
    return result;
  };

  WRAPPED_NODE_TYPES.add(nodeType);
}

app.registerExtension({
  name: EXTENSION_NAME,
  beforeRegisterNodeDef(nodeType, nodeData) {
    wrapTargetNode(nodeType, nodeData);
  },
});
