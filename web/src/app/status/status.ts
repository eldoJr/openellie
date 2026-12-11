import { Component, OnInit, inject, signal } from '@angular/core';
import { ApiError, ApiService, Health } from '../core/api.service';

@Component({
  selector: 'app-status',
  templateUrl: './status.html',
})
export class Status implements OnInit {
  private readonly api = inject(ApiService);
  protected readonly health = signal<Health | null>(null);
  protected readonly error = signal('');
  protected readonly loading = signal(false);

  ngOnInit(): Promise<void> {
    return this.refresh();
  }

  protected async refresh(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      this.health.set(await this.api.health());
    } catch (e) {
      this.health.set(null);
      this.error.set(e instanceof ApiError ? e.message : 'Could not read status.');
    } finally {
      this.loading.set(false);
    }
  }
}
