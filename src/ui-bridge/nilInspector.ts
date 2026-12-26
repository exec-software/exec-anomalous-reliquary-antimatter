import type { NyModuleInspection } from '../api/nyInspector';
import { invoke } from './transport';
import { currentEditorWorkspace } from './workspace';

type InspectionReply = { done: false; chunk?: never; next?: never }
  | { done: boolean; chunk: string; next: number };

const maxReportBytes = 16 * 1024 * 1024;

export async function inspectNilModule(path: string): Promise<NyModuleInspection> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open a Code workspace first.');
  const verifyWorkspace = () => {
    const current = currentEditorWorkspace();
    if (current?.root !== workspace.root || current.identity !== workspace.identity || current.threadId !== workspace.threadId) {
      throw new Error('The Code workspace changed.');
    }
  };
  const receipt = await invoke<string>('nil-inspect:start', workspace.root, workspace.threadId ?? '', workspace.identity, path);
  const deadline = performance.now() + 30_000;
  const encoder = new TextEncoder();
  const chunks: string[] = [];
  let offset = 0;
  while (performance.now() < deadline) {
    verifyWorkspace();
    const reply = await invoke<InspectionReply>('nil-inspect:poll', receipt, offset);
    verifyWorkspace();
    if (reply.chunk === undefined) {
      await new Promise<void>((resolve) => window.setTimeout(resolve, 65));
      continue;
    }
    if (reply.next !== offset + encoder.encode(reply.chunk).byteLength || reply.next <= offset || reply.next > maxReportBytes) {
      throw new Error('The NIL inspector returned an invalid report chunk.');
    }
    chunks.push(reply.chunk);
    offset = reply.next;
    if (reply.done) {
      const report = JSON.parse(chunks.join('')) as NyModuleInspection;
      if (!report || typeof report.moduleName !== 'string' || !Array.isArray(report.functions)) {
        throw new Error('The NIL inspector returned an invalid report.');
      }
      return report;
    }
  }
  throw new Error('The NIL inspector did not finish in time.');
}
