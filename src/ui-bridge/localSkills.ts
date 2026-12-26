import type { ExtensionCatalog, PluginInfo, SkillDocument, SkillInfo } from '../main/extensions/types';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

type CatalogSkill = SkillInfo & { header: string | null };
type CatalogResponse = Omit<ExtensionCatalog, 'skills'> & { skills: CatalogSkill[] };
type SkillResponse = Omit<SkillDocument, 'skill'> & { skill: CatalogSkill };

const readMetadata = async ({ header, ...skill }: CatalogSkill): Promise<SkillInfo> => {
  if (skill.error) return skill;
  let { name, description } = skill;
  if (header !== null) {
    const { isScalar, parseDocument } = await import('yaml');
    try {
      const metadata = parseDocument(header, { stringKeys: true });
      if (metadata.errors.length || metadata.warnings.length) throw new Error('Unreadable metadata');
      const title = metadata.get('name', true);
      const summary = metadata.get('description', true);
      if (isScalar(title) && typeof title.value === 'string') name = title.value.trim().slice(0, 80) || name;
      if (isScalar(summary) && typeof summary.value === 'string') description = summary.value.trim().slice(0, 600);
    } catch {
      return { ...skill, enabled: false, error: 'SKILL.md has invalid YAML metadata.' };
    }
  }
  if (!/^[a-z\d][a-z\d_-]{0,79}$/i.test(name)) {
    return { ...skill, name, enabled: false, error: 'Skill names must use letters, digits, underscores, or hyphens.' };
  }
  return { ...skill, name, description: description || 'Read SKILL.md for this local skill’s instructions.' };
};

export async function catalogLocalSkills(workspace: string | null, threadId?: string | null): Promise<ExtensionCatalog> {
  const catalog = await invoke<CatalogResponse>('extensions:catalog', workspace, threadId ?? null, desktopWindowAuthority() ?? null);
  return { ...catalog, skills: await Promise.all(catalog.skills.map(readMetadata)) };
}

export async function readLocalSkill(
  workspace: string | null, id: string, resource?: string, threadId?: string | null,
): Promise<SkillDocument> {
  const document = await invoke<SkillResponse>('extensions:readSkill', workspace, id, resource ?? null, threadId ?? null);
  const skill = await readMetadata(document.skill);
  if (skill.error || !skill.enabled) throw new Error(skill.error ?? 'This skill is unavailable.');
  return { ...document, skill };
}

function pluginOwner(): string {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Changing local plugins requires the Antimatter desktop window.');
  return authority;
}

export async function importLocalPlugin(): Promise<PluginInfo | null> {
  const owner = pluginOwner();
  const receipt = await invoke<string>('extensions:importPlugin', owner);
  const deadline = performance.now() + 300000;
  while (performance.now() < deadline) {
    const result = await invoke<{ done: boolean; root: PluginInfo | null }>('extensions:pollPlugin', owner, receipt);
    if (result.done) return result.root;
    await new Promise<void>((resolve) => window.setTimeout(resolve, 200));
  }
  throw new Error('The plugin folder chooser expired. Choose a folder again.');
}

export async function setLocalPluginEnabled(id: string, enabled: boolean, fingerprint?: string): Promise<PluginInfo> {
  return invoke('extensions:setPluginEnabled', pluginOwner(), id, enabled, fingerprint ?? null);
}
