import type { ChatRequest } from '../api/types';
import type { RemoteDesktopSteeringIdentity } from '../api/remoteDesktopTurns';
import type { BotChatChange } from '../api/botChat';
import { askIdFor, parseAskRequest, type AskOutcome } from '../api/ask';
import type { InferenceMetricsEvent } from '../../renderer/src/lib/inferenceMetrics';
import type { AskOutcomeMessage, ContextReport, HistoricalToolText, QuestionWaiting, StoredConversations, ToolActivity } from '../../renderer/src/types';
import { desktopWindowAuthority, waitForDesktopWindowAuthority } from './desktopWindow';
import { achievementsBridge } from './achievements';
import { loadConversationSnapshot, needsConversationTransfer, saveConversationSnapshot } from './conversationSnapshots';
import { announceCommandTerminal, setCommandTerminalPage } from './terminal';
import { currentEditorWorkspace } from './workspace';
import { steerRemoteDesktopTurn } from './remoteDesktopTurns';
import {
  BridgeError, emitAgentsChanged, emitAudioChanged, emitModelStudioChanged, emitBotChatChanged, emitChatContext, emitChatCoordinationChanged, emitChatEvent, emitChatGuidance, emitChatNotice, emitChatSteered, emitChatWaiting, emitImageChanged, emitInferenceMetrics,
  emitCodeReviewChanged, emitMemoryChanged, emitMovieChanged, emitPreview, emitQuestionSettled, emitQuestionWaiting, emitToolActivity, emitToolGrantsChanged, invoke, requestBridge,
} from './transport';

interface TurnReceipt { id: string; receipt: string }
interface TurnEvent {
  kind: 'content' | 'reasoning' | 'tool' | 'ask-settled' | 'typed-guidance' | 'guidance-warning' | 'steered' | 'memory-changed' | 'movie-changed' | 'model-studio-changed' | 'audio-changed' | 'image-changed' | 'code-review-changed' | 'agents-changed' | 'agents-waiting' | 'auto-continued' | 'bot-chat-changed' | 'chat-coordination-changed' | 'model-substitution' | 'tool-cycle' | 'folder-grants-changed';
  content: string;
}
interface TurnUpdate {
  events: TurnEvent[];
  inferenceMetrics?: InferenceMetricsEvent[];
  contextReports?: ContextReport[];
  cursor: number;
  phase: 'running' | 'complete' | 'cancelled' | 'failed';
  error: string;
}

const starting = new Map<string, Promise<TurnReceipt>>();
const steering = new Map<string, Promise<boolean>>();
const pendingApprovals = new Map<string, string>();
const pendingQuestions = new Map<string, QuestionWaiting>();
const pause = (delay: number) => new Promise<void>((resolve) => setTimeout(resolve, delay));
let page = crypto.randomUUID();
let registering: Promise<string | undefined> | undefined;
let departing = false;

export function registerDesktopPage(): Promise<string | undefined> {
  if (window.location.pathname !== '/' && window.location.pathname !== '/index.html') return Promise.resolve(undefined);
  if (!registering) {
    const current = page;
    const attempt = (async () => {
      const owner = desktopWindowAuthority() ?? await waitForDesktopWindowAuthority().catch(() => undefined);
      if (!owner) return undefined;
      if (departing || page !== current || !await invoke<boolean>('chat:renderer-ready', owner, current)) {
        throw new Error('The conversation view changed. Send from the current window.');
      }
      if (departing || page !== current) return undefined;
      setCommandTerminalPage(current);
      return current;
    })();
    registering = attempt;
    void attempt.catch(() => { if (registering === attempt) registering = undefined; });
  }
  return registering;
}

window.addEventListener('pagehide', () => {
  departing = true;
  setCommandTerminalPage('');
  const owner = desktopWindowAuthority();
  if (registering && owner) void requestBridge('chat:renderer-close', [owner, page], 'application/json', undefined, true).catch(() => {});
});

window.addEventListener('pageshow', (event) => {
  if (!event.persisted) return;
  departing = false;
  page = crypto.randomUUID();
  registering = undefined;
});

export async function loadChatConversations(): Promise<StoredConversations> {
  const page = await registerDesktopPage();
  const owner = desktopWindowAuthority();
  return loadConversationSnapshot(owner && page ? { owner, page } : undefined);
}

export async function readHistoricalToolText(threadId: string, revision: number, messageId: string,
  activityId: string): Promise<HistoricalToolText | null> {
  const page = await registerDesktopPage();
  const owner = desktopWindowAuthority();
  if (!owner || !page) return null;
  return invoke<HistoricalToolText>('conversation:historical-tool-text', owner, page, threadId, revision, messageId, activityId);
}

export async function saveChatConversations(patch: unknown): Promise<StoredConversations> {
  if (!needsConversationTransfer(patch)) {
    try {
      return await invoke('conversations:save', patch);
    } catch (error) {
      // Host-private receipts also count toward the inline save limit.
      if (!(error instanceof BridgeError) || error.status !== 422 ||
          !error.message.startsWith('The conversation store exceeds 24 MiB.')) throw error;
    }
  }
  const page = await registerDesktopPage();
  const owner = desktopWindowAuthority();
  if (!owner || !page) return invoke('conversations:save', patch);
  return saveConversationSnapshot({ owner, page }, patch as StoredConversations);
}

async function readUpdate(turn: TurnReceipt, cursor: number): Promise<TurnUpdate> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await invoke<TurnUpdate>('chat:drain', turn.id, turn.receipt, cursor);
    } catch (error) {
      if (attempt >= 3 || !(error instanceof BridgeError) || ![0, 502, 503, 504].includes(error.status)) throw error;
      await pause(100 * (2 ** attempt));
    }
  }
}

async function runChat(request: ChatRequest, onEvent: (event: TurnEvent, id: string) => void,
  onMetrics?: (event: InferenceMetricsEvent) => void, onContext?: (report: ContextReport) => void,
  interactive: boolean | 'avatar' = false): Promise<TurnUpdate['phase']> {
  const id = request.requestId || crypto.randomUUID();
  if (starting.has(id)) throw new Error('This response is already running.');
  const input = { ...request, requestId: id };
  const start = (async () => {
    const ownerPage = interactive && request.threadId && request.responseMessageId ? await registerDesktopPage() : undefined;
    if (ownerPage && departing) throw new Error('The conversation view changed. Send from the current window.');
    const authority = desktopWindowAuthority();
    if (interactive === 'avatar') {
      if (!authority || !ownerPage) throw new Error('Open the Code assistant in the Antimatter desktop window.');
      const workspace = currentEditorWorkspace();
      return invoke<TurnReceipt>('chat:stream-avatar', input, authority, ownerPage,
        workspace?.root ?? '', workspace?.identity ?? '', workspace?.threadId ?? '');
    }
    if (authority && ownerPage) return invoke<TurnReceipt>('chat:stream', input, authority, ownerPage);
    return authority ? invoke<TurnReceipt>('chat:stream', input, authority) : invoke<TurnReceipt>('chat:stream', input);
  })();
  starting.set(id, start);
  let turn: TurnReceipt | undefined;
  let terminal = false;
  try {
    turn = await start;
    if (interactive === true) void achievementsBridge.record('messages.sent').catch(() => undefined);
    let cursor = 0;
    for (;;) {
      const update = await readUpdate(turn, cursor);
      cursor = update.cursor;
      if (onMetrics) {
        for (const event of update.inferenceMetrics ?? []) {
          if (event.id === id) onMetrics(event);
        }
      }
      if (onContext) {
        for (const report of update.contextReports ?? []) {
          if (report.runId === id) onContext(report);
        }
      }
      for (const event of update.events) onEvent(event, id);
      if (update.phase !== 'running') {
        terminal = true;
        if (update.phase === 'failed') throw new Error(update.error || 'The model response failed.');
        return update.phase;
      }
      await pause(60);
    }
  } finally {
    starting.delete(id);
    for (const [approval, run] of pendingApprovals) {
      if (run === id) pendingApprovals.delete(approval);
    }
    settleQuestion(id, 'interrupted');
    if (turn && !terminal) void invoke('chat:cancel', turn.id, turn.receipt).catch(() => undefined);
  }
}

function settleQuestion(id: string, outcome: AskOutcome['kind']): void {
  const waiting = pendingQuestions.get(id);
  if (!waiting) return;
  pendingQuestions.delete(id);
  emitQuestionSettled({ askId: waiting.askId, runId: id, threadId: waiting.threadId, outcome });
}

export async function answerLocalQuestion(askId: string, outcome: AskOutcomeMessage): Promise<boolean> {
  const waiting = [...pendingQuestions.values()].find((question) => question.askId === askId);
  const authority = desktopWindowAuthority();
  if (!waiting || !authority || departing) return false;
  const run = await starting.get(waiting.runId)?.catch(() => undefined);
  if (!run || waiting !== pendingQuestions.get(run.id)) return false;
  return invoke('ask:answer', authority, page, run.id, run.receipt, askId, outcome);
}

async function streamDesktopChat(request: ChatRequest, surface: 'chat' | 'avatar'): Promise<void> {
  const phase = await runChat(request, (event, id) => {
    if (event.kind === 'typed-guidance') {
      if (surface === 'chat' && request.threadId) {
        emitChatGuidance(request.threadId, id, request.responseMessageId || id, JSON.parse(event.content));
      }
    } else if (event.kind === 'guidance-warning') {
      if (surface === 'chat' && request.threadId) {
        emitChatNotice(id, request.threadId, { tone: 'warning', title: 'Could not save steering receipt', body: event.content });
      }
    } else if (event.kind === 'steered') {
      emitChatSteered(id, event.content);
    } else if (event.kind === 'agents-waiting') {
      emitChatWaiting(id, event.content === 'true');
    } else if (event.kind === 'agents-changed') {
      emitAgentsChanged();
    } else if (event.kind === 'bot-chat-changed') {
      emitBotChatChanged(JSON.parse(event.content) as BotChatChange);
    } else if (event.kind === 'chat-coordination-changed') {
      emitChatCoordinationChanged(JSON.parse(event.content) as { threadIds: string[] });
    } else if (event.kind === 'memory-changed') {
      emitMemoryChanged();
    } else if (event.kind === 'movie-changed') {
      emitMovieChanged(event.content);
    } else if (event.kind === 'model-studio-changed') {
      emitModelStudioChanged(event.content);
    } else if (event.kind === 'audio-changed') {
      emitAudioChanged(event.content);
    } else if (event.kind === 'image-changed') {
      emitImageChanged(event.content);
    } else if (event.kind === 'code-review-changed') {
      emitCodeReviewChanged(JSON.parse(event.content) as { workspace: string; reviewId: string });
    } else if (event.kind === 'ask-settled') {
      settleQuestion(id, JSON.parse(event.content) as AskOutcome['kind']);
    } else if (event.kind === 'tool') {
      const activity = JSON.parse(event.content) as ToolActivity;
      if (activity.serverId === 'antimatter.terminal' && activity.toolName === 'run_command'
        && activity.status === 'running' && activity.activityId) {
        void announceCommandTerminal(activity.activityId).catch(() => undefined);
      }
      if (activity.serverId === 'antimatter.ask' && activity.status === 'running') {
        const askId = askIdFor(id, activity.activityId ?? activity.callId);
        if (pendingQuestions.get(id)?.askId !== askId) {
          const pending = { askId, runId: id, threadId: request.threadId || undefined,
            questions: parseAskRequest(JSON.parse(activity.args || '{}')).questions };
          pendingQuestions.set(id, pending);
          emitQuestionWaiting(pending);
        }
      }
      if (activity.awaitingApproval && activity.approvalId) {
        pendingApprovals.set(activity.approvalId, id);
      } else {
        for (const [approval, run] of pendingApprovals) {
          if (run === id) pendingApprovals.delete(approval);
        }
      }
      emitToolActivity({ ...activity, requestId: surface === 'avatar' ? id : (request.responseMessageId || id) });
      if (activity.serverId === 'antimatter.preview' && activity.status === 'done'
        && activity.preview && request.threadId && activity.activityId) {
        emitPreview({ ...activity.preview, id: activity.activityId, at: Date.now(), threadId: request.threadId });
      }
    } else if (event.kind === 'folder-grants-changed') {
      if (surface === 'chat' && !departing) emitToolGrantsChanged();
    } else if (event.kind === 'model-substitution') {
      if (surface === 'chat' && request.threadId && !departing) {
        emitChatNotice(`${id}:different-model`, request.threadId, {
          tone: 'warning', title: 'A different model answered', body: event.content,
        });
      }
    } else if (event.kind === 'tool-cycle') {
      if (surface === 'chat' && request.threadId && !departing) {
        emitChatNotice(`${id}:tool-cycle`, request.threadId, {
          tone: 'warning', title: 'Response paused',
          body: 'Tool calls were repeating without progress. Give the agent a different next step or recover the chat.',
        });
      }
    } else if (event.kind === 'auto-continued') {
      if (request.threadId) {
        const retry = event.content === 'ran-out-thinking' || event.content === 'thought-without-answering';
        const messages: Record<string, string> = {
          'round-limit': 'Antimatter extended the tool allowance.',
          'ran-out-thinking': 'The model reached its output limit before answering. Antimatter asked for the next step.',
          'thought-without-answering': 'The model stopped after reasoning. Antimatter asked for an answer.',
        };
        emitChatNotice(id, request.threadId, {
          tone: 'info',
          title: retry ? 'Chat retried the reply' : 'Chat continued automatically',
          body: messages[event.content] ?? 'The model stopped before finishing its work.',
        });
      }
    } else {
      emitChatEvent(event.kind, id, event.content);
    }
  }, surface === 'chat' ? emitInferenceMetrics : undefined, surface === 'chat' ? emitChatContext : undefined,
  surface === 'avatar' ? 'avatar' : true);
  if (surface === 'chat' && phase === 'cancelled' && request.threadId && request.requestId && !departing) {
    emitChatNotice(request.requestId, request.threadId, { tone: 'info', title: 'Response stopped',
      body: 'You can choose another model and continue this chat.' });
  }
}

/** Keep the start promise pending through the last delivered event. */
export function streamLocalChat(request: ChatRequest): Promise<void> {
  return streamDesktopChat(request, 'chat');
}

export function streamAvatarChat(request: ChatRequest): Promise<void> {
  return streamDesktopChat(request, 'avatar');
}

export async function completeLocalChat(request: ChatRequest): Promise<string> {
  const answer: string[] = [];
  await runChat({ ...request, useTools: false }, (event) => {
    if (event.kind === 'content') answer.push(event.content);
  });
  return answer.join('');
}

export async function cancelLocalChat(id: string): Promise<boolean> {
  const start = starting.get(id);
  if (!start) return false;
  const turn = await start.catch(() => undefined);
  return turn ? invoke<boolean>('chat:cancel', turn.id, turn.receipt) : false;
}

function sendSteering(id: string, channel: 'chat:steer' | 'chat:steer-cancel', ...args: unknown[]): Promise<boolean> {
  const start = starting.get(id);
  if (!start) return Promise.resolve(false);
  // A quick Edit or Cancel cannot be overtaken by an earlier queued note.
  const previous = steering.get(id) ?? Promise.resolve(false);
  const command = previous.catch(() => false).then(async () => {
    const turn = await start.catch(() => undefined);
    return turn && starting.get(id) === start ? invoke<boolean>(channel, turn.id, turn.receipt, ...args) : false;
  });
  steering.set(id, command);
  const finished = () => { if (steering.get(id) === command) steering.delete(id); };
  void command.then(finished, finished);
  return command;
}

export function steerLocalChat(id: string, note: string, immediate = false, guidanceId?: string): Promise<boolean> {
  return sendSteering(id, 'chat:steer', note, immediate, ...(guidanceId === undefined ? [] : [guidanceId]));
}

export async function guideLocalChat(id: string, voiceSessionId: string, note: string, guidanceId: string, remote?: RemoteDesktopSteeringIdentity): Promise<boolean> {
  const start = starting.get(id);
  const owner = desktopWindowAuthority();
  if (!owner || !registering || departing) return false;
  const currentPage = page;
  if (remote) return steerRemoteDesktopTurn(id, remote, 'queue', note, { page: currentPage, sessionId: voiceSessionId });
  if (!start) return false;
  const turn = await start.catch(() => undefined);
  if (!turn || starting.get(id) !== start || page !== currentPage || departing) return false;
  return invoke('chat:voice-guide', turn.id, turn.receipt, owner, currentPage, voiceSessionId, note, guidanceId);
}

export function cancelLocalSteering(id: string, guidanceId: string): Promise<boolean> {
  return sendSteering(id, 'chat:steer-cancel', guidanceId);
}

export async function setLocalChatAccess(id: string, mode: 'read' | 'ask' | 'full'): Promise<boolean> {
  const turn = await starting.get(id)?.catch(() => undefined);
  return turn ? invoke<boolean>('chat:access', turn.id, turn.receipt, mode) : false;
}

export async function approveLocalTool(approval: string, approved: boolean): Promise<boolean> {
  const id = pendingApprovals.get(approval);
  const turn = id ? await starting.get(id)?.catch(() => undefined) : undefined;
  if (!turn) return false;
  const owner = desktopWindowAuthority();
  if (owner && registering && !departing) {
    return invoke<boolean>('tools:approve', turn.id, turn.receipt, approval, approved, owner, page);
  }
  return invoke<boolean>('tools:approve', turn.id, turn.receipt, approval, approved);
}
