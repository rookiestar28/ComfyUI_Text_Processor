import { app } from "../../scripts/app.js";

const EXTENSION_NAME = "ComfyUI.TextProcessor.TextBox";
const NODE_ID = "TP_TextBox";
const WIDGET_TYPE = "TP_TEXT_BOX";
const UPSTREAM_INPUT = "input_text";
const UI_KEY = "tp_text_box";
const CSS_CLASS = "tp-text-box";
const EXTRA_FONT_SIZE = 4;
const DEFAULT_FONT_SIZE = 10;
const VISIBLE_LINES = 4;
const LINE_HEIGHT = 1.5;
const PADDING = 6;
const CANVAS_MARGIN = 10;
const MIN_NODE_SIZE = [400, 200];
const FIRST_NODE_HEIGHT = 280;
const FALLBACK_BACKGROUND = "#222222";
const GREENS = Object.freeze(["#4ade80", "#14532d"]);
const WAITING_TEXT = "Connected text shows here after a run. Type to use your own text.";
const CONNECTED_TITLE = "Connected text. Type to use your own text instead.";

const MAX_REMEMBERED = 100;

const BOXES = new WeakMap();
const OWNERS = new WeakMap();
const LAST_TEXTS = new Map();
let styleElement = null;

// CRITICAL: `typed` is the only value of the widget. The connected text is only shown and must never be written to it:
// with concat on, a shown text that became the value would be joined again at every run, and it would be saved in workflows.

function connectedLink(node) {
  return node.inputs?.find((slot) => slot?.name === UPSTREAM_INPUT)?.link ?? null;
}

/** Names the output that feeds the box, so a rebuilt node never shows the text of another source. */
function sourceKey(node) {
  const id = connectedLink(node);
  const links = node.graph?.links;
  const link = id === null ? null : (links?.get?.(id) ?? links?.[id]);
  return link ? JSON.stringify([node.graph.rootGraph?.id, node.graph.id, node.id, link.origin_id, link.origin_slot]) : null;
}

function remember(box) {
  const key = sourceKey(box.node);
  if (key === null) {
    return;
  }
  LAST_TEXTS.delete(key);
  if (box.upstream !== null) {
    LAST_TEXTS.set(key, box.upstream);
  }
  if (LAST_TEXTS.size > MAX_REMEMBERED) {
    LAST_TEXTS.delete(LAST_TEXTS.keys().next().value);
  }
}

function show(box) {
  // Any write to the element would break the characters an input method has not finished yet.
  if (box.composing) {
    return;
  }
  const connected = connectedLink(box.node) !== null;
  box.showsUpstream = connected && box.typed === "" && typeof box.upstream === "string" && box.upstream !== "";
  const text = box.showsUpstream ? box.upstream : box.typed;
  // The element turns CRLF into LF. Writing an equal text again would move the cursor to the end.
  if (box.element.value !== text.replace(/\r\n?/g, "\n")) {
    box.element.value = text;
  }
  box.element.placeholder = connected ? WAITING_TEXT : box.placeholder;
  box.element.title = box.showsUpstream ? CONNECTED_TITLE : "";
}

// CRITICAL: when an undo rebuilds the nodes, Nodes 2.0 of older frontends leaves the text box of the replaced node on the page.
// Without this, the user types into a box that belongs to no node, and the text is lost.
function replaceStaleElement({ node, element }) {
  if (element.isConnected) {
    return;
  }
  for (const shown of document.querySelectorAll(`[data-node-id="${CSS.escape(String(node.id))}"] .${CSS_CLASS}`)) {
    const owner = OWNERS.get(shown);
    if (owner && owner.graph?.getNodeById?.(owner.id) !== owner) {
      shown.replaceWith(element);
      return;
    }
  }
}

/** Makes room for typed text: the connected text leaves the element before the browser inserts anything. */
function clearUpstream(box) {
  box.showsUpstream = false;
  box.element.value = "";
}

function listenForTyping(box, widget) {
  const { element } = box;
  element.addEventListener("beforeinput", (event) => {
    if (!box.showsUpstream) {
      return;
    }
    if (event.inputType.startsWith("insert")) {
      clearUpstream(box);
      // An insertion of nothing raises no input event.
      setTimeout(() => show(box));
    } else {
      event.preventDefault();
    }
  });
  element.addEventListener("compositionstart", () => {
    if (box.showsUpstream) {
      clearUpstream(box);
    }
    box.composing = true;
  });
  element.addEventListener("compositionend", () => {
    box.composing = false;
    widget.value = element.value;
  });
  element.addEventListener("input", () => {
    if (box.showsUpstream) {
      show(box);
      return;
    }
    widget.value = element.value;
  });
}

function passToCanvas(element) {
  element.addEventListener("wheel", (event) => {
    const scrolls = element.scrollHeight > element.clientHeight && Math.abs(event.deltaY) >= Math.abs(event.deltaX);
    event.stopPropagation();
    if (event.ctrlKey || !scrolls) {
      event.preventDefault();
      app.canvas?.processMouseWheel?.(event);
    }
  });
  element.addEventListener("pointerdown", (event) => {
    if (event.button === 1) {
      app.canvas?.processMouseDown?.(event);
    }
  });
  element.addEventListener("pointermove", (event) => {
    if ((event.buttons & 4) === 4) {
      app.canvas?.processMouseMove?.(event);
    }
  });
  element.addEventListener("pointerup", (event) => {
    if (event.button === 1) {
      app.canvas?.processMouseUp?.(event);
    }
  });
}

function luminance(color) {
  // The canvas turns every CSS colour syntax into plain RGB.
  const canvas = document.createElement("canvas");
  canvas.width = 1;
  canvas.height = 1;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.fillStyle = FALLBACK_BACKGROUND;
  context.fillStyle = color;
  context.fillRect(0, 0, 1, 1);
  const [red, green, blue] = [...context.getImageData(0, 0, 1, 1).data].map((value) => {
    const part = value / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrast(first, second) {
  const [low, high] = [luminance(first), luminance(second)].sort((a, b) => a - b);
  return (high + 0.05) / (low + 0.05);
}

function updateStyle() {
  const background = getComputedStyle(document.body).getPropertyValue("--comfy-input-bg").trim() || FALLBACK_BACKGROUND;
  const color = GREENS.reduce((best, next) => (contrast(next, background) > contrast(best, background) ? next : best));
  const css = `
.${CSS_CLASS} {
  box-sizing: border-box; width: 100%; height: 100%; margin: 0; padding: ${PADDING}px; border: none; border-radius: 4px; resize: none; overflow: hidden auto;
  background-color: var(--comfy-input-bg, ${FALLBACK_BACKGROUND}); color: ${color}; font-family: var(--font-mono, monospace);
  font-size: calc(var(--comfy-textarea-font-size, ${DEFAULT_FONT_SIZE}px) + ${EXTRA_FONT_SIZE}px); line-height: ${LINE_HEIGHT};
}
.${CSS_CLASS}::placeholder { color: ${color}; opacity: 0.6; }`;
  // The observer below also sees this element, so an unchanged style must not be written again.
  if (styleElement.textContent !== css) {
    styleElement.textContent = css;
  }
}

function ensureStyle() {
  if (styleElement) {
    return;
  }
  styleElement = document.createElement("style");
  document.head.append(styleElement);
  updateStyle();
  const observer = new MutationObserver(updateStyle);
  for (const target of [document.documentElement, document.body]) {
    observer.observe(target, { attributes: true, attributeFilter: ["class", "style", "data-theme"] });
  }
  observer.observe(document.head, { childList: true, characterData: true, subtree: true });
}

function minimumHeight() {
  const size = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--comfy-textarea-font-size"));
  return Math.ceil(((size || DEFAULT_FONT_SIZE) + EXTRA_FONT_SIZE) * LINE_HEIGHT * VISIBLE_LINES) + 2 * (PADDING + CANVAS_MARGIN);
}

function createTextBox(node, name, inputData) {
  ensureStyle();
  const options = inputData?.[1] ?? {};
  const element = document.createElement("textarea");
  element.className = CSS_CLASS;
  element.spellcheck = false;
  // Nodes 2.0 leaves the wheel to a focused element with this mark, as it does for its own text boxes.
  element.dataset.captureWheel = "true";
  const box = {
    node,
    element,
    placeholder: options.placeholder ?? name,
    typed: String(options.default ?? ""),
    upstream: null,
    showsUpstream: false,
    composing: false,
  };
  const widget = node.addDOMWidget(name, WIDGET_TYPE, element, {
    getValue: () => box.typed,
    setValue: (value) => {
      box.typed = String(value ?? "");
      show(box);
    },
    getMinHeight: minimumHeight,
    minNodeSize: MIN_NODE_SIZE,
    socketless: true,
  });
  BOXES.set(node, box);
  OWNERS.set(element, node);
  listenForTyping(box, widget);
  passToCanvas(element);
  show(box);
  return { widget, minWidth: MIN_NODE_SIZE[0], minHeight: FIRST_NODE_HEIGHT };
}

/** The connected text of a run, null when the run had none, or undefined for data this version does not know. */
function readUpstream(output) {
  const entries = output?.[UI_KEY];
  if (!Array.isArray(entries) || entries.length === 0) {
    return undefined;
  }
  const texts = entries.map((entry) => entry?.upstream);
  if (!texts.every((text) => text === null || typeof text === "string")) {
    return undefined;
  }
  const known = texts.filter((text) => text !== null);
  return known.length > 0 ? known.join("\n") : null;
}

function wrapTargetNode(nodeType, nodeData) {
  if (!nodeType?.prototype || nodeData?.name !== NODE_ID) {
    return;
  }
  const prototype = nodeType.prototype;
  const { onExecuted, onConnectionsChange, onConfigure } = prototype;

  prototype.onExecuted = function onExecutedWrapper(output, ...rest) {
    const result = onExecuted?.call(this, output, ...rest);
    const box = BOXES.get(this);
    const upstream = readUpstream(output);
    if (box && upstream !== undefined) {
      box.upstream = upstream;
      remember(box);
      show(box);
    }
    return result;
  };

  prototype.onConnectionsChange = function onConnectionsChangeWrapper(...args) {
    const result = onConnectionsChange?.apply(this, args);
    const box = BOXES.get(this);
    const [, slot] = args;
    if (box && this.inputs?.[slot]?.name === UPSTREAM_INPUT) {
      box.upstream = null;
      show(box);
    }
    return result;
  };

  prototype.onConfigure = function onConfigureWrapper(...args) {
    const result = onConfigure?.apply(this, args);
    const box = BOXES.get(this);
    if (box) {
      // An undo or a change of the workflow tab builds the node again without a run.
      box.upstream = LAST_TEXTS.get(sourceKey(this)) ?? null;
      show(box);
      // The host adds its elements after this call.
      setTimeout(() => replaceStaleElement(box));
    }
    return result;
  };
}

app.registerExtension({
  name: EXTENSION_NAME,
  getCustomWidgets() {
    return { [WIDGET_TYPE]: createTextBox };
  },
  beforeRegisterNodeDef(nodeType, nodeData) {
    wrapTargetNode(nodeType, nodeData);
  },
});
