import { app } from "../../scripts/app.js";

const EXTENSION_NAME = "ComfyUI.TextProcessor.AdvancedTextFilterInputOrder";
const NODE_ID = "AdvancedTextFilter";
const FIELDS = ["insert_text", "insert_on_new_line"];
const SHOWN_AFTER = "replace_with_text";
const SAVED_AFTER = "replacement_rules";
const WRAPPED_NODE_TYPES = new WeakSet();

// CRITICAL: workflows store widget values by position. The Python node declares these fields last, in this order, so
// workflows saved before they existed still fit, and saved data keeps that order. Only the place on screen changes here.
// Do not move the inputs in the Python node instead: every later value of a saved workflow would land in the wrong field.

/** The widgets with the fields directly after the named one, or null when a needed widget is missing. */
function withFieldsAfter(widgets, name) {
  const fields = FIELDS.map((field) => widgets.find((widget) => widget?.name === field)).filter(Boolean);
  const others = widgets.filter((widget) => !fields.includes(widget));
  const anchors = [SHOWN_AFTER, SAVED_AFTER].map((anchor) => others.findIndex((widget) => widget?.name === anchor));
  if (fields.length === 0 || anchors.includes(-1)) {
    return null;
  }
  others.splice(others.findIndex((widget) => widget?.name === name) + 1, 0, ...fields);
  return others;
}

function showFieldsInPlace(node) {
  const widgets = withFieldsAfter([...(node.widgets ?? [])], SHOWN_AFTER);
  if (widgets) {
    // One splice: newer frontends copy every change of this list into their own store.
    node.widgets.splice(0, node.widgets.length, ...widgets);
  }
}

/** The widgets that store a value, in the order on screen and in the order of saved data. */
function storedOrders(node) {
  const shown = [...(node.widgets ?? [])].filter((widget) => widget && widget.serialize !== false);
  const saved = withFieldsAfter(shown, SAVED_AFTER);
  return saved ? { shown, saved } : null;
}

function toShownOrder(values, { shown, saved }) {
  const known = shown.map((widget) => {
    const index = saved.indexOf(widget);
    // A workflow saved before a field existed ends earlier: the field keeps the value it has.
    return index < values.length ? values[index] : widget.value;
  });
  return [...known, ...values.slice(saved.length)];
}

function toSavedOrder(values, { shown, saved }) {
  if (values.length < shown.length) {
    return values;
  }
  return [...saved.map((widget) => values[shown.indexOf(widget)]), ...values.slice(shown.length)];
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
    showFieldsInPlace(this);
    return result;
  };

  prototype.configure = function configureWrapper(info, ...rest) {
    const orders = Array.isArray(info?.widgets_values) ? storedOrders(this) : null;
    const shownInfo = orders
      ? { ...info, widgets_values: toShownOrder(info.widgets_values, orders) }
      : info;
    return configure.call(this, shownInfo, ...rest);
  };

  prototype.onSerialize = function onSerializeWrapper(data, ...rest) {
    const result = onSerialize?.call(this, data, ...rest);
    const orders = Array.isArray(data?.widgets_values) ? storedOrders(this) : null;
    if (orders) {
      data.widgets_values = toSavedOrder(data.widgets_values, orders);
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
