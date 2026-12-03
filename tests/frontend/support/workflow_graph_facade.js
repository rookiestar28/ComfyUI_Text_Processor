// Authored workflow graph facade, derived from the tier `graph_model` in the host matrix.
// It does not execute the upstream frontend.
// - per_workflow_root_graph (Frontend presentRootGraph.ts, ece3987092): every open workflow
//   keeps its own root graph; showing one swaps app.rootGraph/app.graph, never reconfigures.
// - single_root_reconfigure (floor LGraph.configure assigns the stored id): one graph object;
//   showing a workflow replaces its id and node set in place.
(() => {
  "use strict";

  const MODELS = new Set(["per_workflow_root_graph", "single_root_reconfigure"]);

  function createWorkflowGraphs(app, graphModel) {
    if (!MODELS.has(graphModel)) {
      throw new TypeError(`unknown graph model: ${graphModel}`);
    }
    const workflows = new Map();
    const staleReads = [];
    let single = null;
    let displayedId = null;

    const makeGraph = (id, nodes) => {
      const graph = {
        id,
        events: [],
        getNodeById(nodeId) {
          // A read of a root graph that is not displayed is a stale cached reference.
          if (graph !== app.rootGraph) staleReads.push({ graphId: graph.id, nodeId });
          return graph.nodes.get(nodeId);
        },
        trigger(name, payload) {
          graph.events.push({ graphId: graph.id, name, payload });
        },
      };
      Object.defineProperty(graph, "nodes", { value: nodes, writable: true });
      return graph;
    };

    const graphOf = (workflowId) => {
      const workflow = workflows.get(workflowId);
      if (!workflow) throw new Error(`unknown workflow: ${workflowId}`);
      if (graphModel === "per_workflow_root_graph") return workflow.graph;
      // A hidden workflow has no live graph in the single-root model.
      return displayedId === workflowId ? single : null;
    };

    return Object.freeze({
      graphModel,
      staleReads,
      open(workflowId) {
        if (workflows.has(workflowId)) throw new Error(`workflow already open: ${workflowId}`);
        const nodes = new Map();
        workflows.set(workflowId, {
          nodes,
          graph: graphModel === "per_workflow_root_graph" ? makeGraph(workflowId, nodes) : null,
        });
      },
      show(workflowId) {
        const workflow = workflows.get(workflowId);
        if (!workflow) throw new Error(`unknown workflow: ${workflowId}`);
        let graph = workflow.graph;
        if (graphModel === "single_root_reconfigure") {
          single ??= makeGraph(workflowId, workflow.nodes);
          single.id = workflowId;
          single.nodes = workflow.nodes;
          graph = single;
        }
        displayedId = workflowId;
        app.rootGraph = graph;
        app.graph = graph;
        return graph;
      },
      add(workflowId, node) {
        const workflow = workflows.get(workflowId);
        if (!workflow) throw new Error(`unknown workflow: ${workflowId}`);
        workflow.nodes.set(node.id, node);
        Object.defineProperty(node, "graph", {
          configurable: true,
          enumerable: false,
          get: () => graphOf(workflowId),
        });
        return node;
      },
      node(workflowId, nodeId) {
        return workflows.get(workflowId)?.nodes.get(nodeId);
      },
      graphOf,
      get displayedId() {
        return displayedId;
      },
    });
  }

  Object.defineProperty(window, "TPWorkflowGraphFacade", {
    configurable: false,
    enumerable: false,
    writable: false,
    value: Object.freeze({ createWorkflowGraphs }),
  });
})();
