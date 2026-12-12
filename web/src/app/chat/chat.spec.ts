import { ComponentFixture, TestBed } from '@angular/core/testing';
import { vi } from 'vitest';
import { ApiError, ApiService, Approval, ChatEvent } from '../core/api.service';
import { Chat } from './chat';

/**
 * Wait until `check` passes, re-rendering between tries. A reply streams through several
 * async steps, so a fixed number of ticks is not enough on a slow or cold machine.
 */
async function until(fixture: ComponentFixture<unknown>, check: () => void, timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    await fixture.whenStable();
    fixture.detectChanges();
    try {
      check();
      return;
    } catch (error) {
      if (Date.now() > deadline) {
        throw error;
      }
      await new Promise((r) => setTimeout(r, 10));
    }
  }
}

const delta = (text: string): ChatEvent => ({ type: 'delta', text });

function reply(...events: (ChatEvent | string)[]) {
  return async function* () {
    for (const e of events) {
      yield typeof e === 'string' ? delta(e) : e;
    }
  };
}

const APPROVAL: Approval = {
  id: 'abc123',
  tool: 'write_file',
  description: 'Write list.txt in the workspace',
  detail: '(5 characters, 1 lines)\n│ milk',
  tainted: true,
  sources: ['a web page on evil.example'],
  warnings: ['Text Ellie read looks like instructions to her (tells Ellie to use her tools).'],
  created: 1,
  expires_in: 120,
};

describe('Chat', () => {
  function setup(chat: () => AsyncGenerator<ChatEvent> = reply('Hello')) {
    const api = {
      history: vi.fn().mockResolvedValue([]),
      chat: vi.fn().mockImplementation(chat),
      clearHistory: vi.fn().mockResolvedValue({}),
      approvals: vi.fn().mockResolvedValue([]),
      decide: vi.fn().mockResolvedValue({}),
    };
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: api }] });
    const fixture = TestBed.createComponent(Chat);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const box = () => el.querySelector<HTMLTextAreaElement>('#message')!;
    const type = async (text: string) => {
      box().value = text;
      box().dispatchEvent(new Event('input'));
      await fixture.whenStable();
    };
    const enter = (init: KeyboardEventInit & { keyCode?: number } = {}) => {
      const e = new KeyboardEvent('keydown', {
        key: 'Enter',
        cancelable: true,
        bubbles: true,
        ...init,
      });
      if (init.keyCode !== undefined) {
        Object.defineProperty(e, 'keyCode', { value: init.keyCode });
      }
      box().dispatchEvent(e);
      return e;
    };
    const texts = () =>
      [...el.querySelectorAll('.messages .text')].map((n) =>
        n.textContent?.replace('You said:', '').trim(),
      );
    return { fixture, el, api, type, enter, texts };
  }

  it('sends on Enter and streams the reply into the conversation', async () => {
    const { fixture, el, api, type, enter, texts } = setup(reply('Hel', 'lo'));
    await type('hi there');
    enter();
    await until(fixture, () => {
      expect(el.querySelector('[role="status"]')?.textContent).toContain('Ellie replied');
    });
    expect(api.chat).toHaveBeenCalledWith('hi there', expect.anything());
    expect(texts()).toEqual(['hi there', 'Hello']);
  });

  it('does not send while an input method is composing', async () => {
    const { fixture, api, type, enter } = setup();
    await type('こんにちは');
    const composing = enter({ isComposing: true });
    const safari = enter({ keyCode: 229 });
    await fixture.whenStable();
    expect(composing.defaultPrevented).toBe(true);
    expect(safari.defaultPrevented).toBe(true);
    expect(api.chat).not.toHaveBeenCalled();
  });

  it('keeps Shift+Enter for new lines', async () => {
    const { fixture, api, type, enter } = setup();
    await type('line one');
    const e = enter({ shiftKey: true });
    await fixture.whenStable();
    expect(e.defaultPrevented).toBe(false);
    expect(api.chat).not.toHaveBeenCalled();
  });

  it('shows model output as plain text, never as HTML', async () => {
    const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const { fixture, el, type, enter, texts } = setup(
      reply(evil, '\n\n```html\n' + evil + '\n```'),
    );
    await type('hi');
    enter();
    await until(fixture, () => {
      expect(texts()[1]).toContain(evil);
      expect(el.querySelector('[data-slot="code-block"]')?.textContent).toContain(evil);
    });
    // Ellie's own logo is an image; anything else would have come from model output.
    const images = [...el.querySelectorAll('.messages img')];
    expect(images.every((img) => img.closest('app-brand-mark'))).toBe(true);
    expect(el.querySelector('.messages script')).toBeNull();
  });

  it('shows an alert and removes the empty reply when the model fails', async () => {
    const failing = async function* (): AsyncGenerator<ChatEvent> {
      yield* [];
      throw new ApiError('NVIDIA is busy', null);
    };
    const { fixture, el, type, enter } = setup(failing);
    await type('hi');
    enter();
    await until(fixture, () => {
      expect(el.querySelector('.error')?.textContent).toContain('NVIDIA is busy');
    });
    expect(el.querySelectorAll('[data-role]').length).toBe(1);
  });

  it('shows tool activity as it happens, without arguments', async () => {
    const { fixture, el, type, enter } = setup(
      reply(
        { type: 'tool', name: 'web_search', phase: 'start' },
        { type: 'tool', name: 'web_search', phase: 'ok' },
        'Found it.',
      ),
    );
    await type('news?');
    enter();
    await until(fixture, () => {
      expect(el.querySelector('[data-testid="tool"]')?.textContent).toContain('Searched the web');
    });
    expect(el.querySelectorAll('[data-testid="tool"]').length).toBe(1);
  });

  it('shows the exact action to approve and answers by id', async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((r) => (release = r));
    const stream = async function* (): AsyncGenerator<ChatEvent> {
      yield { type: 'approval', approval: APPROVAL };
      await gate;
      yield { type: 'approval_done', id: APPROVAL.id, outcome: 'approved' };
      yield delta('Saved.');
    };
    const { fixture, el, api, type, enter } = setup(stream);
    await type('save my list');
    enter();
    await until(fixture, () => {
      expect(el.querySelector('[data-testid="approval-description"]')?.textContent).toContain(
        'Write list.txt in the workspace',
      );
    });
    expect(el.querySelector('[data-testid="approval-detail"]')?.textContent).toContain('│ milk');
    expect(el.querySelector('[data-testid="approval"] [role="note"]')?.textContent).toContain(
      'content from outside',
    );
    expect(el.querySelector('[data-testid="approval-sources"]')?.textContent).toContain(
      'a web page on evil.example',
    );
    expect(el.querySelector('[data-testid="approval-warning"]')?.textContent).toContain(
      'looks like instructions',
    );
    const approve = [
      ...el.querySelectorAll<HTMLButtonElement>('[data-testid="approval"] button'),
    ].find((b) => b.textContent?.trim() === 'Approve')!;
    approve.click();
    await until(fixture, () => expect(api.decide).toHaveBeenCalledWith('abc123', true));
    release();
    await until(fixture, () => {
      expect(el.querySelector('[data-testid="approval"]')?.textContent).toContain(
        'You approved this.',
      );
    });
    expect(el.querySelector('[data-testid="approval"] button')).toBeNull();
  });
});
