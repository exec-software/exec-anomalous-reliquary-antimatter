import { SECURITY_IPC, type SecurityAPI, type SecurityReport, type SecurityState } from '../api/security';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

function authority(): string {
  const token = desktopWindowAuthority();
  if (!token) throw new Error('Open Security in the Antimatter desktop window.');
  return token;
}

export const localSecurity: SecurityAPI = {
  async list(threadId) {
    return invoke<SecurityState>(SECURITY_IPC.list, threadId, authority());
  },
  async scan(threadId, options) {
    const token = authority();
    const receipt = await invoke<string>(SECURITY_IPC.scan, threadId, options, token);
    const deadline = performance.now() + 30000;
    while (performance.now() < deadline) {
      const report = await invoke<SecurityReport | null>('security:poll', threadId, receipt, token);
      if (report) return report;
      await new Promise<void>(resolve => window.setTimeout(resolve, 120));
    }
    throw new Error('The Security scan did not respond. Refresh the history to check its result.');
  },
  async cancel(threadId) {
    return invoke<boolean>(SECURITY_IPC.cancel, threadId, authority());
  },
  async triage(threadId, update) {
    return invoke<SecurityReport>(SECURITY_IPC.triage, threadId, {
      reportId: update.reportId,
      findingId: update.findingId,
      expectedStatus: update.expected.status,
      expectedNote: update.expected.note,
      status: update.status,
      note: update.note,
      revision: update.expectedRevision ?? 1,
    }, authority());
  },
  async remove(threadId, reportId, expectedRevision) {
    await invoke<void>(SECURITY_IPC.remove, threadId, reportId, expectedRevision ?? 1, authority());
  },
  async exportReport(threadId, reportId, format, expectedRevision) {
    const token = authority();
    const receipt = await invoke<string>(SECURITY_IPC.exportReport, threadId, reportId, format, expectedRevision ?? 1, token);
    const deadline = performance.now() + 300000;
    while (performance.now() < deadline) {
      const result = await invoke<{ done: boolean; path: string | null }>('security:poll-export', receipt, token);
      if (result.done) return { path: result.path };
      await new Promise<void>(resolve => window.setTimeout(resolve, 200));
    }
    throw new Error('The Save As dialog expired. Open it again to export the report.');
  },
};
