// What a live answer must look like before any of it is shown. Mirrors validate_public() and schemas/*.json on the
// server. Unknown extra fields are ignored, so a later server can add one without breaking installed apps.
export const TOP_N = 6;

export type Source = 'model_suggestion' | 'catalogue';
export type LiveProduct = { rank: number; name: string; description: string; reason: string };
export type LiveAnswer = { requestId: string; source: Source; products: LiveProduct[] };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const VERSION_OF: Record<Source, string> = { model_suggestion: '1.0', catalogue: '1.1' };

// Counted in characters, as Python does, so an emoji is one.
const text = (v: unknown, limit: number): v is string => typeof v === 'string' && !!v.trim() && [...v].length <= limit;

export const requestIdOf = (body: any): string | undefined =>
  typeof body?.request_id === 'string' && UUID.test(body.request_id) ? body.request_id : undefined;

/** The answer when every rule holds, else null. One bad row rejects the whole answer: a partial list would look complete. */
export function readAnswer(status: number, body: any): LiveAnswer | null {
  const data = body?.data;
  const requestId = requestIdOf(body);
  if (status !== 200 || body?.status !== 'ok' || body.error !== null || !requestId || !data) return null;
  if (data.provider_mode !== 'live' || !Object.hasOwn(VERSION_OF, data.product_source)) return null;
  const source: Source = data.product_source;
  const products = data.products;
  if (body.schema_version !== VERSION_OF[source] || !Array.isArray(products)) return null;
  if (data.requested_n !== TOP_N || data.returned_n !== products.length || products.length > TOP_N) return null;
  if (source === 'catalogue' && !products.length) return null; // the catalogue never answers with nothing
  if (products.length < TOP_N ? !text(data.shortfall_reason, 240) : data.shortfall_reason !== null) return null;
  if (!text(data.interpreted_description, 600)) return null;
  if (!Array.isArray(data.assumptions) || data.assumptions.length > 5 || !data.assumptions.every((a: unknown) => text(a, 160))) return null;
  const good = products.every((p, i) => p?.rank === i + 1 && text(p.name, 120) && text(p.description, 240) && text(p.reason, 240));
  if (!good || new Set(products.map((p) => p.name.trim().toLowerCase())).size !== products.length) return null;
  return { requestId, source, products };
}
