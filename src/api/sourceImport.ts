import type { WireProtocol } from './types';

export interface SourceImportPreview {
  kind?: 'sources';
  receipt: string;
  rows: Array<{
    id: string;
    name: string;
    baseUrl: string;
    protocol: WireProtocol;
    models: string[];
    alreadyPresent: boolean;
  }>;
  choice: { providerId: string; modelId: string } | null;
  invalid: number;
  availableSlots: number;
}

export interface ModelProfilesImportPreview {
  kind: 'profiles';
  receipt: string;
  rows: Array<{
    id: string;
    modelId: string;
    sourceName: string;
    baseUrl: string;
    profiles: string[];
    alreadyPresent: boolean;
  }>;
  invalid: number;
}

export interface SourceImportResult {
  imported: number;
  alreadyPresent: number;
  restoredChoice: boolean;
}

export interface SourceMigrationAPI {
  choose(signal: AbortSignal, profiles?: boolean): Promise<SourceImportPreview | ModelProfilesImportPreview | null>;
  commit(receipt: string, selected: string[], restoreChoice: boolean): Promise<SourceImportResult>;
  commitProfiles(receipt: string, selected: string[]): Promise<{ imported: number }>;
  importLibraryOrder(file: string): Promise<{ imported: number }>;
  discard(receipt: string): Promise<boolean>;
  enable(id: string, baseUrl: string, protocol: WireProtocol): Promise<boolean>;
}
