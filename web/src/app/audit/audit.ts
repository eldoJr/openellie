import { Component, OnInit, inject, signal } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { lucideRefreshCw } from '@ng-icons/lucide';
import { HlmButtonImports } from '@spartan-ng/helm/button';
import { HlmSkeletonImports } from '@spartan-ng/helm/skeleton';
import { HlmTableImports } from '@spartan-ng/helm/table';
import { ApiError, ApiService, AuditEvent } from '../core/api.service';
import { PageHeader } from '../shared/page-header';

const DENIED = new Set(['tool_denied', 'denied', 'rate_limited', 'model_error', 'removed']);

@Component({
  selector: 'app-audit',
  imports: [NgIcon, HlmButtonImports, HlmSkeletonImports, HlmTableImports, PageHeader],
  providers: [provideIcons({ lucideRefreshCw })],
  templateUrl: './audit.html',
  host: { class: 'flex min-h-0 flex-1 flex-col' },
})
export class Audit implements OnInit {
  private readonly api = inject(ApiService);
  private readonly relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
  protected readonly events = signal<AuditEvent[]>([]);
  protected readonly error = signal('');
  protected readonly loading = signal(false);

  ngOnInit(): Promise<void> {
    return this.refresh();
  }

  protected async refresh(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      this.events.set((await this.api.audit(100)).events);
    } catch (e) {
      this.error.set(e instanceof ApiError ? e.message : 'Could not load the activity log.');
    } finally {
      this.loading.set(false);
    }
  }

  /** "3 min ago" for today, a date and time for anything older. */
  protected when(ts: number): string {
    const seconds = Math.round(ts - Date.now() / 1000);
    if (seconds > -60) {
      return this.relative.format(0, 'second');
    }
    if (seconds > -3600) {
      return this.relative.format(Math.round(seconds / 60), 'minute');
    }
    if (seconds > -6 * 3600) {
      return this.relative.format(Math.round(seconds / 3600), 'hour');
    }
    return new Date(ts * 1000).toLocaleString(undefined, {
      dateStyle: 'medium',
      timeStyle: 'short',
    });
  }

  protected full(ts: number): string {
    return new Date(ts * 1000).toLocaleString();
  }

  protected iso(ts: number): string {
    return new Date(ts * 1000).toISOString();
  }

  protected dot(e: AuditEvent): string {
    if (DENIED.has(e.kind) || e.detail['ok'] === false || e.detail['approved'] === false) {
      return 'bg-destructive';
    }
    return e.kind.startsWith('tool') ? 'bg-success' : 'bg-muted-foreground/40';
  }

  protected details(detail: AuditEvent['detail']): string {
    return Object.entries(detail)
      .map(([key, value]) => `${key}=${value}`)
      .join(' ');
  }
}
