import { Component, ElementRef, OnInit, inject, signal, viewChild } from '@angular/core';
import { ApiError, ApiService, PendingUser } from '../core/api.service';

@Component({
  selector: 'app-approvals',
  templateUrl: './approvals.html',
})
export class Approvals implements OnInit {
  private readonly api = inject(ApiService);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('confirm');
  private opener: HTMLElement | null = null;

  protected readonly pending = signal<PendingUser[]>([]);
  protected readonly allowed = signal<number[]>([]);
  protected readonly candidate = signal<PendingUser | null>(null);
  protected readonly error = signal('');
  protected readonly announcement = signal('');

  ngOnInit(): Promise<void> {
    return this.refresh();
  }

  protected async refresh(): Promise<void> {
    this.error.set('');
    try {
      const [p, a] = await Promise.all([this.api.pending(), this.api.allowed()]);
      this.pending.set(p.pending);
      this.allowed.set(a.allowed);
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not load approvals.');
    }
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
    const target = this.opener?.isConnected ? this.opener : document.querySelector<HTMLElement>('main h1');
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
