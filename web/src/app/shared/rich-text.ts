import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { HlmCodeBlockImports } from '@spartan-ng/helm/code-block';

/**
 * A small Markdown subset for model replies: paragraphs, lists, code blocks, inline code
 * and bold. It builds a tree of plain strings that the template binds with interpolation,
 * so model output can never become HTML (no innerHTML, no sanitizer to get wrong).
 */
export type Inline = { kind: 'text' | 'code' | 'bold'; value: string };
export type Block =
  | { kind: 'p'; inlines: Inline[] }
  | { kind: 'heading'; inlines: Inline[] }
  | { kind: 'code'; lang: string; code: string }
  | { kind: 'ul' | 'ol'; items: Inline[][] };

const FENCE = /^\s*```\s*([\w+#.-]*)\s*$/;
const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING = /^\s{0,3}#{1,6}\s+(.*)$/;
const INLINE = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const at = match.index ?? 0;
    if (at > last) {
      out.push({ kind: 'text', value: text.slice(last, at) });
    }
    const token = match[0];
    out.push(
      token.startsWith('`')
        ? { kind: 'code', value: token.slice(1, -1) }
        : { kind: 'bold', value: token.slice(2, -2) },
    );
    last = at + token.length;
  }
  if (last < text.length) {
    out.push({ kind: 'text', value: text.slice(last) });
  }
  return out;
}

export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) {
      blocks.push({ kind: 'p', inlines: parseInline(paragraph.join('\n')) });
      paragraph = [];
    }
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const fence = FENCE.exec(line);
    if (fence) {
      flush();
      const code: string[] = [];
      i++;
      // A reply still streaming may not have closed its fence yet: show what there is.
      while (i < lines.length && !FENCE.test(lines[i])) {
        code.push(lines[i]);
        i++;
      }
      blocks.push({ kind: 'code', lang: fence[1] ?? '', code: code.join('\n') });
      continue;
    }
    const listKind = BULLET.test(line) ? 'ul' : NUMBERED.test(line) ? 'ol' : null;
    if (listKind) {
      flush();
      const pattern = listKind === 'ul' ? BULLET : NUMBERED;
      const items: Inline[][] = [];
      while (i < lines.length && pattern.test(lines[i])) {
        items.push(parseInline(pattern.exec(lines[i])![1]));
        i++;
      }
      i--;
      blocks.push({ kind: listKind, items });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      flush();
      blocks.push({ kind: 'heading', inlines: parseInline(heading[1]) });
      continue;
    }
    if (line.trim() === '') {
      flush();
    } else {
      paragraph.push(line);
    }
  }
  flush();
  return blocks;
}

@Component({
  selector: 'app-rich-text',
  imports: [NgTemplateOutlet, HlmCodeBlockImports],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex min-w-0 flex-col gap-3 leading-relaxed' },
  template: `
    <ng-template #inlines let-parts>
      @for (part of parts; track $index) {
        @switch (part.kind) {
          @case ('code') {
            <code class="bg-muted rounded px-1 py-0.5 font-mono text-[0.85em]">{{
              part.value
            }}</code>
          }
          @case ('bold') {
            <strong class="font-semibold">{{ part.value }}</strong>
          }
          @default {
            {{ part.value }}
          }
        }
      }
    </ng-template>

    @for (block of blocks(); track $index; let last = $last) {
      @switch (block.kind) {
        @case ('p') {
          <p class="whitespace-pre-wrap break-words" [class.stream-caret]="streaming() && last">
            <ng-container *ngTemplateOutlet="inlines; context: { $implicit: block.inlines }" />
          </p>
        }
        @case ('heading') {
          <p class="font-semibold" [class.stream-caret]="streaming() && last">
            <ng-container *ngTemplateOutlet="inlines; context: { $implicit: block.inlines }" />
          </p>
        }
        @case ('code') {
          <div hlmCodeBlock size="sm" class="max-w-full">
            <div hlmCodeBlockHeader>
              <span hlmCodeBlockTitle class="font-mono">{{ block.lang || 'text' }}</span>
              <div hlmCodeBlockActions>
                <button hlmCodeBlockCopyButton [value]="block.code"></button>
              </div>
            </div>
            <pre hlmCodeBlockContent [code]="block.code" class="text-xs"></pre>
          </div>
        }
        @case ('ul') {
          <ul class="ms-5 list-disc space-y-1 marker:text-muted-foreground">
            @for (item of block.items; track $index) {
              <li><ng-container *ngTemplateOutlet="inlines; context: { $implicit: item }" /></li>
            }
          </ul>
        }
        @case ('ol') {
          <ol class="ms-5 list-decimal space-y-1 marker:text-muted-foreground">
            @for (item of block.items; track $index) {
              <li><ng-container *ngTemplateOutlet="inlines; context: { $implicit: item }" /></li>
            }
          </ol>
        }
      }
    }
  `,
})
export class RichText {
  readonly text = input.required<string>();
  /** Show a caret after the last paragraph while the reply is still arriving. */
  readonly streaming = input(false);
  protected readonly blocks = computed(() => parseBlocks(this.text()));
}
