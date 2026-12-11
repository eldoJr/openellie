import { Injectable, inject, signal } from '@angular/core';
import {
  ApiError,
  ApiService,
  Approval,
  ApprovalOutcome,
  ChatEvent,
  ToolPhase,
} from './api.service';
import { ApprovalsStore } from './approvals.store';

export type ChatPart =
  | { kind: 'text'; text: string }
  | { kind: 'tool'; name: string; phase: ToolPhase }
  | { kind: 'approval'; approval: Approval; outcome: ApprovalOutcome | null };

export interface ChatItem {
  id: string;
  role: 'user' | 'assistant';
  parts: ChatPart[];
  streaming?: boolean;
}

let nextId = 0;
const newId = () => `m${++nextId}`;

/**
 * The web conversation. It lives outside the page component, so a reply that is still
 * streaming, or waiting for an approval, keeps going while the user looks at other pages.
 */
@Injectable({ providedIn: 'root' })
export class ChatStore {
  private readonly api = inject(ApiService);
  private readonly approvals = inject(ApprovalsStore);
  private abort: AbortController | null = null;
  private loaded = false;

  readonly items = signal<ChatItem[]>([]);
  readonly streaming = signal(false);
  readonly error = signal('');
  /** One polite announcement per reply. Announcing every token would be unusable. */
  readonly announcement = signal('');

  async load(): Promise<void> {
    if (this.loaded) {
      return;
    }
    try {
      const history = await this.api.history();
      this.items.set(
        history.map((m) => ({
          id: newId(),
          role: m.role,
          parts: [{ kind: 'text', text: m.content }],
        })),
      );
      this.loaded = true;
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not load the conversation.');
    }
  }

  async send(text: string): Promise<void> {
    if (!text || this.streaming()) {
      return;
    }
    this.error.set('');
    this.announcement.set('');
    const replyId = newId();
    this.items.update((list) => [
      ...list,
      { id: newId(), role: 'user', parts: [{ kind: 'text', text }] },
      { id: replyId, role: 'assistant', parts: [], streaming: true },
    ]);
    this.streaming.set(true);
    this.abort = new AbortController();
    try {
      for await (const event of this.api.chat(text, this.abort.signal)) {
        this.apply(replyId, event);
      }
      this.announcement.set('Ellie replied.');
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') {
        this.announcement.set('Stopped.');
      } else {
        this.error.set(e instanceof ApiError ? e.message : 'Something went wrong.');
        this.dropIfEmpty(replyId);
      }
    } finally {
      this.update(replyId, (item) => ({ ...item, streaming: false }));
      this.streaming.set(false);
      this.abort = null;
    }
  }

  stop(): void {
    this.abort?.abort();
  }

  async newConversation(): Promise<void> {
    try {
      await this.api.clearHistory();
      this.items.set([]);
      this.error.set('');
      this.announcement.set('Started a new conversation.');
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not clear the conversation.');
    }
  }

  private apply(replyId: string, event: ChatEvent): void {
    switch (event.type) {
      case 'delta':
        this.update(replyId, (item) => {
          const parts = [...item.parts];
          const last = parts.at(-1);
          if (last?.kind === 'text') {
            parts[parts.length - 1] = { kind: 'text', text: last.text + event.text };
          } else {
            parts.push({ kind: 'text', text: event.text });
          }
          return { ...item, parts };
        });
        break;
      case 'tool':
        this.update(replyId, (item) => {
          const parts = [...item.parts];
          let running = -1;
          for (let i = parts.length - 1; i >= 0 && running === -1; i--) {
            const p = parts[i];
            if (p.kind === 'tool' && p.name === event.name && p.phase === 'start') {
              running = i;
            }
          }
          if (event.phase !== 'start' && running !== -1) {
            parts[running] = { kind: 'tool', name: event.name, phase: event.phase };
          } else {
            parts.push({ kind: 'tool', name: event.name, phase: event.phase });
          }
          return { ...item, parts };
        });
        break;
      case 'approval':
        this.approvals.add(event.approval);
        this.update(replyId, (item) => ({
          ...item,
          parts: [...item.parts, { kind: 'approval', approval: event.approval, outcome: null }],
        }));
        this.announcement.set('Ellie is asking for your approval.');
        break;
      case 'approval_done':
        this.approvals.remove(event.id);
        this.update(replyId, (item) => ({
          ...item,
          parts: item.parts.map((p) =>
            p.kind === 'approval' && p.approval.id === event.id
              ? { ...p, outcome: event.outcome }
              : p,
          ),
        }));
        break;
    }
  }

  private update(id: string, change: (item: ChatItem) => ChatItem): void {
    this.items.update((list) => list.map((item) => (item.id === id ? change(item) : item)));
  }

  private dropIfEmpty(id: string): void {
    this.items.update((list) => list.filter((item) => item.id !== id || item.parts.length > 0));
  }
}
