import { createTiming } from '../src/timing';

const parse = (line: string) => JSON.parse(line.slice('STARFISH_TIMING '.length));

test('off without a build name, and with one that could smuggle text', () => {
  const write = jest.fn();
  for (const build of [undefined, '', 'has spaces', 'x'.repeat(41)]) {
    const t = createTiming({ build, write });
    expect(t.enabled).toBe(false);
    t.start()('usable');
  }
  expect(write).not.toHaveBeenCalled();
});

test('times from the submit on the injected clock, once per stage, per attempt', () => {
  const lines: string[] = [];
  let clock = 1000;
  const t = createTiming({ build: '0.2.6-abc', now: () => clock, write: (l) => lines.push(l) });
  const first = t.start();
  clock += 5.25;
  const second = t.start();
  clock += 10;
  first('usable');
  first('usable');
  second('dispatch', { request_text: 'héllo' });
  const [a, b, c, d] = lines.map(parse);
  expect([a.attempt, a.stage, a.ms]).toEqual([1, 'submit', 0]);
  expect([b.attempt, b.stage, b.ms]).toEqual([2, 'submit', 0]);
  expect([c.attempt, c.stage, c.ms]).toEqual([1, 'usable', 15.25]);
  expect(d).toMatchObject({ attempt: 2, stage: 'dispatch', ms: 10, request_bytes: 6, v: 1, build: '0.2.6-abc', run: a.run });
  expect(lines).toHaveLength(4);
  expect(lines.join()).not.toContain('llo');
});

test('a broken writer or clock never reaches the caller, and output is bounded', () => {
  const broken = createTiming({ build: 'x', write: () => { throw new Error('no'); } });
  expect(() => broken.start()('usable')).not.toThrow();
  const write = jest.fn();
  const t = createTiming({ build: 'x', write });
  for (let i = 0; i < 2500; i++) t.start();
  expect(write).toHaveBeenCalledTimes(2000);
});
