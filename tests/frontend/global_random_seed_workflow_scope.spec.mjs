// Seed readback scoped to the queuing workflow, on each tier's pinned graph model.
// Authored facades only; no upstream frontend code executes.
import { expect, test } from "@playwright/test";
import { eventPayload, hostMatrix, installWorkflowFacade, loadExtension } from "./seed_host_harness.mjs";

const QUEUED = "6f1c2b0e-4c1a-4f8e-9a51-0b4c1d2e3f40";
const OTHER = "0d9e8f7a-6b5c-4d3e-8f2a-1b0c9d8e7f6a";

async function openWorkflows(page, tier) {
  await loadExtension(page, tier);
  await installWorkflowFacade(page);
  await page.evaluate(({ model, ids }) => {
    const host = window.__host;
    const facade = window.TPWorkflowGraphFacade.createWorkflowGraphs(host.app, model);
    // Node IDs are workflow-local, so both workflows use the same IDs.
    for (const workflowId of ids) {
      facade.open(workflowId);
      for (const [nodeId, values] of [["1", { value: "0", last_seed: "0" }], ["2", { seed: 7 }]]) {
        const node = window.__makeNode(nodeId, values);
        host.nodes.delete(node.id);
        facade.add(workflowId, node);
      }
    }
    const id = (value) => (host.tierId === "desktop_floor" ? Number(value) : value);
    window.__facade = facade;
    window.__snapshot = () => Object.fromEntries(ids.map((workflowId) => [workflowId, ["1", "2"].map((nodeId) => {
      const node = facade.node(workflowId, id(nodeId));
      return node.widgets.map((widget) => [widget.value, widget.callbackCount, widget.state.value]);
    })]));
  }, { model: tier.graph_model, ids: [QUEUED, OTHER] });
}

const UNCHANGED = [[["0", 0, "0"], ["0", 0, "0"]], [[7, 0, 7]]];
const WRITTEN = [[["4294967295", 1, "4294967295"], ["4294967295", 1, "4294967295"]], [[4294967295, 1, 4294967295]]];

function written(tier) {
  // The legacy widget facade keeps the initial state object; only value is live.
  return tier.widget_facade === "state_backed"
    ? WRITTEN
    : [[["4294967295", 1, "0"], ["4294967295", 1, "0"]], [[4294967295, 1, 7]]];
}

for (const tier of hostMatrix.tiers) {
  test(`${tier.id}: readback for the displayed queuing workflow updates only that workflow`, async ({ page }) => {
    await openWorkflows(page, tier);
    const result = await page.evaluate((payload) => {
      window.__facade.show(payload.root_graph_id);
      window.__dispatchSeed(payload);
      return window.__snapshot();
    }, eventPayload({ root_graph_id: QUEUED }));
    expect(result).toEqual({ [QUEUED]: written(tier), [OTHER]: UNCHANGED });
  });

  test(`${tier.id}: readback after a switch to another workflow writes nothing`, async ({ page }) => {
    await openWorkflows(page, tier);
    const result = await page.evaluate(({ payload, other }) => {
      window.__facade.show(payload.root_graph_id);
      window.__facade.show(other);
      window.__dispatchSeed(payload);
      return { snapshot: window.__snapshot(), displayed: window.__host.app.rootGraph.id, stale: window.__facade.staleReads.length };
    }, { payload: eventPayload({ root_graph_id: QUEUED }), other: OTHER });
    expect(result).toEqual({ snapshot: { [QUEUED]: UNCHANGED, [OTHER]: UNCHANGED }, displayed: OTHER, stale: 0 });
  });

  test(`${tier.id}: an event without workflow identity keeps the legacy displayed-graph behavior`, async ({ page }) => {
    await openWorkflows(page, tier);
    const result = await page.evaluate(({ payload, other }) => {
      window.__facade.show(other);
      window.__dispatchSeed(payload);
      return window.__snapshot();
    }, { payload: eventPayload(), other: OTHER });
    expect(result).toEqual({ [QUEUED]: UNCHANGED, [OTHER]: written(tier) });
  });
}

test("malformed root graph identities reject the whole event", async ({ page }) => {
  const tier = hostMatrix.tiers.find((entry) => entry.graph_model === "per_workflow_root_graph");
  await openWorkflows(page, tier);
  const result = await page.evaluate(({ payloads, queued }) => {
    window.__facade.show(queued);
    for (const payload of payloads) window.__dispatchSeed(payload);
    return window.__snapshot();
  }, {
    queued: QUEUED,
    payloads: [
      eventPayload({ root_graph_id: "" }),
      eventPayload({ root_graph_id: "g".repeat(257) }),
      eventPayload({ root_graph_id: 7 }),
      eventPayload({ root_graph_id: { id: QUEUED } }),
      eventPayload({ root_graph_id: [QUEUED] }),
      (({ root_graph_id: _omitted, ...rest }) => rest)(eventPayload({ root_graph_id: QUEUED })),
      { ...eventPayload({ root_graph_id: QUEUED }), workflow_id: QUEUED },
    ],
  });
  expect(result).toEqual({ [QUEUED]: UNCHANGED, [OTHER]: UNCHANGED });
});

test("a 256-character identity and nested instance paths resolve behind the gate", async ({ page }) => {
  const tier = hostMatrix.tiers.find((entry) => entry.graph_model === "per_workflow_root_graph");
  const longId = "g".repeat(256);
  await loadExtension(page, tier);
  await installWorkflowFacade(page);
  const result = await page.evaluate(({ payload, longId }) => {
    const host = window.__host;
    const facade = window.TPWorkflowGraphFacade.createWorkflowGraphs(host.app, "per_workflow_root_graph");
    const graph = () => ({ nodes: new Map(), getNodeById(id) { return this.nodes.get(id); } });
    const add = (container, id, values) => {
      const node = window.__makeNode("999", values);
      host.nodes.delete(node.id);
      node.id = id;
      container.nodes.set(id, node);
      return node;
    };
    const values = (node) => node.widgets.map((widget) => widget.value);
    const nodes = {};
    for (const workflowId of [longId, "other"]) {
      facade.open(workflowId);
      const inner = graph();
      facade.add(workflowId, { id: "10", isSubgraphNode: () => true, subgraph: inner });
      nodes[workflowId] = [add(inner, "controller", { value: "0", last_seed: "0" }), add(inner, "target", { seed: 1 })];
    }
    facade.show("other");
    window.__dispatchSeed(payload);
    const hidden = nodes[longId].map(values);
    facade.show(longId);
    window.__dispatchSeed(payload);
    return { hidden, shown: nodes[longId].map(values), other: nodes.other.map(values) };
  }, { longId, payload: eventPayload({ root_graph_id: longId, controller_id: "10:controller",
    targets: [{ node_id: "10:target", inputs: [{ name: "seed", seed: "4294967295" }] }] }) });
  expect(result).toEqual({
    hidden: [["0", "0"], [1]],
    shown: [["4294967295", "4294967295"], [4294967295]],
    other: [["0", "0"], [1]],
  });
});
