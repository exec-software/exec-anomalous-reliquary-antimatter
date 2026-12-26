import { MATRIX_MAX_SOURCE, type MatrixAPI, type MatrixRun, type MatrixDiagnostic, type MatrixToolchain } from '../api/matrix';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

export function parseDiagnostics(raw: string): MatrixDiagnostic[] {
  const diagnostics: MatrixDiagnostic[] = [];
  const lines = raw.split('\n');
  for (let index = 0; index < lines.length; index += 1) {
    const head = /^(error|warning)\[([A-Z]+\d+)\]:\s*(.*)$/.exec(lines[index]);
    if (!head) continue;
    const diagnostic: MatrixDiagnostic = {
      severity: head[1] === 'warning' ? 'warning' : 'error',
      code: head[2],
      message: head[3].trim(),
    };
    for (let look = index + 1; look < Math.min(index + 8, lines.length); look += 1) {
      const place = /-->\s*.*?:(\d+):(\d+)/.exec(lines[look]);
      if (place && diagnostic.line === undefined) {
        diagnostic.line = Number(place[1]);
        diagnostic.column = Number(place[2]);
      }
      const help = /=\s*help:\s*(.*)$/.exec(lines[look]);
      if (help && !diagnostic.help) diagnostic.help = help[1].trim();
      if (/^(error|warning)\[/.test(lines[look])) break;
    }
    diagnostics.push(diagnostic);
  }
  return diagnostics;
}

export const matrix: MatrixAPI = {
  async toolchain() {
    try {
      return await invoke<MatrixToolchain>('matrix:toolchain', await waitForDesktopWindowAuthority());
    } catch (error) {
      return { available: false, because: error instanceof Error ? error.message : 'The NIL SDK could not be inspected.' };
    }
  },
  async run(source) {
    if (!source.trim() || new TextEncoder().encode(source).length > MATRIX_MAX_SOURCE) {
      return { outcome: 'invalid', diagnostics: [], raw: 'Enter a Matrix program up to 512 KiB.' };
    }
    try {
      const owner = await waitForDesktopWindowAuthority();
      const token = await invoke<string>('matrix:start', owner, source);
      const until = performance.now() + 30000;
      do {
        await new Promise(resolve => setTimeout(resolve, 80));
        const result = await invoke<MatrixRun | null>('matrix:poll', owner, token);
        if (result) return result.outcome === 'invalid' ? { ...result, diagnostics: parseDiagnostics(result.raw) } : result;
      } while (performance.now() < until);
      throw new Error('The desktop did not return the program result in time.');
    } catch (error) {
      return { outcome: 'threw', because: error instanceof Error ? error.message : 'The program could not start.', output: '', errors: '' };
    }
  },
};
