import { expect, test } from "@playwright/test";
import fs from "node:fs/promises";


const source = await fs.readFile(new URL("../../web/advanced_text_filter.js", import.meta.url), "utf8").catch(() => null);
const contracts = JSON.parse(await fs.readFile(new URL("../fixtures/node_contracts_v1.json", import.meta.url), "utf8"));
const inputs = contracts.nodes.AdvancedTextFilter;
const SAVED = [...inputs.required, ...inputs.optional].filter((input) => input.widget).map((input) => input.name);
const ADDED = ["insert_text", "insert_on_new_line"];
const OLD = SAVED.filter((name) => !ADDED.includes(name));
const SHOWN = OLD.flatMap((name) => (name === "replace_with_text" ? [name, ...ADDED] : [name]));

// The two ways in which hosts restore values, read from Frontend 1.43.18 and 1.60.3.
const HOSTS = ["by position", "by name"];


async function loadHost(page, restore) {
  expect(source, "web/advanced_text_filter.js exists").not.toBeNull();
  await page.route("https://host.test/**", async (route) => {
    const { pathname } = new URL(route.request().url());
    const bodies = {
      "/": ["text/html", "<!doctype html><title>synthetic host</title>"],
      "/scripts/app.js": ["text/javascript", "export const app = window.__app;"],
      "/extensions/ComfyUI_Text_Processor/advanced_text_filter.js": ["text/javascript", source],
    };
    if (!bodies[pathname]) {
      return route.abort();
    }
    return route.fulfill({ contentType: bodies[pathname][0], body: bodies[pathname][1] });
  });
  await page.goto("https://host.test/");
  await page.evaluate(({ byName }) => {
    window.__extensions = [];
    window.__app = { registerExtension: (extension) => window.__extensions.push(extension) };
    window.__createNode = (names, { name = "AdvancedTextFilter", registrations = 1 } = {}) => {
      class LGraphNode {
        configure(info) {
          this.configured = info;
          let index = 0;
          for (const widget of this.widgets ?? []) {
            if (widget.serialize === false) {
              continue;
            }
            const at = index++;
            if (byName && info.widgets_values_named) {
              if (Object.hasOwn(info.widgets_values_named, widget.name)) {
                widget.value = info.widgets_values_named[widget.name];
              }
            } else if (at < (info.widgets_values?.length ?? 0)) {
              widget.value = info.widgets_values[at];
            }
          }
          this.onConfigure?.(info);
          return "configured";
        }

        serialize() {
          const saved = this.widgets.filter((widget) => widget.serialize !== false);
          const data = { type: name, widgets_values: saved.map((widget) => widget.value) };
          if (byName) {
            data.widgets_values_named = Object.fromEntries(saved.map((widget) => [widget.name, widget.value]));
          }
          this.onSerialize?.(data);
          return JSON.parse(JSON.stringify(data));
        }
      }
      class ComfyNode extends LGraphNode {}
      ComfyNode.prototype.onNodeCreated = function onNodeCreated() {
        this.originalCreated = true;
        return "created";
      };
      ComfyNode.prototype.onSerialize = function onSerialize(data) {
        data.originalSerialized = true;
      };
      for (let count = 0; count < registrations; count += 1) {
        for (const extension of window.__extensions) {
          extension.beforeRegisterNodeDef(ComfyNode, { name });
        }
      }
      const node = new ComfyNode();
      if (names) {
        node.widgets = names.map((widget) => ({ name: widget, value: `default ${widget}` }));
      }
      node.createdResult = node.onNodeCreated();
      return node;
    };
    window.__names = (node) => node.widgets.map((widget) => widget.name);
    window.__values = (node) => Object.fromEntries(node.widgets.map((widget) => [widget.name, widget.value]));
  }, { byName: restore === "by name" });
  await page.evaluate(() => import("https://host.test/extensions/ComfyUI_Text_Processor/advanced_text_filter.js"));
}


for (const restore of HOSTS) {
  test(`${restore}: the insert fields show directly below replace_with_text`, async ({ page }) => {
    await loadHost(page, restore);
    const result = await page.evaluate((names) => {
      const node = window.__createNode(names);
      const list = node.widgets;
      return { names: window.__names(node), same: list === node.widgets, created: node.createdResult, original: node.originalCreated };
    }, SAVED);
    expect(result).toEqual({ names: SHOWN, same: true, created: "created", original: true });
  });

  for (const added of [[], ADDED.slice(0, 1)]) {
  test(`${restore}: a workflow saved with ${OLD.length + added.length} values keeps every value in its field`, async ({ page }) => {
    const old = [...OLD, ...added];
    await loadHost(page, restore);
    const result = await page.evaluate(({ saved, old }) => {
      const node = window.__createNode(saved);
      const info = { type: "AdvancedTextFilter", widgets_values: old.map((name) => `saved ${name}`) };
      const before = JSON.stringify(info);
      const returned = node.configure(info);
      return { values: window.__values(node), returned, untouched: JSON.stringify(info) === before };
    }, { saved: SAVED, old });
    expect(result.values).toEqual(
      Object.fromEntries(SAVED.map((name) => [name, `${old.includes(name) ? "saved" : "default"} ${name}`])),
    );
    expect(result.returned).toBe("configured");
    expect(result.untouched).toBe(true);
  });
  }

  test(`${restore}: saved data keeps the insert fields last and comes back unchanged`, async ({ page }) => {
    await loadHost(page, restore);
    const result = await page.evaluate((names) => {
      const first = window.__createNode(names);
      for (const widget of first.widgets) {
        widget.value = `new ${widget.name}`;
      }
      const data = first.serialize();
      const second = window.__createNode(names);
      second.configure(data);
      return { data, values: window.__values(second), again: second.serialize(), names: window.__names(second) };
    }, SAVED);
    expect(result.data.widgets_values).toEqual(SAVED.map((name) => `new ${name}`));
    expect(result.data.originalSerialized).toBe(true);
    expect(result.values).toEqual(Object.fromEntries(SAVED.map((name) => [name, `new ${name}`])));
    expect(result.again).toEqual(result.data);
    expect(result.names).toEqual(SHOWN);
  });
}


test("a second registration of the same node type changes nothing more", async ({ page }) => {
  await loadHost(page, "by position");
  const result = await page.evaluate((names) => {
    const node = window.__createNode(names, { registrations: 2 });
    return { names: window.__names(node), values: node.serialize().widgets_values };
  }, SAVED);
  expect(result).toEqual({ names: SHOWN, values: SAVED.map((name) => `default ${name}`) });
});


test("a widget of another extension keeps its place and value", async ({ page }) => {
  await loadHost(page, "by position");
  const result = await page.evaluate((saved) => {
    const node = window.__createNode([...saved, "foreign"]);
    const data = node.serialize();
    const second = window.__createNode([...saved, "foreign"]);
    for (const widget of second.widgets) widget.value = "changed";
    second.configure(data);
    return { data: data.widgets_values, values: window.__values(second), last: window.__names(second).at(-1) };
  }, SAVED);
  const all = [...SAVED, "foreign"];
  expect(result.data).toEqual(all.map((name) => `default ${name}`));
  expect(result.values).toEqual(Object.fromEntries(all.map((name) => [name, `default ${name}`])));
  expect(result.last).toBe("foreign");
});


test("other nodes, missing fields and unusual data are left alone", async ({ page }) => {
  await loadHost(page, "by position");
  const result = await page.evaluate(({ saved, old }) => {
    const values = (names) => names.map((name) => `saved ${name}`);
    const other = window.__createNode(saved, { name: "SomeOtherNode" });
    const older = window.__createNode(old);
    older.configure({ widgets_values: values(old) });
    const bare = window.__createNode(null);
    bare.configure({});
    const node = window.__createNode(saved);
    node.configure({});
    node.configure({ widgets_values: null });
    const defaults = window.__values(node);
    node.configure({ widgets_values: values(saved.slice(0, 3)) });
    return {
      other: window.__names(other),
      otherSaved: other.serialize().widgets_values,
      older: older.serialize().widgets_values,
      bare: bare.widgets === undefined,
      defaults,
      short: window.__values(node),
    };
  }, { saved: SAVED, old: OLD });
  const defaults = Object.fromEntries(SAVED.map((name) => [name, `default ${name}`]));
  expect(result).toEqual({
    other: SAVED,
    otherSaved: SAVED.map((name) => `default ${name}`),
    older: OLD.map((name) => `saved ${name}`),
    bare: true,
    defaults,
    short: { ...defaults, ...Object.fromEntries(SAVED.slice(0, 3).map((name) => [name, `saved ${name}`])) },
  });
});
