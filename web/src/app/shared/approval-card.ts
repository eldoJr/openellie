import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  lucideBan,
  lucideCheck,
  lucideClock,
  lucideShieldAlert,
  lucideTriangleAlert,
} from '@ng-icons/lucide';
import { HlmBadgeImports } from '@spartan-ng/helm/badge';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { HlmSpinnerImports } from '@spartan-ng/helm/spinner';
import { Approval, ApprovalOutcome } from '../core/api.service';
import { ApprovalsStore } from '../core/approvals.store';
import { TOOL_ICONS, toolInfo } from './tools';

let nextCard = 0;

/**
 * Shows exactly what Ellie wants to do, as the brain stored it. The text comes from the
 * brain already made safe to show (one line, visible control characters, a │ gutter on
 * code) and is bound as text. Approve and Cancel send only the request's id.
 */
@Component({
  selector: 'app-approval-card',
  imports: [NgIcon, HlmBadgeImports, HlmButtonImports, HlmSpinnerImports],
  providers: [
    provideIcons({
      ...TOOL_ICONS,
      lucideBan,
      lucideCheck,
      lucideClock,
      lucideShieldAlert,
      lucideTriangleAlert,
    }),
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <section
      class="enter-scale bg-card text-card-foreground relative overflow-hidden rounded-xl border shadow-xs"
      [class.opacity-70]="outcome() !== null && outcome() !== 'approved'"
      [attr.aria-labelledby]="titleId"
      data-testid="approval"
    >
      <header class="flex items-center gap-2 border-b px-3 py-2">
        <span
          class="bg-muted text-muted-foreground flex size-6 items-center justify-center rounded-md"
        >
          <ng-icon [name]="icon()" class="text-[14px]" />
        </span>
        <h3 [id]="titleId" class="text-[13px] font-medium">
          {{ outcome() === null ? 'Approval needed' : outcomeLabel() }}
        </h3>
        <span hlmBadge variant="outline" class="ms-auto font-mono text-[11px] font-normal">
          {{ approval().tool }}
        </span>
      </header>

      <div class="space-y-3 px-3 py-3">
        <p class="text-sm break-words" data-testid="approval-description">
          {{ approval().description }}
        </p>
        @if (approval().detail) {
          <pre
            class="bg-muted/60 max-h-72 overflow-auto rounded-lg border p-2.5 font-mono text-xs leading-relaxed whitespace-pre"
            tabindex="0"
            aria-label="Full content of this action"
            data-testid="approval-detail"
            >{{ approval().detail }}</pre>
        }
        @for (warning of approval().warnings; track $index) {
          <div
            role="alert"
            class="border-destructive/30 bg-destructive/5 text-foreground flex gap-2 rounded-lg border px-2.5 py-2 text-xs leading-relaxed"
            data-testid="approval-warning"
          >
            <ng-icon name="lucideShieldAlert" class="text-destructive mt-px shrink-0 text-[14px]" />
            <p>{{ warning }}</p>
          </div>
        }
        @if (approval().tainted) {
          <div
            role="note"
            class="border-warning/30 bg-warning/10 text-foreground flex gap-2 rounded-lg border px-2.5 py-2 text-xs leading-relaxed"
          >
            <ng-icon name="lucideTriangleAlert" class="text-warning mt-px shrink-0 text-[14px]" />
            <p>
              This request involves content from outside: a web page, search result, file or earlier
              answer based on one. Approve only if this is what you asked for.
              @if (approval().sources.length) {
                <span class="text-muted-foreground mt-1 block" data-testid="approval-sources">
                  Read before this: {{ approval().sources.join(', ') }}.
                </span>
              }
            </p>
          </div>
        }
      </div>

      <footer class="bg-muted/40 flex min-h-11 items-center gap-2 border-t px-3 py-2">
        @if (outcome() === null) {
          <span class="text-muted-foreground flex items-center gap-1.5 text-xs tabular-nums">
            <ng-icon name="lucideClock" class="text-[13px]" />
            @if (secondsLeft() > 0) {
              Expires in {{ clock() }}
            } @else {
              Expiring…
            }
          </span>
          <div class="ms-auto flex items-center gap-1.5">
            <button
              hlmBtn
              variant="ghost"
              size="sm"
              type="button"
              [disabled]="busy()"
              (click)="answer(false)"
            >
              Cancel
            </button>
            <button hlmBtn size="sm" type="button" [disabled]="busy()" (click)="answer(true)">
              @if (busy()) {
                <hlm-spinner class="size-3.5" aria-hidden="true" />
              }
              Approve
            </button>
          </div>
          <span
            class="countdown bg-foreground/15 absolute inset-x-0 bottom-0 h-px"
            [style.--countdown]="secondsLeft() + 's'"
            aria-hidden="true"
          ></span>
        } @else {
          <span class="flex items-center gap-1.5 text-xs" [class]="outcomeTone()" role="status">
            <ng-icon
              [name]="outcome() === 'approved' ? 'lucideCheck' : 'lucideBan'"
              class="text-[13px]"
            />
            {{ outcomeDetail() }}
          </span>
        }
      </footer>
    </section>
  `,
})
export class ApprovalCard {
  private readonly store = inject(ApprovalsStore);
  readonly approval = input.required<Approval>();
  readonly outcome = input<ApprovalOutcome | null>(null);

  protected readonly titleId = `approval-title-${++nextCard}`;
  protected readonly icon = computed(() => toolInfo(this.approval().tool).icon);
  protected readonly busy = computed(() => this.store.answering().has(this.approval().id));
  protected readonly secondsLeft = computed(() => this.store.secondsLeft(this.approval()));
  protected readonly clock = computed(() => {
    const s = this.secondsLeft();
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  });
  protected readonly outcomeLabel = computed(
    () =>
      ({ approved: 'Approved', cancelled: 'Cancelled', expired: 'Expired' })[
        this.outcome() ?? 'expired'
      ],
  );
  protected readonly outcomeDetail = computed(() =>
    this.outcome() === 'approved'
      ? 'You approved this.'
      : `${this.outcomeLabel()}. Nothing was done.`,
  );
  protected readonly outcomeTone = computed(() =>
    this.outcome() === 'approved' ? 'text-success' : 'text-muted-foreground',
  );

  protected answer(approve: boolean): void {
    void this.store.decide(this.approval(), approve);
  }
}
