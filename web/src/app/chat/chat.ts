import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  lucideArrowUp,
  lucideBan,
  lucideCircleX,
  lucidePlus,
  lucideSquare,
  lucideTriangleAlert,
} from '@ng-icons/lucide';
import { HlmBubbleImports } from '@spartan-ng/helm/bubble';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { HlmKbdImports } from '@spartan-ng/helm/kbd';
import { HlmMessageImports } from '@spartan-ng/helm/message';
import { HlmMessageScrollerImports } from '@spartan-ng/helm/message-scroller';
import { HlmSpinnerImports } from '@spartan-ng/helm/spinner';
import { HlmTraceImports } from '@spartan-ng/helm/trace';
import { ToolPhase } from '../core/api.service';
import { ApprovalsStore } from '../core/approvals.store';
import { ChatItem, ChatStore } from '../core/chat.store';
import { ApprovalCard } from '../shared/approval-card';
import { BrandMark } from '../shared/brand';
import { PageHeader } from '../shared/page-header';
import { RichText } from '../shared/rich-text';
import { TOOL_ICONS, toolInfo } from '../shared/tools';

@Component({
  selector: 'app-chat',
  imports: [
    NgIcon,
    HlmBubbleImports,
    HlmButtonImports,
    HlmKbdImports,
    HlmMessageImports,
    HlmMessageScrollerImports,
    HlmSpinnerImports,
    HlmTraceImports,
    ApprovalCard,
    BrandMark,
    PageHeader,
    RichText,
  ],
  providers: [
    provideIcons({
      ...TOOL_ICONS,
      lucideArrowUp,
      lucideBan,
      lucideCircleX,
      lucidePlus,
      lucideSquare,
      lucideTriangleAlert,
    }),
  ],
  templateUrl: './chat.html',
  host: { class: 'flex min-h-0 flex-1 flex-col' },
})
export class Chat implements OnInit {
  protected readonly store = inject(ChatStore);
  private readonly approvals = inject(ApprovalsStore);
  protected readonly draft = signal('');
  protected readonly suggestions = [
    'Search the web for today’s top tech news',
    'What did I tell you about my dentist?',
    'Write a shopping list to list.txt',
    'Work out 18% of 2,450 exactly',
  ];
  protected readonly subtitle = computed(() =>
    this.approvals.count() > 0 ? `${this.approvals.count()} waiting for approval` : '',
  );

  ngOnInit(): Promise<void> {
    return this.store.load();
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

  protected send(event: Event): void {
    event.preventDefault();
    const text = this.draft().trim();
    if (!text || this.store.streaming()) {
      return;
    }
    this.draft.set('');
    void this.store.send(text);
  }

  protected useSuggestion(text: string, box: HTMLTextAreaElement): void {
    this.draft.set(text);
    box.focus();
  }

  protected textOf(item: ChatItem): string {
    return item.parts.map((p) => (p.kind === 'text' ? p.text : '')).join('');
  }

  protected toolLabel(name: string, phase: ToolPhase): string {
    const info = toolInfo(name);
    if (phase === 'start') {
      return info.running;
    }
    if (phase === 'declined') {
      return `${info.running}: not approved`;
    }
    return phase === 'error' ? `${info.running}: failed` : info.done;
  }

  protected toolIcon(name: string): string {
    return toolInfo(name).icon;
  }

  protected traceStatus(phase: ToolPhase): 'running' | 'error' | 'pending' | undefined {
    return phase === 'start' ? 'running' : phase === 'error' ? 'error' : undefined;
  }
}
