import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { SseParser } from './sse';

export interface Health {
  status: string;
  version: string;
  model_configured: boolean;
  telegram_configured: boolean;
}

export interface AuditEvent {
  id: number;
  ts: number;
  kind: string;
  detail: Record<string, string | number | boolean | null>;
}

export interface PendingUser {
  user_id: number;
  first_name: string;
  username: string;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export type SignInResult = 'ok' | 'invalid' | 'unreachable';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
  }
}

/**
 * Talks to the local brain. The API token lives only in this signal: it is never written
 * to localStorage, sessionStorage, cookies or the URL, so reloading the page signs out.
 */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly router = inject(Router);
  private readonly token = signal<string | null>(null);
  readonly signedIn = computed(() => this.token() !== null);

  async signIn(candidate: string): Promise<SignInResult> {
    const token = candidate.trim();
    if (!token) {
      return 'invalid';
    }
    try {
      const response = await fetch('/v1/ping', { ...this.baseInit(token) });
      if (response.status === 401) {
        return 'invalid';
      }
      if (!response.ok) {
        return 'unreachable';
      }
    } catch {
      return 'unreachable';
    }
    this.token.set(token);
    return 'ok';
  }

  signOut(): void {
    this.token.set(null);
    void this.router.navigateByUrl('/login');
  }

  health(): Promise<Health> {
    return this.json<Health>('/health', false);
  }

  audit(limit = 100): Promise<{ events: AuditEvent[] }> {
    return this.json(`/v1/audit?limit=${limit}`);
  }

  pending(): Promise<{ pending: PendingUser[] }> {
    return this.json('/v1/telegram/pending');
  }

  allowed(): Promise<{ allowed: number[] }> {
    return this.json('/v1/telegram/allowed');
  }

  allow(userId: number): Promise<unknown> {
    return this.json('/v1/telegram/allow', true, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_id: userId }),
    });
  }

  deny(userId: number): Promise<unknown> {
    return this.json(`/v1/telegram/allow/${userId}`, true, { method: 'DELETE' });
  }

  async history(): Promise<ChatMessage[]> {
    return (await this.json<{ messages: ChatMessage[] }>('/v1/chat/history')).messages;
  }

  clearHistory(): Promise<unknown> {
    return this.json('/v1/chat/history', true, { method: 'DELETE' });
  }

  /** Streams the reply as text pieces. Throws ApiError if the model reports a problem. */
  async *chat(message: string, signal?: AbortSignal): AsyncGenerator<string> {
    const response = await this.send('/v1/chat', true, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message }),
      signal,
    });
    if (!response.body) {
      throw new ApiError('The browser did not provide a response stream.', null);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          return;
        }
        for (const event of parser.push(decoder.decode(value, { stream: true }))) {
          if (event.event === 'error') {
            throw new ApiError(readField(event.data, 'error') ?? 'The model had a problem.', null);
          }
          if (event.data === '[DONE]') {
            return;
          }
          const delta = readField(event.data, 'delta');
          if (delta) {
            yield delta;
          }
        }
      }
    } finally {
      void reader.cancel().catch(() => undefined);
    }
  }

  // ----- internals -----

  private baseInit(token: string): RequestInit {
    return {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
    };
  }

  private async send(path: string, auth: boolean, init: RequestInit = {}): Promise<Response> {
    const token = this.token();
    if (auth && token === null) {
      throw new ApiError('Not signed in.', 401);
    }
    const base = token ? this.baseInit(token) : { cache: 'no-store' as const };
    let response: Response;
    try {
      response = await fetch(path, {
        ...base,
        ...init,
        headers: { ...(auth ? base.headers : {}), ...init.headers },
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        throw error;
      }
      throw new ApiError('Cannot reach the brain. Is it running?', null);
    }
    if (response.status === 401) {
      this.signOut();
      throw new ApiError('Your session ended. Sign in again.', 401);
    }
    if (!response.ok) {
      throw new ApiError(await describeFailure(response), response.status);
    }
    return response;
  }

  private async json<T>(path: string, auth = true, init: RequestInit = {}): Promise<T> {
    return (await this.send(path, auth, init)).json() as Promise<T>;
  }
}

function readField(data: string, field: string): string | undefined {
  try {
    const value: unknown = JSON.parse(data);
    if (value && typeof value === 'object' && field in value) {
      const field_value = (value as Record<string, unknown>)[field];
      return typeof field_value === 'string' ? field_value : undefined;
    }
  } catch {
    // not JSON: ignore
  }
  return undefined;
}

async function describeFailure(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') {
      return body.detail;
    }
  } catch {
    // fall through
  }
  return `Request failed (status ${response.status}).`;
}
