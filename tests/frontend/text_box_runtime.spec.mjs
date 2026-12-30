import { expect, test } from "@playwright/test";
import fs from "node:fs/promises";


const source = await fs.readFile(new URL("../../web/text_box.js", import.meta.url), "utf8").catch(() => null);
const UP = "上游 <b>one</b>\nline 2";
const BRIGHT = "rgb(74, 222, 128)";
const DARK = "rgb(20, 83, 45)";


async function loadHost(page, { background = "#222222", size = "10px", registrations = 1 } = {}) {
  expect(source, "web/text_box.js exists").not.toBeNull();
  await page.route("https://host.test/**", async (route) => {
    const { pathname } = new URL(route.request().url());
    const html = `<!doctype html><html style="--comfy-input-bg:${background};--comfy-textarea-font-size:${size}"><title>synthetic host</title>
      <div id="node" data-node-id="7" style="width:400px;height:200px"></div><button id="other">other</button>`;
    const bodies = {
      "/": ["text/html", html],
      "/scripts/app.js": ["text/javascript", "export const app = window.__app;"],
      "/extensions/ComfyUI_Text_Processor/text_box.js": ["text/javascript", source],
    };
    if (!bodies[pathname]) {
      return route.abort();
    }
    return route.fulfill({ contentType: `${bodies[pathname][0]}; charset=utf-8`, body: bodies[pathname][1] });
  });
  await page.goto("https://host.test/");
  await page.evaluate((count) => {
    window.__extensions = [];
    window.__canvas = [];
    const note = (name) => (event) => window.__canvas.push([name, event.type]);
    window.__app = {
      registerExtension: (extension) => window.__extensions.push(extension),
      canvas: { processMouseWheel: note("wheel"), processMouseDown: note("down"), processMouseMove: note("move"), processMouseUp: note("up") },
    };
    window.__registrations = count;
  }, registrations);
  await page.evaluate(() => import("https://host.test/extensions/ComfyUI_Text_Processor/text_box.js"));
  await page.evaluate(() => {
    class ComfyNode {
      constructor() {
        this.id = 7;
        this.inputs = [{ name: "input_text", link: null }, { name: "concat", link: null }];
        this.widgets = [];
        this.graph = { id: "graph", links: new Map() };
        this.graph.rootGraph = this.graph;
        this.graph.getNodeById = () => this.graph.current ?? this;
      }
      addDOMWidget(name, type, element, options) {
        const widget = { name, type, element, options };
        Object.defineProperty(widget, "value", { get: () => options.getValue(), set: (value) => options.setValue(value) });
        this.widgets.push(widget);
        return widget;
      }
      configure(info) {
        this.inputs[0].link = info.link ?? null;
        this.widgets[0].value = info.widgets_values[0];
        this.onConfigure?.(info);
      }
    }
    ComfyNode.prototype.onExecuted = function onExecuted() { this.originalExecuted = true; return "executed"; };
    ComfyNode.prototype.onConnectionsChange = function onConnectionsChange() { this.originalConnections = true; };
    ComfyNode.prototype.onConfigure = function onConfigure() { this.originalConfigured = true; };
    for (let count = 0; count < window.__registrations; count += 1) {
      for (const extension of window.__extensions) extension.beforeRegisterNodeDef(ComfyNode, { name: "TP_TextBox" });
    }
    window.__create = () => {
      const node = new ComfyNode();
      const constructors = Object.assign({}, ...window.__extensions.map((extension) => extension.getCustomWidgets?.() ?? {}));
      node.made = constructors.TP_TEXT_BOX(node, "text", ["STRING", { default: "", multiline: true }], window.__app);
      document.querySelector("#node").replaceChildren(node.widgets[0].element);
      return node;
    };
    window.__link = (origin, node = window.__node) => {
      node.inputs[0].link = origin === null ? null : 40 + origin;
      if (origin !== null) node.graph.links.set(40 + origin, { id: 40 + origin, origin_id: origin, origin_slot: 0 });
      node.onConnectionsChange(1, 0, origin !== null, null, node.inputs[0]);
    };
    window.__execute = (...texts) => window.__node.onExecuted({ tp_text_box: texts.map((upstream) => ({ upstream })) });
    window.__node = window.__create();
  });
}

const box = (page) => page.locator("#node textarea");
const state = (page) => page.evaluate(() => {
  const element = document.querySelector("#node textarea");
  return { shown: element.value, typed: window.__node.widgets[0].value };
});
const connectedRun = (page, text = UP) => page.evaluate((value) => { window.__link(1); window.__execute(value); }, text);


test("typed text is the value of the widget, and the only thing given to the host", async ({ page }) => {
  await loadHost(page);
  await box(page).fill("typed\ntext");
  expect(await state(page)).toEqual({ shown: "typed\ntext", typed: "typed\ntext" });
  const made = await page.evaluate(() => {
    const { widget, minWidth, minHeight } = window.__node.made;
    return { same: widget === window.__node.widgets[0], type: widget.type, socketless: widget.options.socketless, minWidth, minHeight, lines: widget.options.getMinHeight() };
  });
  expect(made).toEqual({ same: true, type: "TP_TEXT_BOX", socketless: true, minWidth: 400, minHeight: 280, lines: 116 });
});

test("connected text shows after a run while nothing is typed, and is never the value", async ({ page }) => {
  await loadHost(page);
  const usual = await box(page).getAttribute("placeholder");
  await page.evaluate(() => window.__link(1));
  expect(await state(page)).toEqual({ shown: "", typed: "" });
  await expect(box(page)).toHaveAttribute("placeholder", /after a run/);
  expect(await page.evaluate((text) => window.__execute(text), UP)).toBe("executed");
  expect(await state(page)).toEqual({ shown: UP, typed: "" });
  await expect(box(page)).toHaveAttribute("title", /Connected text/);
  await expect(box(page)).toBeEditable();
  expect(await page.locator("#node b").count()).toBe(0);
  await page.evaluate(() => window.__link(null));
  expect(await state(page)).toEqual({ shown: "", typed: "" });
  await expect(box(page)).toHaveAttribute("placeholder", usual);
  await expect(box(page)).toHaveAttribute("title", "");
});

test("typed text hides connected text, survives runs and links, and gives way when erased", async ({ page }) => {
  await loadHost(page);
  await box(page).fill("mine");
  await connectedRun(page);
  for (let run = 0; run < 10; run += 1) {
    await page.evaluate((text) => window.__execute(text), UP);
  }
  expect(await state(page)).toEqual({ shown: "mine", typed: "mine" });
  await box(page).press("Control+A");
  await box(page).press("Delete");
  expect(await state(page)).toEqual({ shown: UP, typed: "" });
  await page.evaluate(() => { window.__node.widgets[0].value = "set by the host"; });
  expect(await state(page)).toEqual({ shown: "set by the host", typed: "set by the host" });
  await page.evaluate(() => window.__link(null));
  expect(await state(page)).toEqual({ shown: "set by the host", typed: "set by the host" });
});

test("a key, a paste and a drop each replace the whole connected text", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "https://host.test" });
  await loadHost(page);
  await connectedRun(page);
  await box(page).focus();
  await page.keyboard.press("Control+Home");
  await page.keyboard.type("abc");
  expect(await state(page)).toEqual({ shown: "abc", typed: "abc" });
  await box(page).fill("");
  expect(await state(page)).toEqual({ shown: UP, typed: "" });
  await page.evaluate(() => navigator.clipboard.writeText("two\nlines"));
  await box(page).press("Control+V");
  expect(await state(page)).toEqual({ shown: "two\nlines", typed: "two\nlines" });
  await box(page).fill("");
  await page.evaluate(() => {
    const source = document.createElement("span");
    source.id = "source";
    source.textContent = "dropped";
    document.body.prepend(source);
    getSelection().selectAllChildren(source);
  });
  await page.locator("#source").dragTo(box(page));
  expect(await state(page)).toEqual({ shown: "dropped", typed: "dropped" });
});

test("delete, cut and an insertion of nothing leave the connected text in place", async ({ page }) => {
  await loadHost(page);
  await connectedRun(page);
  for (const keys of ["Backspace", "Delete", "Control+X", "Control+Backspace"]) {
    await box(page).press("Control+A");
    await box(page).press(keys);
    expect(await state(page), keys).toEqual({ shown: UP, typed: "" });
    // The selection stays too: the keys are refused, not undone.
    expect(await box(page).evaluate((element) => [element.selectionStart, element.selectionEnd]), keys).toEqual([0, UP.length]);
  }
  await page.evaluate(() => document.querySelector("#node textarea").dispatchEvent(new InputEvent("beforeinput", { inputType: "insertText", data: "", cancelable: true })));
  await expect.poll(async () => (await state(page)).shown).toBe(UP);
});

test("an input method replaces the connected text, and an abandoned composition brings it back", async ({ page, context }) => {
  await loadHost(page);
  await connectedRun(page);
  const cdp = await context.newCDPSession(page);
  const compose = (text) => cdp.send("Input.imeSetComposition", { text, selectionStart: text.length, selectionEnd: text.length });
  await box(page).focus();
  await compose("ㄋ");
  await compose("ㄋㄧ");
  // A run that ends now must not disturb the unfinished characters.
  await page.evaluate((text) => window.__execute(text), UP);
  expect((await state(page)).shown).toBe("ㄋㄧ");
  await cdp.send("Input.insertText", { text: "你好" });
  expect(await state(page)).toEqual({ shown: "你好", typed: "你好" });
  await box(page).fill("");
  expect((await state(page)).shown).toBe(UP);
  await compose("ㄋ");
  await compose("");
  await page.locator("#other").focus();
  expect(await state(page)).toEqual({ shown: UP, typed: "" });
});

test("runs without connected text, lists and unknown data", async ({ page }) => {
  await loadHost(page);
  await connectedRun(page);
  for (const data of [undefined, null, {}, { tp_text_box: [] }, { tp_text_box: "x" }, { tp_text_box: [{ upstream: 1 }] }, { tp_text_box: [null] }]) {
    await page.evaluate((value) => window.__node.onExecuted(value), data);
    expect((await state(page)).shown, JSON.stringify(data)).toBe(UP);
  }
  await page.evaluate(() => window.__execute("one", null, "two"));
  expect((await state(page)).shown).toBe("one\ntwo");
  await page.evaluate(() => window.__execute(null));
  expect(await state(page)).toEqual({ shown: "", typed: "" });
});

test("a box left on the page by a replaced node gives way to the new one", async ({ page }) => {
  await loadHost(page);
  await box(page).fill("old");
  const swap = (replaced) => page.evaluate(async (gone) => {
    const old = window.__node;
    const element = old.widgets[0].element;
    window.__node = window.__create();
    document.querySelector("#node").replaceChildren(element);
    old.graph.current = gone ? window.__node : undefined;
    window.__node.configure({ widgets_values: ["restored"] });
    await new Promise((resolve) => setTimeout(resolve, 20));
    return window.__node.widgets[0].element.isConnected;
  }, replaced);
  // A box whose node is still in its graph, as in a copy or another graph with the same number, stays.
  expect(await swap(false)).toBe(false);
  expect(await swap(true)).toBe(true);
  await box(page).fill("typed after an undo");
  expect(await state(page)).toEqual({ shown: "typed after an undo", typed: "typed after an undo" });
});

test("text of a removed or replaced link never shows", async ({ page }) => {
  await loadHost(page);
  await connectedRun(page);
  await page.evaluate(() => window.__link(2));
  expect(await state(page)).toEqual({ shown: "", typed: "" });
  await page.evaluate((text) => { window.__link(null); window.__execute(text); }, UP);
  expect(await state(page)).toEqual({ shown: "", typed: "" });
});

test("a reload in the same page shows the last text of the same source only", async ({ page }) => {
  await loadHost(page);
  await connectedRun(page);
  const reload = (origin, typed = "") => page.evaluate(([origin, typed]) => {
    const { links } = window.__node.graph;
    window.__node = window.__create();
    window.__node.graph.links = links;
    if (!links.has(40 + origin)) links.set(40 + origin, { id: 40 + origin, origin_id: origin, origin_slot: 0 });
    window.__node.configure({ link: 40 + origin, widgets_values: [typed] });
  }, [origin, typed]);
  await reload(1);
  expect(await state(page)).toEqual({ shown: UP, typed: "" });
  await reload(1, "saved");
  expect(await state(page)).toEqual({ shown: "saved", typed: "saved" });
  await reload(2);
  expect(await state(page)).toEqual({ shown: "", typed: "" });
});

for (const [name, background, color] of [["dark", "#222222", BRIGHT], ["light", "#ffffff", DARK], ["light grey", "#c9c9c9", DARK], ["light in a new syntax", "oklch(0.95 0 0)", DARK]]) {
  test(`large green text on a ${name} background`, async ({ page }) => {
    await loadHost(page, { background, size: "16px" });
    await expect(box(page)).toHaveCSS("color", color);
    await expect(box(page)).toHaveCSS("font-size", "20px");
    await connectedRun(page);
    await expect(box(page)).toHaveCSS("color", color);
  });
}

test("size and colour follow the host without a reload, and the style settles", async ({ page }) => {
  await loadHost(page);
  await expect(box(page)).toHaveCSS("font-size", "14px");
  await page.evaluate(() => {
    document.documentElement.style.setProperty("--comfy-textarea-font-size", "12px");
    document.documentElement.style.setProperty("--comfy-input-bg", "#fafafa");
  });
  await expect(box(page)).toHaveCSS("font-size", "16px");
  await expect(box(page)).toHaveCSS("color", DARK);
  const changes = await page.evaluate(async () => {
    let count = 0;
    new MutationObserver((records) => { count += records.length; }).observe(document.head, { childList: true, characterData: true, subtree: true });
    await new Promise((resolve) => setTimeout(resolve, 200));
    return count;
  });
  expect(changes).toBe(0);
});

test("the wheel scrolls long text and otherwise belongs to the canvas, like the middle button", async ({ page }) => {
  await loadHost(page);
  await expect(box(page)).toHaveAttribute("data-capture-wheel", "true");
  await box(page).hover();
  await page.mouse.wheel(0, 100);
  await expect.poll(() => page.evaluate(() => window.__canvas.splice(0))).toEqual([["wheel", "wheel"]]);
  await connectedRun(page, Array.from({ length: 60 }, (_, index) => `row ${index}`).join("\n"));
  await page.mouse.wheel(0, 100);
  await expect.poll(() => box(page).evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
  expect(await page.evaluate(() => window.__canvas.splice(0))).toEqual([]);
  await page.mouse.down({ button: "middle" });
  await page.mouse.move(120, 90);
  await page.mouse.up({ button: "middle" });
  const names = await page.evaluate(() => window.__canvas.map(([name]) => name));
  expect([names[0], names.at(-1), names.includes("move")]).toEqual(["down", "up", true]);
});

test("the host's own handlers run, and a second registration changes nothing", async ({ page }) => {
  await loadHost(page, { registrations: 2 });
  await connectedRun(page);
  await page.evaluate(() => window.__node.configure({ link: 41, widgets_values: ["kept\r\nas saved"] }));
  const result = await page.evaluate(() => [window.__node.originalExecuted, window.__node.originalConnections, window.__node.originalConfigured, window.__node.widgets[0].value, document.querySelectorAll("style").length]);
  expect(result).toEqual([true, true, true, "kept\r\nas saved", 1]);
});
