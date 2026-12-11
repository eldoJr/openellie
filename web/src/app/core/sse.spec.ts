import { SseParser } from './sse';

describe('SseParser', () => {
  it('parses complete events', () => {
    const p = new SseParser();
    expect(p.push('data: {"delta":"hi"}\n\ndata: [DONE]\n\n')).toEqual([
      { event: 'message', data: '{"delta":"hi"}' },
      { event: 'message', data: '[DONE]' },
    ]);
  });

  it('handles events split across network chunks', () => {
    const p = new SseParser();
    expect(p.push('data: {"del')).toEqual([]);
    expect(p.push('ta":"hi"}\n')).toEqual([]);
    expect(p.push('\n')).toEqual([{ event: 'message', data: '{"delta":"hi"}' }]);
  });

  it('reads named events and CRLF line endings', () => {
    const p = new SseParser();
    expect(p.push('event: error\r\ndata: {"error":"x"}\r\n\r\n')).toEqual([
      { event: 'error', data: '{"error":"x"}' },
    ]);
  });

  it('ignores comments and blocks without data', () => {
    const p = new SseParser();
    expect(p.push(': keep-alive\n\nevent: ping\n\n')).toEqual([]);
  });
});
