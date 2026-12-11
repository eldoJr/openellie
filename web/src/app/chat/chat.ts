import { Component, ElementRef, OnInit, inject, signal, viewChild } from '@angular/core';
import { ApiError, ApiService, ChatMessage } from '../core/api.service';

@Component({
  selector: 'app-chat',
  templateUrl: './chat.html',
})
export class Chat implements OnInit {
  private readonly api = inject(ApiService);
  private readonly log = viewChild.required<ElementRef<HTMLElement>>('log');
  private abort: AbortController | null = null;

  protected readonly messages = signal<ChatMessage[]>([]);
  protected readonly draft = signal('');
  protected readonly streaming = signal(false);
  protected readonly error = signal('');
  /** One polite announcement per reply. Announcing every token would be unusable. */
  protected readonly announcement = signal('');

  async ngOnInit(): Promise<void> {
    try {
      this.messages.set(await this.api.history());
      this.scrollToEnd(true);
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not load the conversation.');
    }
  }

  protected onInput(event: Event): void {
    this.draft.set((event.target as HTMLTextAreaElement).value);
  }

  /**
   * Enter sends, Shift+Enter adds a line. While an input method (Japanese, Chinese,
   * Korean) is composing text, Enter only confirms the candidate, so it must not send.
   * keyCode 229 covers Safari, which reports isComposing too late.
   */
  protected onKeydown(event: KeyboardEvent, form: HTMLFormElement): void {
    if (event.key !== 'Enter' || event.shiftKey) {
      return;
    }
    event.preventDefault();
    if (event.isComposing || event.keyCode === 229) {
      return;
    }
    form.requestSubmit();
  }

  protected async send(event: Event): Promise<void> {
    event.preventDefault();
    const text = this.draft().trim();
    if (!text || this.streaming()) {
      return;
    }
    this.error.set('');
    this.announcement.set('');
    this.draft.set('');
    this.messages.update((m) => [...m, { role: 'user', content: text }, { role: 'assistant', content: '' }]);
    this.streaming.set(true);
    this.scrollToEnd(true);
    this.abort = new AbortController();
    try {
      for await (const delta of this.api.chat(text, this.abort.signal)) {
        this.appendToReply(delta);
        this.scrollToEnd(false);
      }
      this.announcement.set('Ellie replied.');
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') {
        this.announcement.set('Stopped.');
      } else {
        this.error.set(e instanceof ApiError ? e.message : 'Something went wrong.');
        this.dropEmptyReply();
      }
    } finally {
      this.streaming.set(false);
      this.abort = null;
    }
  }

  protected stop(): void {
    this.abort?.abort();
  }

  protected async newConversation(): Promise<void> {
    try {
      await this.api.clearHistory();
      this.messages.set([]);
      this.error.set('');
      this.announcement.set('Started a new conversation.');
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not clear the conversation.');
    }
  }

  private appendToReply(delta: string): void {
    this.messages.update((list) => {
      const copy = [...list];
      const last = copy[copy.length - 1];
      copy[copy.length - 1] = { ...last, content: last.content + delta };
      return copy;
    });
  }

  private dropEmptyReply(): void {
    this.messages.update((list) =>
      list.length > 0 && list[list.length - 1].content === '' ? list.slice(0, -1) : list,
    );
  }

  /** Follow the stream only while the reader is already at the bottom. */
  private scrollToEnd(force: boolean): void {
    requestAnimationFrame(() => {
      const el = this.log().nativeElement;
      const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      if (force || nearBottom) {
        el.scrollTop = el.scrollHeight;
      }
    });
  }
}
