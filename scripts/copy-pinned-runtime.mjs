import { createHash } from 'node:crypto';
import {
  closeSync, constants, fstatSync, mkdirSync, openSync, readFileSync, readSync,
  realpathSync, writeSync,
} from 'node:fs';
import { dirname, isAbsolute, join, resolve, sep } from 'node:path';

import { pathToFileURL } from 'node:url';

export function copyPinnedRuntime(source, artifacts, destination) {
  if (!isAbsolute(source) || realpathSync(source) !== source) {
    throw new Error('Choose the absolute, canonical local runtime artifact directory.');
  }
  const buffer = Buffer.alloc(128 * 1024);

  for (const artifact of artifacts) {
    const parts = artifact.path.split('/');
    if (artifact.type !== 'file' || parts.some(part => !part || part === '.' || part === '..') ||
        !Number.isSafeInteger(artifact.bytes) || artifact.bytes <= 0 ||
        !/^[0-9a-f]{64}$/.test(artifact.sha256)) {
      throw new Error(`Invalid pinned artifact descriptor for ${artifact.path}.`);
    }

    const input = resolve(source, ...parts);
    const parent = dirname(input);
    if (!input.startsWith(source + sep) || realpathSync(parent) !== parent) {
      throw new Error(`Runtime payload contains a linked directory for ${artifact.path}.`);
    }
    const descriptor = openSync(input, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    try {
      const info = fstatSync(descriptor);
      if (!info.isFile() || info.size !== artifact.bytes) {
        throw new Error(`Runtime size mismatch for ${artifact.path}.`);
      }

      const output = join(destination, artifact.path);
      mkdirSync(dirname(output), { recursive: true });
      const sink = openSync(output, 'wx', artifact.executable ? 0o755 : 0o644);
      try {
        const digest = createHash('sha256');
        let copied = 0;
        while (copied < artifact.bytes) {
          const received = readSync(descriptor, buffer, 0, Math.min(buffer.length, artifact.bytes - copied), null);
          if (received === 0) break;
          digest.update(buffer.subarray(0, received));
          let written = 0;
          while (written < received) {
            written += writeSync(sink, buffer, written, received - written);
          }
          copied += received;
        }
        if (copied !== artifact.bytes || readSync(descriptor, buffer, 0, 1, null) !== 0 ||
            digest.digest('hex') !== artifact.sha256) {
          throw new Error(`Runtime checksum mismatch for ${artifact.path}.`);
        }
      } finally {
        closeSync(sink);
      }
    } finally {
      closeSync(descriptor);
    }
  }
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [source, manifestFile, destination, executable] = process.argv.slice(2);
  const manifest = JSON.parse(readFileSync(manifestFile, 'utf8'));
  copyPinnedRuntime(source, manifest.artifacts.map(artifact => ({
    ...artifact, executable: artifact.path === executable,
  })), destination);
}
