// Valid answers to the app's own request, which asks for six. examples/public-response.json answers one for three, in mock mode.
import { readFileSync } from 'fs';
import { join } from 'path';

export const ROOT = join(__dirname, '..', '..');
const example = (name: string) => JSON.parse(readFileSync(join(ROOT, 'examples', name), 'utf8'));

export const MOCK_EXAMPLE = example('public-response.json');
export const ERROR_EXAMPLE = example('error-response.json');
// Written by the backend's own response code; tests/test_routing.py fails if the server stops sending exactly this.
export const CATALOGUE_EXAMPLE = example('catalogue-response.json');

type Row = { name: string; description: string };

/** A model answer with these products, consistent in every count. */
export const liveAnswer = (rows: Row[], id = MOCK_EXAMPLE.request_id) => ({
  ...MOCK_EXAMPLE,
  request_id: id,
  data: {
    ...MOCK_EXAMPLE.data,
    provider_mode: 'live',
    requested_n: 6,
    returned_n: rows.length,
    products: rows.map((r, i) => ({ rank: i + 1, reason: 'It fits.', name: r.name, description: r.description })),
    shortfall_reason: rows.length === 6 ? null : 'Few products fit.',
  },
});

export const LIVE_EXAMPLE = liveAnswer(MOCK_EXAMPLE.data.products);
export const errorAnswer = (code: string, message: string, retryable: boolean) => ({
  schema_version: '1.0', request_id: MOCK_EXAMPLE.request_id, status: 'error', data: null, error: { code, message, retryable },
});
