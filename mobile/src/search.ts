// One search function for the UI; the data source is fixed per build by EXPO_PUBLIC_SEARCH_MODE.
import AsyncStorage from '@react-native-async-storage/async-storage';

import { demoSearch, findCatalogEntry } from './catalog';
import { readAnswer, requestIdOf, type Source, TOP_N } from './contract';
import { loadSharing, NOTICE, SHARING_HEADER } from './sharing';
import type { Mark } from './timing';

export type Product = {
  name: string;
  meta: string; // second line of the result row
  detail: string; // stored on the list row
  category?: string; // only when the local catalogue knows this product
};

// For local measurement only. The UI never shows or stores it.
export type Meta = { requestId?: string; source?: Source };

export type SearchResult =
  | { ok: true; products: Product[]; meta?: Meta }
  | { ok: false; message: string; retryable: boolean; needsCode?: boolean; meta?: Meta };

export type SearchMode = 'demo' | 'live';

type Config = {
  mode: SearchMode;
  apiBaseUrl?: string;
  demoDelayMs?: number;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
  allowHttp?: boolean;
};

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

// Private-test access code, typed once on the device and checked by the server before any Claude call.
// shortcut: plain AsyncStorage, fine for a revocable tester code; move to expo-secure-store if it ever guards more.
export const TESTER_CODE_KEY = 'starfish.testerCode.v1';
export const saveTesterCode = (code: string) => AsyncStorage.setItem(TESTER_CODE_KEY, code.trim());
const loadTesterCode = () => AsyncStorage.getItem(TESTER_CODE_KEY).then((c) => c?.trim() || null, () => null);
const CANCELLED = { ok: false, message: 'Search cancelled.', retryable: true } as const;
const NEEDS_CODE = { ok: false, message: 'Enter the tester code you were given to use live search.', retryable: false, needsCode: true } as const;

export function createSearch({ mode, apiBaseUrl = '', demoDelayMs = 450, timeoutMs = 60000, fetchImpl, allowHttp = false }: Config) {
  if (mode === 'demo') {
    return async (query: string, _signal?: AbortSignal): Promise<SearchResult> => {
      await wait(demoDelayMs); // shows the same loading state a network search would
      return {
        ok: true,
        products: demoSearch(query).map((p) => ({ name: p.name, meta: `${p.detail} · ${p.category}`, detail: p.detail, category: p.category })),
      };
    };
  }

  const base = apiBaseUrl.trim().replace(/\/+$/, '');
  const configured = /^https:\/\/\S+$/.test(base) || (allowHttp && /^http:\/\/\S+$/.test(base));

  return async (query: string, signal?: AbortSignal, mark: Mark = () => {}): Promise<SearchResult> => {
    if (!configured) return { ok: false, message: 'Live search has no HTTPS server set for this build.', retryable: false };
    if (signal?.aborted) return CANCELLED;
    const [code, sharing] = await Promise.all([loadTesterCode(), loadSharing()]);
    if (signal?.aborted) return CANCELLED; // cancelled while storage was read, so nothing is sent
    if (!code) return NEEDS_CODE; // nothing is sent without a code
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    const onAbort = () => controller.abort();
    signal?.addEventListener('abort', onAbort);

    let status: number;
    let raw: string;
    try {
      const request = JSON.stringify({ prompt: query, top_n: TOP_N });
      mark('dispatch', { request_text: request });
      const response = await (fetchImpl ?? fetch)(`${base}/recommendations`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json', Accept: 'application/json', 'X-Starfish-Tester-Code': code,
          ...(sharing && { [SHARING_HEADER]: NOTICE }),
        },
        body: request,
        signal: controller.signal,
      });
      status = response.status;
      mark('response', { http_status: status });
      raw = await response.text(); // a timeout or lost connection here is a failed search too, not an odd answer
    } catch {
      if (signal?.aborted) return CANCELLED; // the server may still finish, and pay for, a search it has started
      return {
        ok: false,
        message: timedOut ? 'Starfish took too long to answer.' : 'Couldn’t reach Starfish. Check your connection.',
        retryable: true,
      };
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
    }

    let body: any = null;
    try {
      body = JSON.parse(raw);
    } catch {
      // not JSON, such as a proxy's error page: handled as an unexpected response below
    }
    const requestId = requestIdOf(body);
    mark('decoded', { response_text: raw, request_id: requestId });
    const meta: Meta = { requestId };

    // A live build only trusts live answers; a mock server's canned reply is an error, not suggestions.
    if (status === 200 && body?.status === 'ok' && body.data?.provider_mode === 'mock') {
      return { ok: false, message: 'Starfish answered from a test server, not live search.', retryable: false, meta };
    }
    const answer = readAnswer(status, body);
    if (answer) {
      // Backend wording is shown and saved as is, because it carries the pack and any caution. The local catalogue only
      // lends a tile colour: its own pack size may be a different one.
      const products = answer.products.map((p): Product => ({
        name: p.name, meta: p.description, detail: p.description, category: findCatalogEntry(p.name)?.category,
      }));
      mark('mapped', { source: answer.source });
      return { ok: true, products, meta: { requestId, source: answer.source } };
    }
    if (status !== 200 && body?.status === 'error' && body.schema_version === '1.0' && typeof body.error?.message === 'string') {
      if (status === 401 || body.error.code === 'UNAUTHORIZED') return { ...NEEDS_CODE, message: body.error.message, meta };
      return { ok: false, message: body.error.message, retryable: body.error.retryable === true, meta };
    }
    return { ok: false, message: `Starfish sent an unexpected response (HTTP ${status}).`, retryable: status >= 500, meta };
  };
}

export const SEARCH_MODE: SearchMode = process.env.EXPO_PUBLIC_SEARCH_MODE === 'live' ? 'live' : 'demo';

export const search = createSearch({
  mode: SEARCH_MODE,
  apiBaseUrl: process.env.EXPO_PUBLIC_API_BASE_URL,
  allowHttp: typeof __DEV__ !== 'undefined' && __DEV__, // local dev servers only; release builds need HTTPS
});
