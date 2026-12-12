import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { vi } from 'vitest';
import { ApiError, ApiService } from './api.service';

function streamOf(...chunks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const c of chunks) {
          controller.enqueue(encoder.encode(c));
        }
        controller.close();
      },
    }),
    { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
  );
}

describe('ApiService', () => {
  let api: ApiService;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    api = TestBed.inject(ApiService);
    vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => vi.unstubAllGlobals());

  it('signs in only when the brain accepts the token', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{"ok":true}', { status: 200 }));
    expect(await api.signIn('  good-token  ')).toBe('ok');
    expect(api.signedIn()).toBe(true);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/v1/ping');
    expect(init.headers.Authorization).toBe('Bearer good-token');
    expect(init.credentials).toBe('omit');
  });

  it('rejects a wrong token without signing in', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 401 }));
    expect(await api.signIn('bad')).toBe('invalid');
    expect(api.signedIn()).toBe(false);
  });

  it('reports an unreachable brain', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('network'));
    expect(await api.signIn('x')).toBe('unreachable');
    expect(await api.signIn('   ')).toBe('invalid');
  });

  it('never stores the token in the browser', async () => {
    fetchMock.mockResolvedValue(new Response('{"ok":true}', { status: 200 }));
    await api.signIn('secret-token-value');
    const dump =
      JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }) + document.cookie;
    expect(dump).not.toContain('secret-token-value');
  });

  it('refuses authenticated calls before sign-in', async () => {
    await expect(api.audit()).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('signs out when the brain answers 401 mid-session', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));
    await api.signIn('t');
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 401 }));
    await expect(api.audit()).rejects.toBeInstanceOf(ApiError);
    expect(api.signedIn()).toBe(false);
  });

  it('streams chat deltas across chunk boundaries', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));
    await api.signIn('t');
    fetchMock.mockResolvedValueOnce(
      streamOf('data: {"delta":"Hel', 'lo"}\n\ndata: {"delta":" there"}\n\n', 'data: [DONE]\n\n'),
    );
    const parts: string[] = [];
    for await (const e of api.chat('hi')) {
      if (e.type === 'delta') {
        parts.push(e.text);
      }
    }
    expect(parts.join('')).toBe('Hello there');
    const [, init] = fetchMock.mock.calls[1];
    expect(init.headers.Authorization).toBe('Bearer t');
    expect(JSON.parse(init.body)).toEqual({ message: 'hi' });
  });

  it('turns an SSE error event into an ApiError', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));
    await api.signIn('t');
    fetchMock.mockResolvedValueOnce(streamOf('event: error\ndata: {"error":"NVIDIA is busy"}\n\n'));
    await expect(
      (async () => {
        for await (const _ of api.chat('hi')) {
          void _;
        }
      })(),
    ).rejects.toThrow('NVIDIA is busy');
  });

  it('reads tool and approval events and drops malformed ones', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));
    await api.signIn('t');
    fetchMock.mockResolvedValueOnce(
      streamOf(
        'event: tool\ndata: {"name":"write_file","phase":"start"}\n\n',
        'event: approval\ndata: {"id":"abc","tool":"write_file","description":"Write x",' +
          '"detail":"body","tainted":true,"created":1,"expires_in":120}\n\n',
        'event: approval_done\ndata: {"id":"abc","outcome":"approved"}\n\n',
        'event: tool\ndata: {"name":"write_file","phase":"exploded"}\n\n',
        'event: approval\ndata: not json\n\n',
        'data: [DONE]\n\n',
      ),
    );
    const events = [];
    for await (const e of api.chat('hi')) {
      events.push(e);
    }
    expect(events).toEqual([
      { type: 'tool', name: 'write_file', phase: 'start' },
      {
        type: 'approval',
        approval: {
          id: 'abc',
          tool: 'write_file',
          description: 'Write x',
          detail: 'body',
          tainted: true,
          sources: [],
          warnings: [],
          created: 1,
          expires_in: 120,
        },
      },
      { type: 'approval_done', id: 'abc', outcome: 'approved' },
    ]);
  });

  it('answers an approval by id only', async () => {
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 200 }));
    await api.signIn('t');
    fetchMock.mockResolvedValueOnce(new Response('{"id":"a/b","approved":false}', { status: 200 }));
    await api.decide('a/b', false);
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe('/v1/approvals/a%2Fb');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ approve: false });
  });
});
