// Workflow graph facades derived from each tier's pinned graph_model; no upstream code executes.
import { expect, test } from "@playwright/test";
import { eventPayload, hostMatrix, installWorkflowFacade, loadExtension } from "./seed_host_harness.mjs";

async function openTwoWorkflows(page, tier) {
  await loadExtension(page, tier);
  await installWorkflowFacade(page);
  await page.evaluate((model) => {
    const host = window.__host;
    const facade = window.TPWorkflowGraphFacade.createWorkflowGraphs(host.app, model);
    const make = (workflowId, nodeId, values) => {
      const node = window.__makeNode(nodeId, values);
      host.nodes.delete(node.id);
      return facade.add(workflowId, node);
    };
    // Node IDs are workflow-local, so both workflows use the same IDs.
    for (const workflowId of ["workflow-a", "workflow-b"]) {
      facade.open(workflowId);
      make(workflowId, "1", { value: "0", last_seed: "0" });
      make(workflowId, "2", { seed: 7 });
    }
    window.__facade = facade;
    window.__id = (value) => (host.tierId === "desktop_floor" ? Number(value) : value);
    window.__workflowValues = (workflowId) => ["1", "2"]
      .map((nodeId) => facade.node(workflowId, window.__id(nodeId)))
      .map((node) => node.widgets.map((widget) => widget.value));
  }, tier.graph_model);
}

for (const tier of hostMatrix.tiers) {
  test(`${tier.id}: seed readback resolves the root graph displayed at event time`, async ({ page }) => {
    await openTwoWorkflows(page, tier);
    const result = await page.evaluate((payload) => {
      const facade = window.__facade;
      facade.show("workflow-a");
      facade.show("workflow-b");
      facade.show("workflow-a");
      window.__dispatchSeed(payload);
      return {
        a: window.__workflowValues("workflow-a"),
        b: window.__workflowValues("workflow-b"),
        stale: facade.staleReads.length,
        rootId: window.__host.app.rootGraph.id,
      };
    }, eventPayload());
    expect(result).toEqual({
      a: [["4294967295", "4294967295"], [4294967295]],
      b: [["0", "0"], [7]],
      stale: 0,
      rootId: "workflow-a",
    });
  });

  if (tier.graph_model === "per_workflow_root_graph") {
    test(`${tier.id}: a hidden workflow graph is never read and survives switches unchanged`, async ({ page }) => {
      await openTwoWorkflows(page, tier);
      const result = await page.evaluate((payload) => {
        const facade = window.__facade;
        const a = facade.show("workflow-a");
        const nodeA = facade.node("workflow-a", window.__id("1"));
        facade.show("workflow-b");
        // Which workflow receives the values is F31's contract; T15 pins only the reads.
        window.__dispatchSeed(payload);
        const reshown = facade.show("workflow-a");
        return {
          a: window.__workflowValues("workflow-a"),
          stale: facade.staleReads.length,
          sameGraph: reshown === a,
          sameNode: facade.node("workflow-a", window.__id("1")) === nodeA && nodeA.graph === a,
        };
      }, eventPayload());
      expect(result).toEqual({ a: [["0", "0"], [7]], stale: 0, sameGraph: true, sameNode: true });
    });

    test(`${tier.id}: negative control detects a stale cached root graph read`, async ({ page }) => {
      await openTwoWorkflows(page, tier);
      const result = await page.evaluate(() => {
        const facade = window.__facade;
        const cached = facade.show("workflow-a");
        facade.show("workflow-b");
        const node = cached.getNodeById(window.__id("1"));
        return { found: node === facade.node("workflow-a", window.__id("1")), stale: facade.staleReads };
      });
      expect(result.found).toBe(true);
      expect(result.stale).toEqual([{ graphId: "workflow-a", nodeId: tier.id === "desktop_floor" ? 1 : "1" }]);
    });
  } else {
    test(`${tier.id}: a workflow switch reconfigures the single root graph in place`, async ({ page }) => {
      await openTwoWorkflows(page, tier);
      const result = await page.evaluate(() => {
        const facade = window.__facade;
        const cached = facade.show("workflow-a");
        const nodeA = facade.node("workflow-a", window.__id("1"));
        facade.show("workflow-b");
        return {
          sameObject: cached === window.__host.app.rootGraph,
          id: cached.id,
          readsB: cached.getNodeById(window.__id("1")) === facade.node("workflow-b", window.__id("1")),
          hiddenGraph: nodeA.graph,
          stale: facade.staleReads.length,
        };
      });
      expect(result).toEqual({ sameObject: true, id: "workflow-b", readsB: true, hiddenGraph: null, stale: 0 });
    });
  }
}

test("facade rejects an unknown graph model", async ({ page }) => {
  await loadExtension(page, hostMatrix.tiers[0]);
  await installWorkflowFacade(page);
  const message = await page.evaluate(() => {
    try {
      window.TPWorkflowGraphFacade.createWorkflowGraphs(window.__host.app, "shared_graph");
      return "accepted";
    } catch (error) {
      return error.message;
    }
  });
  expect(message).toBe("unknown graph model: shared_graph");
});
