import { desktopAvatar as api, type AvatarFace, type AvatarState, type AvatarVoiceCommand } from '../../src/ui-bridge/avatar';
import './avatar.css';
import { initializeAppearance } from './appearance';

const disposeAppearance = initializeAppearance(api.appearance);
const menuTrigger = document.querySelector<HTMLButtonElement>('#menu')!;
const menu = document.querySelector<HTMLElement>('#avatar-menu')!;
const menuButtons = [...menu.querySelectorAll<HTMLButtonElement>('button')];

const voiceStatus = document.querySelector<HTMLElement>('#voice-status')!;
const voiceControls = document.querySelector<HTMLElement>('#voice-controls')!;
const icons = {
  voice: '<path d="M2 10v4m4-7v10m4-14v18m4-14v10m4-12v14m4-9v4"/>',
  mic: '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2m-7 9v3m-3 0h6"/>',
  muted: '<path d="M2 2l20 20M9 9v3a3 3 0 0 0 5 2M9 5a3 3 0 0 1 6 0v5M5 10v2a7 7 0 0 0 12 5m2-6v1M12 19v3m-3 0h6"/>',
  quiet: '<path d="M11 5 6 9H3v6h3l5 4V5zm5 4 5 6m0-6-5 6"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
};
let shownVoice = '';
function voiceButton(icon: keyof typeof icons, command: AvatarVoiceCommand, label: string,
  disabled = false, pressed?: boolean): HTMLButtonElement {
  const button = document.createElement('button');
  button.className = 'icon-button';
  button.dataset.command = command;
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.disabled = disabled;
  if (pressed !== undefined) button.setAttribute('aria-pressed', String(pressed));
  button.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[icon]}</svg>`;
  button.addEventListener('click', (event) => { if (event.isTrusted) api.voiceControl(command); });
  return button;
}

function renderVoice(voice: AvatarState['voice']): void {
  const status = voice?.active ? voice.muted ? 'Microphone muted' : voice.speaking ? 'Speaking' : 'Voice active' : '';
  voiceStatus.hidden = !status;
  if (voiceStatus.textContent !== status) voiceStatus.textContent = status;
  const signature = voice?.active ? `active:${voice.canMute}:${voice.muted}:${voice.speaking}` : 'off';
  if (signature === shownVoice) return;
  shownVoice = signature;
  const focused = document.activeElement instanceof HTMLButtonElement && voiceControls.contains(document.activeElement)
    ? document.activeElement.dataset.command : undefined;
  if (voice?.active) {
    voiceControls.replaceChildren(
      voiceButton(voice.muted ? 'muted' : 'mic', 'voice-mute', voice.muted ? 'Unmute microphone' : 'Mute microphone',
        !voice.canMute, voice.muted),
      voiceButton('quiet', 'voice-interrupt', 'Interrupt spoken reply (keep task running)', !voice.speaking),
      voiceButton('stop', 'voice-stop', 'End voice session (keep task running)'),
    );
  } else voiceControls.replaceChildren(voiceButton('voice', 'voice-open', 'Open voice setup in Antimatter'));
  if (focused) {
    const fallback = voiceControls.querySelector<HTMLButtonElement>('button:not(:disabled)');
    const match = [...voiceControls.querySelectorAll('button')].find((button) => button.dataset.command === focused && !button.disabled);
    (match ?? fallback)?.focus();
  }
}

// Original vector companions; no remote images, downloads, or plugins run in this window.
const faces: Record<AvatarFace, string> = {
  atom: '<g fill="none" stroke="currentColor" stroke-width="4"><ellipse cx="60" cy="60" rx="48" ry="19"/><ellipse cx="60" cy="60" rx="48" ry="19" transform="rotate(60 60 60)"/><ellipse cx="60" cy="60" rx="48" ry="19" transform="rotate(120 60 60)"/></g><circle cx="60" cy="60" r="12" fill="currentColor"/>',
  robot: '<path d="M60 27V13" stroke="currentColor" stroke-width="5"/><circle cx="60" cy="11" r="6" fill="currentColor"/><rect class="face-surface" x="19" y="28" width="82" height="70" rx="22" stroke="currentColor" stroke-width="5"/><rect x="34" y="47" width="13" height="18" rx="6" fill="currentColor"/><rect x="73" y="47" width="13" height="18" rx="6" fill="currentColor"/><path d="M43 78Q60 88 77 78" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round"/>',
  cat: '<path class="face-surface" d="M23 57L17 18L47 34Q60 30 73 34L103 18L97 57Q107 105 60 107Q13 105 23 57Z" stroke="currentColor" stroke-width="5" stroke-linejoin="round"/><path d="M32 64L45 61M75 61L88 64" stroke="currentColor" stroke-width="5" stroke-linecap="round"/><path d="M54 76L60 81L66 76M60 81Q51 90 47 84M60 81Q69 90 73 84" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"/>',
};
function render(state: AvatarState) {
  const face = document.getElementById('face')!;
  const kind = Object.prototype.hasOwnProperty.call(faces, state.kind) ? state.kind : 'atom';
  if (face.dataset.kind !== kind) { face.innerHTML = faces[kind]; face.dataset.kind = kind; }
  document.body.dataset.phase = state.approvals ? 'approval' : state.running ? 'working' : 'idle';
  document.getElementById('status')!.textContent = state.approvals ? 'Needs your approval' : state.running ? `${state.running} running` : 'Ready';
  renderVoice(state.voice);
  menu.querySelectorAll<HTMLButtonElement>('[role=menuitemradio]').forEach((button) => {
    button.setAttribute('aria-checked', String(button.dataset.face === kind));
  });
}

function setMenu(open: boolean, restoreFocus = true): void {
  menu.hidden = !open;
  menuTrigger.setAttribute('aria-expanded', String(open));
  if (open) (menu.querySelector<HTMLButtonElement>('[aria-checked=true]') ?? menuButtons[0]).focus();
  else if (restoreFocus) menuTrigger.focus();
}

document.getElementById('open')!.addEventListener('click', api.openApp);
menuTrigger.addEventListener('click', () => setMenu(menu.hidden));
document.addEventListener('contextmenu', (event) => {
  event.preventDefault();
  setMenu(true);
});
document.addEventListener('pointerdown', (event) => {
  if (!menu.hidden && event.target instanceof Node && !menu.contains(event.target) && !menuTrigger.contains(event.target)) {
    setMenu(false, false);
  }
});

menu.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') {
    event.preventDefault();
    setMenu(false);
    return;
  }
  if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown' && event.key !== 'Home' && event.key !== 'End') return;
  event.preventDefault();
  const current = menuButtons.indexOf(document.activeElement as HTMLButtonElement);
  const direction = event.key === 'ArrowUp' ? -1 : 1;
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? menuButtons.length - 1
    : (current + direction + menuButtons.length) % menuButtons.length;
  menuButtons[next].focus();
});
menuButtons.forEach((button) => {
  button.addEventListener('click', () => {
    if (button.dataset.face) api.choose(button.dataset.face as AvatarFace);
    else if (button.id === 'hide-avatar') api.hide();
    else api.openApp();
    setMenu(false, button.id !== 'open-antimatter');
  });
});

render({ kind: 'atom', running: 0, approvals: 0 });
const disposeState = api.onState(render);
window.addEventListener('unload', () => {
  disposeAppearance();
  disposeState();
}, { once: true });
