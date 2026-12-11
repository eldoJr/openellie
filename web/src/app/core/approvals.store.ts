import { Injectable, computed, effect, inject, signal } from '@angular/core';
import { toast } from '@spartan-ng/brain/sonner';
import { ApiError, ApiService, Approval } from './api.service';

const POLL_MS = 4000;

/**
 * Actions waiting for the user's answer, from every web chat stream and from polling.
 * Deadlines are kept in this browser's clock (time seen + seconds left), so a clock
 * difference between the browser and the brain cannot shorten or extend them.
 */
@Injectable({ providedIn: 'root' })
export class ApprovalsStore {
  private readonly api = inject(ApiService);
  private readonly deadlines = new Map<string, number>();
  private poller: ReturnType<typeof setInterval> | null = null;

  readonly pending = signal<Approval[]>([]);
  readonly count = computed(() => this.pending().length);
  readonly answering = signal<ReadonlySet<string>>(new Set());
  /** Ticks once a second while something is waiting, for countdowns. */
  readonly now = signal(Date.now());

  constructor() {
    effect((onCleanup) => {
      if (this.count() === 0) {
        return;
      }
      const timer = setInterval(() => {
        this.now.set(Date.now());
        this.dropExpired();
      }, 1000);
      onCleanup(() => clearInterval(timer));
    });
  }

  secondsLeft(approval: Approval): number {
    const deadline = this.deadlines.get(approval.id) ?? this.now() + approval.expires_in * 1000;
    return Math.max(0, Math.ceil((deadline - this.now()) / 1000));
  }

  add(approval: Approval): void {
    if (!this.deadlines.has(approval.id)) {
      this.deadlines.set(approval.id, Date.now() + approval.expires_in * 1000);
    }
    this.now.set(Date.now());
    this.pending.update((list) =>
      list.some((a) => a.id === approval.id) ? list : [...list, approval],
    );
  }

  remove(id: string): void {
    this.deadlines.delete(id);
    this.pending.update((list) => list.filter((a) => a.id !== id));
  }

  async refresh(): Promise<void> {
    try {
      const fresh = await this.api.approvals();
      const ids = new Set(fresh.map((a) => a.id));
      for (const id of [...this.deadlines.keys()]) {
        if (!ids.has(id)) {
          this.deadlines.delete(id);
        }
      }
      this.pending.set([]);
      fresh.forEach((a) => this.add(a));
    } catch {
      // A failed poll keeps what is shown; the next poll tries again.
    }
  }

  /** Poll while the tab is visible, so approvals from another tab show up here too. */
  startPolling(): void {
    if (this.poller !== null) {
      return;
    }
    void this.refresh();
    this.poller = setInterval(() => {
      if (document.visibilityState === 'visible') {
        void this.refresh();
      }
    }, POLL_MS);
  }

  stopPolling(): void {
    if (this.poller !== null) {
      clearInterval(this.poller);
      this.poller = null;
    }
  }

  async decide(approval: Approval, approve: boolean): Promise<boolean> {
    if (this.answering().has(approval.id)) {
      return false;
    }
    this.answering.update((s) => new Set([...s, approval.id]));
    try {
      await this.api.decide(approval.id, approve);
      this.remove(approval.id);
      toast(approve ? 'Approved' : 'Cancelled', {
        description: approve ? approval.description : 'Nothing was done.',
      });
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        this.remove(approval.id);
        toast.error('This request has expired', { description: 'Nothing was done.' });
      } else {
        toast.error('Could not send your answer', {
          description: e instanceof ApiError ? e.message : 'Try again.',
        });
      }
      return false;
    } finally {
      this.answering.update((s) => {
        const next = new Set(s);
        next.delete(approval.id);
        return next;
      });
    }
  }

  private dropExpired(): void {
    const now = Date.now();
    const expired = this.pending().filter((a) => (this.deadlines.get(a.id) ?? 0) <= now);
    expired.forEach((a) => this.remove(a.id));
  }
}
