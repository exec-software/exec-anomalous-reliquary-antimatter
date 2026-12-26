import type { AgentDefinition } from '../../renderer/src/types';
import type { ChatImportPreview } from './chatImports';
import type { PromptLibraryImportPreview } from './promptLibrary';
import type { ModelProfilesImportPreview, SourceImportPreview } from './sourceImport';

export type ProfileSettingsArtifact = 'appearance' | 'desktop' | 'person' | 'assistant' | 'notifications' | 'libraryOrder';
export type ProfileArtifact = ProfileSettingsArtifact | 'chats' | 'sidebar' | 'sources' | 'models' | 'prompts' | 'agents';

export interface ProfileMigrationSelection {
  receipt: string;
  folderName: string;
  available: ProfileArtifact[];
}

export interface ProfileMigrationAPI {
  choose(signal: AbortSignal): Promise<ProfileMigrationSelection | null>;
  discard(receipt: string): Promise<boolean>;
  settings(receipt: string, section: ProfileSettingsArtifact): Promise<File>;
  sources(receipt: string, profiles: boolean): Promise<SourceImportPreview | ModelProfilesImportPreview | null>;
  chats(receipt: string): Promise<ChatImportPreview>;
  sidebar(receipt: string, batchId: string): Promise<boolean>;
  prompts(receipt: string): Promise<PromptLibraryImportPreview | null>;
  agents(receipt: string): Promise<string[]>;
  agent(receipt: string, name: string): Promise<AgentDefinition>;
}
