import { DEFAULT_NODE_AGENT_PORT, NODE_AGENT_IPC, type NodeAgentAPI, type NodeAgentStatus } from '../api/nodeAgent';
import { CLUSTER_IPC, type ClusterAPI } from '../api/cluster';
import type { InferenceNode } from '../api/nodes';
import { desktopWindowAuthority, waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

const UNAVAILABLE: NodeAgentStatus = {
  available: false,
  reportsAvailable: false,
  inventoryOnly: true,
  enabled: false,
  running: false,
  address: null,
  port: DEFAULT_NODE_AGENT_PORT,
  endpoint: null,
  certificatePin: null,
  interfaces: [],
  controllers: [],
  error: 'Answering as an inference node is unavailable in standalone Antimatter.',
};

async function owner(): Promise<string | undefined> {
  const current = desktopWindowAuthority();
  if (current) return current;
  const native = (window as Window & { webkit?: { messageHandlers?: { nilwebview?: unknown } } })
    .webkit?.messageHandlers?.nilwebview;
  return native ? waitForDesktopWindowAuthority() : undefined;
}

async function trusted<T>(channel: string, ...args: unknown[]): Promise<T> {
  return invoke<T>(channel, await waitForDesktopWindowAuthority(), ...args);
}

export const inferenceNodes: NodeAgentAPI = {
  async status() {
    const authority = await owner();
    return authority ? invoke(NODE_AGENT_IPC.status, authority) : UNAVAILABLE;
  },
  async listPaired() {
    const authority = await owner();
    return authority ? invoke(NODE_AGENT_IPC.listPaired, authority) : [];
  },
  pair: (code) => trusted(NODE_AGENT_IPC.pair, code),
  forget: (key) => trusted(NODE_AGENT_IPC.forget, key),
  configure: (patch) => trusted(NODE_AGENT_IPC.configure, patch),
  createPairingOffer: (scopes) => trusted(NODE_AGENT_IPC.createPairingOffer, scopes),
  copyPairingCode: (offerId) => trusted(NODE_AGENT_IPC.copyPairingCode, offerId),
  cancelPairingOffer: (offerId) => trusted(NODE_AGENT_IPC.cancelPairingOffer, offerId),
  revokeController: (id) => trusted(NODE_AGENT_IPC.revokeController, id),
};

export function observeNodeAgentStatus(listener: (status: NodeAgentStatus) => void): () => void {
  let active = true;
  let timer: number | undefined;
  let previous = '';
  const refresh = async () => {
    try {
      const status = await inferenceNodes.status();
      const next = JSON.stringify(status);
      if (active && next !== previous) {
        previous = next;
        listener(status);
      }
    } catch { /* Keep the last trusted status while the window reconnects. */ }
    finally {
      if (active) timer = window.setTimeout(() => void refresh(), 800);
    }
  };
  void refresh();
  return () => { active = false; window.clearTimeout(timer); };
}

export async function listInferenceNodes(): Promise<InferenceNode[]> {
  const authority = await owner();
  return authority ? invoke('nodes:list', authority) : [];
}

export const inferenceCluster: ClusterAPI = {
  async snapshot() {
    const authority = await owner();
    return authority ? invoke(CLUSTER_IPC.snapshot, authority)
      : { nodes: [], actions: [], observedAt: Date.now(), inventoryOnly: true };
  },
  action: (node, input) => trusted(CLUSTER_IPC.action, node, input),
};
