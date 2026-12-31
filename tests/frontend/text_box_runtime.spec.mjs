import { expect, test } from "@playwright/test";
import fs from "node:fs/promises";


const source = await fs.readFile(new URL("../../web/text_box.js", import.meta.url), "utf8").catch(() => null);
const UP = "上游 <b>one</b>\nline 2";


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
    window.__converted = [];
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
const frame = (page) => page.locator("#node .tp-text-box-frame");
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
  expect(made).toEqual({ same: true, type: "TP_TEXT_BOX", socketless: true, minWidth: 400, minHeight: 280, lines: 128 });
});

test("connected text shows after a run while nothing is typed, and is never the value", async ({ page }) => {
  await loadHost(page);
  const usual = await box(page).getAttribute("placeholder");
  await page.evaluate(() => window.__link(1));
  expect(await state(page)).toEqual({ shown: "", typed: "" });
  await expect(box(page)).toHaveAttribute("placeholder", /after a run/);
  expect(await page.evaluate((text) => window.__execute(text), UP)).toBe("executed");
  expect(await state(page)).toEqual({ shown: UP, typed: "" });
  await expect(frame(page)).toHaveAttribute("title", /Connected text/);
  await expect(box(page)).toBeEditable();
  expect(await page.locator("#node b").count()).toBe(0);
  await page.evaluate(() => window.__link(null));
  expect(await state(page)).toEqual({ shown: "", typed: "" });
  await expect(box(page)).toHaveAttribute("placeholder", usual);
  await expect(frame(page)).toHaveAttribute("title", "");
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

for (const [theme, background] of [["dark", "#222222"], ["light", "#ffffff"]]) {
  test(`large bright green text on black in a ${theme} theme, typed or connected`, async ({ page }) => {
    await loadHost(page, { background });
    for (const text of ["", UP]) {
      await connectedRun(page, text);
      await expect(box(page)).toHaveCSS("color", "rgb(57, 255, 20)");
      await expect(box(page)).toHaveCSS("background-color", "rgb(0, 0, 0)");
      await expect(box(page)).toHaveCSS("font-size", "16px");
    }
  });
}

test("the size follows the text size of the host without a reload", async ({ page }) => {
  await loadHost(page);
  await page.evaluate(() => document.documentElement.style.setProperty("--comfy-textarea-font-size", "14px"));
  await expect(box(page)).toHaveCSS("font-size", "20px");
});

test("the wheel scrolls long text and otherwise belongs to the canvas, like the middle button", async ({ page }) => {
  await loadHost(page);
  await expect(frame(page)).toHaveAttribute("data-capture-wheel", "true");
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

const MD = "# Title\n\nSome **bold** text and `code`.\n\n- one\n- two";
const HTML = "<h1>Title</h1><p>Some <strong>bold</strong> text and <code>code</code>.</p><ul><li>one</li><li>two</li></ul>";
const view = (page) => page.locator("#node .tp-text-box-view");
const convertTo = (page, html) => page.evaluate((value) => { window.__app.extensionManager = { renderMarkdownToHtml: (text) => { window.__converted.push(text); return value; } }; }, html);
const markdownRun = async (page, { html = HTML, text = MD } = {}) => { await convertTo(page, html); await connectedRun(page, text); };

test("connected Markdown shows formatted, and the text box and the value keep their text", async ({ page }) => {
  await loadHost(page);
  await expect(view(page)).toBeHidden();
  await markdownRun(page);
  await expect(view(page)).toBeVisible();
  expect(await view(page).evaluate((element) => element.innerHTML)).toBe(HTML);
  expect(await state(page)).toEqual({ shown: MD, typed: "" });
  expect(await page.evaluate(() => window.__converted)).toEqual([MD]);
  await page.evaluate(() => window.__link(null));
  await expect(view(page)).toBeHidden();
  expect(await view(page).evaluate((element) => element.childNodes.length)).toBe(0);
});

test("typed Markdown never shows formatted, with or without a connection", async ({ page }) => {
  await loadHost(page);
  await convertTo(page, HTML);
  await box(page).fill(MD);
  await expect(view(page)).toBeHidden();
  await connectedRun(page, MD);
  await expect(view(page)).toBeHidden();
  expect(await page.evaluate(() => window.__converted)).toEqual([]);
  await box(page).fill("");
  await expect(view(page)).toBeVisible();
});

const FORMATTED = {
  "heading": "# Title", "deep heading": "text\n###### Title", "bold": "some **bold words** here", "bold in Chinese": "這是**重點**說明", "one bold letter": "**a**",
  "bullets": "- one\n- two", "numbers": "1. one\n2. two", "tasks": "- [ ] todo", "done task": "* [x] done", "quotes": "> one\n> two",
  "link": "see [site](https://example.com/a)", "picture": "![cat](http://example.com/c.png)", "mail": "[me](mailto:a@example.com)", "badge": "[![b](https://a.example/b.svg)](https://a.example)",
  "fence": "```\ncode\n```", "fence with a language": "~~~python\nx = 1\n~~~~", "table": "| a | b |\n| --- | :-: |\n| 1 | 2 |", "bare table": "a | b\n--- | ---\n1 | 2", "CRLF": "text\r\n\r\n## Title\r\n",
};
const PLAIN = {
  "empty line": "\n", "sentence": "a cat, a dog", "wildcards": "__color__ hair, __animals/cat__", "weights": "(masterpiece:1.2), [blue|red], {a|b}", "lora": "<lora:detail:0.8>, best quality",
  "hash tags": "#cat #dog", "one bullet": "- one", "one number": "1. one", "one quote": "> one", "italic": "*soft* light, _calm_", "powers": "2**3**4", "stars": "** not bold **", "open bold": "**never closed",
  "rule": "---", "pipes": "a | b\nc | d", "dashes under text": "title\n-----", "open fence": "```\n# comment\n- a\n- b", "fence with a shorter end": "````\n```\ntext", "rule without a table": "title\n| --- |", "inline ticks": "```a``` text", "relative link": "[a](b/c)", "script link": "[a](javascript:alert(1))", "brackets": "[a] (b)",
};
test("only clear Markdown is converted", async ({ page }) => {
  await loadHost(page);
  await convertTo(page, "<p>formatted</p>");
  for (const [cases, formatted] of [[FORMATTED, true], [PLAIN, false]]) {
    for (const [name, text] of Object.entries(cases)) {
      await connectedRun(page, text);
      expect(await view(page).isVisible(), name).toBe(formatted);
    }
  }
});

test("hostile and very long text is judged in no time", async ({ page }) => {
  await loadHost(page);
  await convertTo(page, "<p>formatted</p>");
  const slow = await page.evaluate(() => {
    const n = 99000;
    window.__link(1);
    const texts = ["`".repeat(n), "[".repeat(n), "[a](".repeat(n / 4), "**a ".repeat(n / 4), `**a${" ".repeat(n - 9)}`, `|-${" ".repeat(n - 9)}x`, `| a |\n${"|-".repeat(n / 2 - 9)}x`, `#${" ".repeat(n)}`, `- ${" ".repeat(n)}`, "> ".repeat(n / 2), `${" ".repeat(n)}- a`, "*".repeat(n), "~~~\n".repeat(1) + "a\n".repeat(n / 2)];
    return texts.map((text, index) => { const start = performance.now(); window.__execute(text); return [index, Math.round(performance.now() - start)]; }).filter(([, time]) => time > 1000);
  });
  expect(slow).toEqual([]);
  await connectedRun(page, `# Title\n${"a".repeat(100000)}`);
  await expect(view(page)).toBeHidden();
});

test("without a working converter the source shows", async ({ page }) => {
  await loadHost(page);
  for (const manager of [undefined, "none", "throws", "empty"]) {
    await page.evaluate((kind) => {
      const convert = { none: undefined, throws: () => { throw new Error("no"); }, empty: () => "<style>a{}</style> " }[kind];
      window.__app.extensionManager = kind === undefined ? undefined : { renderMarkdownToHtml: convert };
      window.__link(1);
    }, manager);
    await page.evaluate((text) => window.__execute(text), MD);
    await expect(view(page), manager).toBeHidden();
    expect(await state(page), manager).toEqual({ shown: MD, typed: "" });
  }
});

test("nothing but allowed elements enters the page, and nothing is loaded", async ({ page }) => {
  const asked = [];
  page.on("request", (request) => asked.push(request.url()));
  await loadHost(page);
  const before = asked.length;
  await markdownRun(page, { html: `<style>body{display:none}</style><h1 id="node" class="x" style="position:fixed" onclick="window.__hit=1">T</h1>
<p>a<img src="https://evil.test/p.png?d=1" alt="cat" onerror="window.__hit=1"><img src="b.png"><video src="https://evil.test/v.mp4" autoplay></video><iframe src="https://evil.test/"></iframe><svg><a href="https://evil.test/s">s</a></svg></p>
<script>window.__hit=1</script><form action="https://evil.test/"><input name="q"><button>go</button></form><custom-tag>kept text</custom-tag>
<p><a href="https://ok.test/?a=1&amp;b=2" onclick="x()" style="top:0">ok <img src="https://evil.test/i.png" alt="pic"></a> <a href="javascript:window.__hit=1">js</a> <a href="data:text/html,x">data</a> <a href="/view">rel</a></p>
<ul><li><input type="checkbox" checked disabled> done</li><li><input type="checkbox" disabled> todo</li></ul><ol start="3"><li>three</li></ol>
<table><thead><tr><th align="right" style="position:fixed">h</th></tr></thead></table><details open ontoggle="window.__hit=1"><summary>s</summary>d</details><!-- c -->` });
  await expect(view(page)).toBeVisible();
  await page.waitForTimeout(100);
  const found = await view(page).evaluate((element) => ({
    names: [...new Set([...element.querySelectorAll("*")].map((part) => part.localName))].sort(),
    attributes: [...element.querySelectorAll("*")].flatMap((part) => [...part.attributes].map(({ name, value }) => `${part.localName} ${name}=${value}`)),
    text: element.textContent.replace(/\s+/g, " ").trim(),
    hit: window.__hit,
    styles: document.querySelectorAll("style").length,
  }));
  const link = (href) => [`a href=${href}`, `a title=${href}`, "a target=_blank", "a rel=noopener noreferrer"];
  expect(found.names).toEqual(["a", "details", "h1", "li", "ol", "p", "span", "summary", "table", "th", "thead", "tr", "ul"]);
  expect(found.attributes).toEqual([...link("https://evil.test/p.png?d=1"), ...link("https://ok.test/?a=1&b=2"), "ol start=3", "th style=text-align: right;", "details open="]);
  expect(found.text).toBe("T acatimage gokept text ok pic js data rel ☑ done☐ todothree hsd");
  expect([found.hit, found.styles, asked.length - before]).toEqual([undefined, 1, 0]);
  await expect(page.locator("body")).toBeVisible();
});

test("a click, then a key, a paste or an input method replaces the formatted text", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "https://host.test" });
  await loadHost(page);
  await markdownRun(page);
  const cdp = await context.newCDPSession(page);
  const back = async () => { await box(page).fill(""); await expect(view(page)).toBeVisible(); await page.locator("#other").focus(); await view(page).click({ position: { x: 300, y: 180 } }); await expect(box(page)).toBeFocused(); await expect(view(page)).toBeVisible(); };
  await back();
  await page.keyboard.press("Delete");
  await expect(view(page)).toBeVisible();
  await page.keyboard.press("Control+A");
  await page.keyboard.press("Control+C");
  expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r/g, "")).toBe(MD);
  await page.keyboard.type("abc");
  await expect(view(page)).toBeHidden();
  expect(await state(page)).toEqual({ shown: "abc", typed: "abc" });
  await back();
  await page.evaluate(() => navigator.clipboard.writeText("**pasted**"));
  await page.keyboard.press("Control+V");
  await expect(view(page)).toBeHidden();
  expect(await state(page)).toEqual({ shown: "**pasted**", typed: "**pasted**" });
  await back();
  await cdp.send("Input.imeSetComposition", { text: "ㄋㄧ", selectionStart: 2, selectionEnd: 2 });
  await expect(view(page)).toBeHidden();
  await page.evaluate((text) => window.__execute(text), MD);
  await expect(view(page)).toBeHidden();
  await cdp.send("Input.insertText", { text: "你好" });
  expect(await state(page)).toEqual({ shown: "你好", typed: "你好" });
  await back();
  await page.evaluate(() => {
    const source = document.createElement("span");
    source.id = "source";
    source.textContent = "dropped";
    document.body.prepend(source);
    getSelection().selectAllChildren(source);
  });
  // Files belong to the host, which opens a workflow from them.
  expect(await view(page).evaluate((element) => {
    const data = new DataTransfer();
    data.items.add(new File(["{}"], "workflow.json"));
    data.setData("text/plain", "name");
    return ["dragover", "drop"].map((type) => element.dispatchEvent(new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true })));
  })).toEqual([true, true]);
  await expect(view(page)).toBeVisible();
  await page.locator("#source").dragTo(view(page));
  await expect(view(page)).toBeHidden();
  expect(await state(page)).toEqual({ shown: "dropped", typed: "dropped" });
  await back();
});

test("a selection of formatted text can be copied, survives an equal run, and hands keys to the text box", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: "https://host.test" });
  await loadHost(page);
  await markdownRun(page);
  await page.evaluate(() => {
    window.__keys = [];
    document.addEventListener("copy", (event) => { event.clipboardData.setData("text/plain", "NODE"); event.preventDefault(); });
    document.addEventListener("keydown", (event) => window.__keys.push(event.key));
  });
  const selectTitle = async () => { await view(page).locator("h1").dblclick({ position: { x: 20, y: 12 } }); expect(await page.evaluate(() => getSelection().toString().trim())).toBe("Title"); };
  await selectTitle();
  await expect(box(page)).not.toBeFocused();
  await page.evaluate((text) => window.__execute(text), MD);
  expect(await page.evaluate(() => getSelection().toString().trim())).toBe("Title");
  await page.keyboard.press("Control+C");
  expect((await page.evaluate(() => navigator.clipboard.readText())).trim()).toBe("Title");
  await page.keyboard.press("Control+Enter");
  await page.keyboard.press("Delete");
  await expect(box(page)).toBeFocused();
  await expect(view(page)).toBeVisible();
  // Delete would remove the node and Ctrl+C would copy it; Ctrl+Enter belongs to the host.
  expect((await page.evaluate(() => window.__keys)).filter((key) => key !== "Control")).toEqual(["Enter"]);
  await selectTitle();
  await page.keyboard.type("xy");
  expect(await state(page)).toEqual({ shown: "xy", typed: "xy" });
});

test("a link does not start typing, and leaving the box takes the focus away", async ({ page }) => {
  await loadHost(page);
  await markdownRun(page, { html: '<p><a href="https://ok.test/">site</a></p>' });
  await page.evaluate(() => document.addEventListener("click", (event) => event.preventDefault()));
  await view(page).locator("a").click();
  await expect(box(page)).not.toBeFocused();
  await page.keyboard.press("Enter");
  await expect(view(page)).toBeVisible();
  expect(await state(page)).toEqual({ shown: MD, typed: "" });
  await view(page).click({ position: { x: 300, y: 180 } });
  await expect(box(page)).toBeFocused();
  await page.evaluate(() => window.__node.widgets[0].element.blur());
  await expect(box(page)).not.toBeFocused();
});

test("the wheel scrolls long formatted text and otherwise belongs to the canvas", async ({ page }) => {
  await loadHost(page);
  await markdownRun(page, { html: "<p>short</p>", text: `${MD}${"\n".repeat(30)}` });
  await view(page).hover();
  await page.mouse.wheel(0, 100);
  await expect.poll(() => page.evaluate(() => window.__canvas.splice(0))).toEqual([["wheel", "wheel"]]);
  await markdownRun(page, { html: "<p>row</p>".repeat(60), text: `${MD}\n\nmore` });
  await page.mouse.wheel(0, 100);
  await expect.poll(() => view(page).evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
  expect(await page.evaluate(() => window.__canvas.splice(0))).toEqual([]);
  await markdownRun(page, { html: "<p>row</p>".repeat(60), text: `${MD}\n\nother` });
  expect(await view(page).evaluate((element) => element.scrollTop)).toBe(0);
  await page.mouse.down({ button: "middle" });
  await page.mouse.up({ button: "middle" });
  expect(await page.evaluate(() => window.__canvas.map(([name]) => name))).toEqual(["down", "up"]);
});

test("formatted text has the size and the colours of the box, and covers it", async ({ page }) => {
  await loadHost(page, { background: "#ffffff" });
  await markdownRun(page);
  await expect(view(page)).toHaveCSS("color", "rgb(57, 255, 20)");
  await expect(view(page)).toHaveCSS("background-color", "rgb(0, 0, 0)");
  await expect(view(page)).toHaveCSS("font-size", "16px");
  await expect(view(page).locator("h1")).toHaveCSS("font-size", "25.6px");
  await expect(view(page).locator("ul")).toHaveCSS("list-style-type", "disc");
  await expect(view(page).locator("code")).toHaveCSS("background-color", "rgb(12, 43, 12)");
  expect(await view(page).boundingBox()).toEqual(await box(page).boundingBox());
});
