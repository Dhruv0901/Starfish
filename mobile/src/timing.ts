// Opt-in stage timings for internal test builds. Off unless EXPO_PUBLIC_STARFISH_TIMING names the build.
// Each stage is one console line, which Android keeps in logcat: STARFISH_TIMING {json}. Nothing is sent anywhere.
// Lines hold fixed words, numbers, the build name and the server's request ID. Never a query, product, code or device ID.
import type { Source } from './contract';

export type Stage =
  | 'submit' | 'dispatch' | 'response' | 'decoded' | 'mapped'
  | 'usable' // the first product row was laid out and a frame followed: an estimate, not proof of pixels
  | 'terminal' // the same for an empty, code-required or error screen
  | 'pick' | 'list_visible' | 'save_complete' | 'save_failed'
  | 'cancelled' | 'superseded' | 'backgrounded';

export type Facts = {
  request_text?: string; // only their UTF-8 sizes are written
  response_text?: string;
  http_status?: number;
  source?: Source;
  request_id?: string;
  outcome?: 'results' | 'empty' | 'needs_code' | 'error';
};
export type Mark = (stage: Stage, facts?: Facts) => void;

const MAX_LINES = 2000; // about 180 full searches in one launch
const ignore: Mark = () => {};
const bytes = (text?: string) => (text === undefined ? undefined : new TextEncoder().encode(text).length);

type Options = { build?: string; now?: () => number; write?: (line: string) => void };

/** `start()` is called once per accepted submit. The mark it returns belongs to that attempt alone. */
export function createTiming({ build, now = () => performance.now(), write = (line) => console.log(line) }: Options) {
  const enabled = /^[\w.-]{1,40}$/.test(build ?? '');
  const run = Math.random().toString(36).slice(2, 10); // new on every launch, so it identifies no device
  let attempts = 0;
  let lines = 0;
  return {
    enabled,
    start(): Mark {
      if (!enabled) return ignore;
      const attempt = ++attempts;
      const began = now();
      const seen = new Set<Stage>();
      const mark: Mark = (stage, facts = {}) => {
        try {
          const ms = Math.round((now() - began) * 1000) / 1000;
          if (seen.has(stage) || lines >= MAX_LINES) return; // the first occurrence is the measurement
          seen.add(stage);
          lines++;
          const { http_status, source, request_id, outcome } = facts;
          write(`STARFISH_TIMING ${JSON.stringify({
            v: 1, build, run, attempt, stage, ms, http_status, source, request_id, outcome,
            request_bytes: bytes(facts.request_text), response_bytes: bytes(facts.response_text),
          })}`);
        } catch {
          // a measurement must never break shopping
        }
      };
      mark('submit');
      return mark;
    },
  };
}

export const timing = createTiming({ build: process.env.EXPO_PUBLIC_STARFISH_TIMING });
