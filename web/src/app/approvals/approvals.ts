import { Component, ElementRef, OnInit, inject, signal, viewChild } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { lucideRefreshCw, lucideShieldCheck, lucideUserCheck } from '@ng-icons/lucide';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { ApiError, ApiService, PendingUser } from '../core/api.service';
import { ApprovalsStore } from '../core/approvals.store';
import { ApprovalCard } from '../shared/approval-card';
import { PageHeader } from '../shared/page-header';

@Component({
  selector: 'app-approvals',
  imports: [NgIcon, HlmButtonImports, ApprovalCard, PageHeader],
  providers: [provideIcons({ lucideRefreshCw, lucideShieldCheck, lucideUserCheck })],
  templateUrl: './approvals.html',
  host: { class: 'flex min-h-0 flex-1 flex-col' },
})
export class Approvals implements OnInit {
  private readonly api = inject(ApiService);
  protected readonly store = inject(ApprovalsStore);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('confirm');
  private opener: HTMLElement | null = null;

  protected readonly pending = signal<PendingUser[]>([]);
  protected readonly allowed = signal<number[]>([]);
  protected readonly candidate = signal<PendingUser | null>(null);
  protected readonly error = signal('');
  protected readonly loading = signal(false);
  protected readonly announcement = signal('');

  ngOnInit(): Promise<void> {
    return this.refresh();
  }

  protected async refresh(): Promise<void> {
    this.error.set('');
    this.loading.set(true);
    try {
      const [p, a] = await Promise.all([
        this.api.pending(),
        this.api.allowed(),
        this.store.refresh(),
      ]);
      this.pending.set(p.pending);
      this.allowed.set(a.allowed);
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not load approvals.');
    } finally {
      this.loading.set(false);
    }
  }

  protected initial(name: string): string {
    return (name.trim()[0] ?? '?').toUpperCase();
  }

  /** Approving gives someone access to your assistant and your NVIDIA quota, so confirm first. */
  protected askToApprove(user: PendingUser, event: Event): void {
    this.opener = event.currentTarget as HTMLElement;
    this.candidate.set(user);
    this.dialog().nativeElement.showModal();
  }

  protected async onDialogClose(): Promise<void> {
    const user = this.candidate();
    const confirmed = this.dialog().nativeElement.returnValue === 'approve';
    this.candidate.set(null);
    if (user && confirmed) {
      try {
        await this.api.allow(user.user_id);
        this.announcement.set(`Approved ${user.first_name || user.user_id}.`);
      } catch (e) {
        this.error.set(e instanceof ApiError ? e.message : 'Could not approve.');
      }
      await this.refresh();
    }
    // The pending row may be gone after approval, so fall back to the page heading.
    const target = this.opener?.isConnected
      ? this.opener
      : document.querySelector<HTMLElement>('main h1');
    target?.focus();
    this.opener = null;
  }

  protected async remove(id: number): Promise<void> {
    try {
      await this.api.deny(id);
      this.announcement.set(`Removed user ${id}.`);
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not remove.');
    }
    await this.refresh();
    document.querySelector<HTMLElement>('main h1')?.focus();
  }
}
