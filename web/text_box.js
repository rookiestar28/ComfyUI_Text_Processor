import { app } from "../../scripts/app.js";

const EXTENSION_NAME = "ComfyUI.TextProcessor.TextBox";
const NODE_ID = "TP_TextBox";
const WIDGET_TYPE = "TP_TEXT_BOX";
const UPSTREAM_INPUT = "input_text";
const UI_KEY = "tp_text_box";
const CSS_CLASS = "tp-text-box";
const FRAME_CLASS = "tp-text-box-frame";
const VIEW_CLASS = "tp-text-box-view";
const EXTRA_FONT_SIZE = 6;
const DEFAULT_FONT_SIZE = 10;
const VISIBLE_LINES = 4;
const LINE_HEIGHT = 1.5;
const PADDING = 6;
const CANVAS_MARGIN = 10;
const MIN_NODE_SIZE = [400, 200];
const FIRST_NODE_HEIGHT = 280;
const BLACK = "#000000";
const GREEN = "#39ff14";
const CODE_BACKGROUND = "#0c2b0c";
const LINE_COLOR = "#1f8f0f";
const WAITING_TEXT = "Connected text shows here after a run. Type to use your own text.";
const CONNECTED_TITLE = "Connected text. Type to use your own text instead.";

const MAX_REMEMBERED = 100;
const MAX_MARKDOWN_LENGTH = 100000;

// One of these lines is enough. `__name__`, `*name*`, `#tag`, `<lora:...>` and `(text:1.2)` are prompt syntax and never count.
const MARKDOWN_LINES = Object.freeze([
  /^ {0,3}#{1,6}[ \t]+\S/, // heading
  /^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\[[ xX]\][ \t]+\S/, // task
  /\[[^[\]]*\]\(<?(?:https?:\/\/|mailto:)[^\s()]/i, // link or picture
  /(?:^|[^\w*])\*\*(?=[^\s*])[^*]*[^\s*]\*\*(?![\w*])/, // bold
]);
const LIST_LINE = /^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+\S/;
const QUOTE_LINE = /^ {0,3}>[ \t]?\S/;
const KEPT_ELEMENTS = new Set((
  "h1 h2 h3 h4 h5 h6 p br hr blockquote pre code kbd ul ol li strong b em i del s u mark sub sup table thead tbody tr th td details summary"
).split(" "));
const DROPPED_ELEMENTS = new Set("style script template noscript title iframe object embed svg math video audio canvas".split(" "));
const LINK_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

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

/** Whether a line holds only the dashes of a table header, such as `| --- | :-: |`. */
function isTableRule(line) {
  return line.includes("|") && /^[|:\- \t]+$/.test(line)
    && line.trim().replace(/^\||\|$/g, "").split("|").every((cell) => /^:?-+:?$/.test(cell.trim()));
}

/** Reads each line once. No pattern may take more than linear time: the text can be long and comes from anywhere. */
function looksLikeMarkdown(text) {
  let fence = null;
  let previous = "";
  let listLines = 0;
  let quoteLines = 0;
  for (const line of text.split(/\r\n?|\n/)) {
    const mark = /^ {0,3}(`{3,}|~{3,})/.exec(line);
    const rest = mark ? line.slice(mark[0].length) : "";
    if (fence !== null) {
      if (mark && mark[1][0] === fence[0] && mark[1].length >= fence.length && rest.trim() === "") {
        return true;
      }
      continue;
    }
    if (mark && !(mark[1][0] === "`" && rest.includes("`"))) {
      fence = mark[1];
      continue;
    }
    listLines += LIST_LINE.test(line) ? 1 : 0;
    quoteLines += QUOTE_LINE.test(line) ? 1 : 0;
    if (listLines > 1 || quoteLines > 1 || MARKDOWN_LINES.some((pattern) => pattern.test(line)) || (previous.includes("|") && isTableRule(line))) {
      return true;
    }
    previous = line;
  }
  return false;
}

function createLink(address) {
  let url;
  try {
    url = new URL(address);
  } catch {
    return null;
  }
  if (!LINK_PROTOCOLS.has(url.protocol)) {
    return null;
  }
  const link = document.createElement("a");
  link.href = url.href;
  link.title = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

/** Makes the element that stands for `source`, null when only its content counts, or undefined when it is left out. */
function createAllowed(source, insideLink) {
  const name = source.localName;
  if (DROPPED_ELEMENTS.has(name)) {
    return undefined;
  }
  if (name === "a" || name === "img") {
    const link = insideLink ? null : createLink(source.getAttribute(name === "a" ? "href" : "src"));
    if (name === "a") {
      return link;
    }
    const label = link ?? document.createElement("span");
    label.textContent = source.getAttribute("alt") || "image";
    return label;
  }
  if (name === "input") {
    const box = document.createElement("span");
    box.textContent = source.hasAttribute("checked") ? "\u2611" : "\u2610";
    return source.getAttribute("type") === "checkbox" ? box : undefined;
  }
  if (!KEPT_ELEMENTS.has(name)) {
    return null;
  }
  const element = document.createElement(name);
  if (name === "ol") {
    element.start = source.start;
  } else if (name === "details") {
    element.open = source.open;
  } else if ((name === "td" || name === "th") && ["left", "center", "right"].includes(source.getAttribute("align"))) {
    element.style.textAlign = source.getAttribute("align");
  }
  return element;
}

// CRITICAL: the host's converter keeps style elements, style attributes, forms and pictures. Connected text may come from anywhere:
// put into the page directly, it could restyle the whole page, or send data out in the address of a picture.
// So only allowed elements are made again here, without their attributes, and nothing is ever loaded.
function copyAllowed(source, target, insideLink = false) {
  for (const child of source.childNodes) {
    if (child.nodeType === Node.TEXT_NODE) {
      target.append(child.data);
    } else if (child.nodeType === Node.ELEMENT_NODE) {
      const element = createAllowed(child, insideLink);
      if (element === undefined) {
        continue;
      }
      copyAllowed(child, element ?? target, insideLink || element?.localName === "a");
      if (element !== null) {
        target.append(element);
      }
    }
  }
}

/** The formatted text, or null when it is not Markdown or cannot be converted. */
function formatMarkdown(text) {
  if (text.length > MAX_MARKDOWN_LENGTH || !looksLikeMarkdown(text)) {
    return null;
  }
  try {
    // Nothing in a template loads or runs. A host without the converter ends in the catch below.
    const template = document.createElement("template");
    template.innerHTML = app.extensionManager.renderMarkdownToHtml(text);
    const content = document.createDocumentFragment();
    copyAllowed(template.content, content);
    return content.textContent.trim() === "" ? null : content;
  } catch {
    return null;
  }
}

/** Covers the text box with formatted text, or uncovers it for "". An equal text keeps the selection and the scroll position. */
function showMarkdown(box, text) {
  if (box.markdown === text) {
    return;
  }
  box.markdown = text;
  const content = text === "" ? null : formatMarkdown(text);
  box.view.replaceChildren(...(content === null ? [] : [content]));
  box.view.hidden = content === null;
  box.view.scrollTop = 0;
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
  showMarkdown(box, box.showsUpstream ? text : "");
  box.element.placeholder = connected ? WAITING_TEXT : box.placeholder;
  box.frame.title = box.showsUpstream ? CONNECTED_TITLE : "";
}

// CRITICAL: when an undo rebuilds the nodes, Nodes 2.0 of older frontends leaves the text box of the replaced node on the page.
// Without this, the user types into a box that belongs to no node, and the text is lost.
function replaceStaleElement({ node, frame }) {
  if (frame.isConnected) {
    return;
  }
  for (const shown of document.querySelectorAll(`[data-node-id="${CSS.escape(String(node.id))}"] .${FRAME_CLASS}`)) {
    const owner = OWNERS.get(shown);
    if (owner && owner.graph?.getNodeById?.(owner.id) !== owner) {
      shown.replaceWith(frame);
      return;
    }
  }
}

/** Makes room for typed text: the connected text leaves the element before the browser inserts anything. */
function clearUpstream(box) {
  box.showsUpstream = false;
  box.element.value = "";
  showMarkdown(box, "");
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

/**
 * CRITICAL: the text box keeps the focus while formatted text covers it. An input method starts only in an element that takes text,
 * and the host keeps its single-key shortcuts, such as Delete for the node, only from text boxes.
 */
function connectView(box) {
  const { element, view } = box;
  const focusTextBox = () => element.focus({ preventScroll: true });
  const hasSelection = () => {
    const selection = getSelection();
    return selection !== null && !selection.isCollapsed && view.contains(selection.anchorNode);
  };
  view.addEventListener("click", (event) => {
    if (!hasSelection() && !event.target.closest("a, summary")) {
      focusTextBox();
    }
  });
  view.addEventListener("copy", (event) => {
    // Otherwise the host copies the selected node instead of the selected text.
    if (hasSelection()) {
      event.stopPropagation();
    }
  });
  // The view has the focus only after a selection. The key then works in the text box, as if it had the focus.
  view.addEventListener("keydown", (event) => {
    const key = event.key.toLowerCase();
    const command = event.ctrlKey || event.metaKey;
    if (["control", "meta", "alt", "shift", "escape"].includes(key) || event.altKey || (command && !["a", "c", "v", "x"].includes(key))) {
      return;
    }
    event.stopPropagation();
    // Enter opens a link that has the focus. In the text box it would replace the connected text with a line break.
    const usesLink = event.target !== view && ["enter", " ", "tab"].includes(key);
    if (!usesLink && !(command && key === "c")) {
      focusTextBox();
    }
  });
  // Dropped text replaces the connected text, as in the text box. Files stay with the host, which opens workflows from them.
  const bringsText = ({ dataTransfer }) => dataTransfer.types.includes("text/plain") && !dataTransfer.types.includes("Files");
  view.addEventListener("dragover", (event) => {
    if (bringsText(event)) {
      event.preventDefault();
      event.stopPropagation();
    }
  });
  view.addEventListener("drop", (event) => {
    const text = bringsText(event) ? event.dataTransfer.getData("text/plain") : "";
    if (text === "") {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    clearUpstream(box);
    element.value = text;
    element.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertFromDrop" }));
    focusTextBox();
  });
}

function passToCanvas({ frame, element, view }) {
  frame.addEventListener("wheel", (event) => {
    const part = view.hidden ? element : view;
    const scrolls = part.scrollHeight > part.clientHeight && Math.abs(event.deltaY) >= Math.abs(event.deltaX);
    event.stopPropagation();
    if (event.ctrlKey || !scrolls) {
      event.preventDefault();
      app.canvas?.processMouseWheel?.(event);
    }
  });
  frame.addEventListener("pointerdown", (event) => {
    if (event.button === 1) {
      app.canvas?.processMouseDown?.(event);
    }
  });
  frame.addEventListener("pointermove", (event) => {
    if ((event.buttons & 4) === 4) {
      app.canvas?.processMouseMove?.(event);
    }
  });
  frame.addEventListener("pointerup", (event) => {
    if (event.button === 1) {
      app.canvas?.processMouseUp?.(event);
    }
  });
}

function ensureStyle() {
  if (styleElement) {
    return;
  }
  styleElement = document.createElement("style");
  // Black in every theme: the bright green needs a dark box to stand out.
  styleElement.textContent = `
.${FRAME_CLASS} { position: relative; box-sizing: border-box; width: 100%; height: 100%; }
.${CSS_CLASS}, .${VIEW_CLASS} {
  box-sizing: border-box; width: 100%; height: 100%; margin: 0; padding: ${PADDING}px; border: none; border-radius: 4px; resize: none; overflow: hidden auto;
  background-color: ${BLACK}; color: ${GREEN}; font-family: var(--font-mono, monospace);
  font-size: calc(var(--comfy-textarea-font-size, ${DEFAULT_FONT_SIZE}px) + ${EXTRA_FONT_SIZE}px); line-height: ${LINE_HEIGHT};
}
.${CSS_CLASS} { display: block; }
.${CSS_CLASS}::placeholder { color: ${GREEN}; opacity: 0.6; }
.${VIEW_CLASS} { position: absolute; inset: 0; outline: none; cursor: text; user-select: text; text-align: left; overflow-wrap: anywhere; }
.${VIEW_CLASS}[hidden] { display: none; }
.${VIEW_CLASS} :is(p, ul, ol, pre, table, blockquote, details) { margin: 0 0 0.6em; }
.${VIEW_CLASS} :is(h1, h2, h3, h4, h5, h6) { margin: 0.8em 0 0.4em; font-size: 1em; font-weight: 700; line-height: 1.3; }
.${VIEW_CLASS} h1 { font-size: 1.6em; }
.${VIEW_CLASS} h2 { font-size: 1.35em; }
.${VIEW_CLASS} h3 { font-size: 1.15em; }
.${VIEW_CLASS} > :first-child { margin-top: 0; }
.${VIEW_CLASS} :is(li, blockquote, td, th) > :last-child, .${VIEW_CLASS} > :last-child { margin-bottom: 0; }
.${VIEW_CLASS} :is(ul, ol) { padding-left: 1.8em; }
.${VIEW_CLASS} ul { list-style: disc; }
.${VIEW_CLASS} ol { list-style: decimal; }
.${VIEW_CLASS} :is(strong, b, th) { font-weight: 700; }
.${VIEW_CLASS} :is(em, i) { font-style: italic; }
.${VIEW_CLASS} blockquote { padding-left: 0.8em; border-left: 3px solid ${LINE_COLOR}; }
.${VIEW_CLASS} :is(code, kbd, pre, th) { background-color: ${CODE_BACKGROUND}; }
.${VIEW_CLASS} :is(code, kbd, pre) { font-family: inherit; font-size: 1em; border-radius: 3px; white-space: pre-wrap; }
.${VIEW_CLASS} :is(code, kbd) { padding: 0.1em 0.3em; }
.${VIEW_CLASS} pre { padding: 0.5em 0.6em; }
.${VIEW_CLASS} pre code { padding: 0; }
.${VIEW_CLASS} table { border-collapse: collapse; }
.${VIEW_CLASS} :is(th, td) { padding: 0.25em 0.6em; border: 1px solid ${LINE_COLOR}; }
.${VIEW_CLASS} hr { margin: 0.8em 0; border: 0; border-top: 1px solid ${LINE_COLOR}; }
.${VIEW_CLASS} a { color: inherit; text-decoration: underline; cursor: pointer; }
.${VIEW_CLASS} mark { background-color: ${GREEN}; color: ${BLACK}; }
.${VIEW_CLASS} summary { display: list-item; cursor: pointer; }`;
  document.head.append(styleElement);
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
  const view = document.createElement("div");
  view.className = VIEW_CLASS;
  view.tabIndex = -1;
  view.hidden = true;
  const frame = document.createElement("div");
  frame.className = FRAME_CLASS;
  frame.append(element, view);
  // Nodes 2.0 leaves the wheel to an element with this mark while the focus is in it, as it does for its own text boxes.
  frame.dataset.captureWheel = "true";
  // The host calls this for a click outside. The frame itself never has the focus.
  frame.blur = () => {
    if (frame.contains(document.activeElement)) {
      document.activeElement.blur();
    }
  };
  const box = {
    node,
    frame,
    element,
    view,
    markdown: "",
    placeholder: options.placeholder ?? name,
    typed: String(options.default ?? ""),
    upstream: null,
    showsUpstream: false,
    composing: false,
  };
  const widget = node.addDOMWidget(name, WIDGET_TYPE, frame, {
    getValue: () => box.typed,
    setValue: (value) => {
      box.typed = String(value ?? "");
      show(box);
    },
    getMinHeight: minimumHeight,
    minNodeSize: MIN_NODE_SIZE,
    socketless: true,
    selectOn: ["focusin", "click"],
  });
  BOXES.set(node, box);
  OWNERS.set(frame, node);
  listenForTyping(box, widget);
  connectView(box);
  passToCanvas(box);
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
