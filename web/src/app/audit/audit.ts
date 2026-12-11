import { Component, OnInit, inject, signal } from '@angular/core';
import { ApiError, ApiService, AuditEvent } from '../core/api.service';

@Component({
  selector: 'app-audit',
  templateUrl: './audit.html',
})
export class Audit implements OnInit {
  private readonly api = inject(ApiService);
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
      this.error.set(e instanceof ApiError ? e.message : 'Could not load the audit log.');
    } finally {
      this.loading.set(false);
    }
  }

  protected when(ts: number): string {
    return new Date(ts * 1000).toLocaleString();
  }

  protected details(detail: AuditEvent['detail']): string {
    return Object.entries(detail)
      .map(([key, value]) => `${key}=${value}`)
      .join(' ');
  }
}
